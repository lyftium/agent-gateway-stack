import assert from "node:assert/strict";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";

import {
  AgentClient,
  GatewayClient,
  HttpStatusError,
  RequestTimeoutError,
  canonicalJson,
  computeApprovalFingerprint,
} from "../src/index.js";
import type { ChatCompletionChunk, RunResponse } from "../src/index.js";

async function readJsonBody(req: http.IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  const text = Buffer.concat(chunks).toString("utf8");
  return text ? (JSON.parse(text) as Record<string, unknown>) : {};
}

describe("computeApprovalFingerprint", () => {
  it("matches canonical key-sorted JSON SHA-256 independent of input key order", () => {
    const fp1 = computeApprovalFingerprint(
      "submit_simulation_job",
      { solver: "cfd", mesh_cells: 250_000, case_name: "wing-01" },
      "1.0",
    );
    const fp2 = computeApprovalFingerprint(
      "submit_simulation_job",
      { case_name: "wing-01", mesh_cells: 250_000, solver: "cfd" },
      "1.0",
    );
    assert.equal(fp1, fp2);
    // Exact byte-for-byte parity with Python `agent_stack.agent.approval.approval_fingerprint`
    assert.equal(
      fp1,
      "9f8ed1b8baeb5d2ba1d7d7c182f0f19f8d684c6fd1805adc40ecb91d3d95ec57",
    );
    assert.equal(
      canonicalJson({ b: 2, a: { d: 4, c: 3 } }),
      '{"a":{"c":3,"d":4},"b":2}',
    );
  });
});

describe("GatewayClient", () => {
  let server: http.Server;
  let baseUrl: string;
  let transientFailuresRemaining = 0;
  let lastAuthHeader: string | undefined;
  let lastRequestId: string | undefined;

  before(async () => {
    server = http.createServer(async (req, res) => {
      lastAuthHeader = req.headers.authorization;
      lastRequestId =
        typeof req.headers["x-request-id"] === "string"
          ? req.headers["x-request-id"]
          : undefined;

      if (req.method === "GET" && req.url === "/healthz") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify({ status: "ok" }));
        return;
      }

      if (req.method === "GET" && req.url === "/readyz") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify({ status: "ready", routes: ["qwen-32b"] }));
        return;
      }

      if (req.method === "GET" && req.url === "/v1/models") {
        if (req.headers.authorization !== "Bearer test-secret") {
          res.writeHead(401, {
            "content-type": "application/json",
            "x-request-id": lastRequestId ?? "req-unauth",
          });
          res.end(
            JSON.stringify({
              error: { type: "authentication_error", message: "missing or unknown API key" },
              request_id: lastRequestId ?? "req-unauth",
            }),
          );
          return;
        }
        res.writeHead(200, {
          "content-type": "application/json",
          "x-request-id": lastRequestId ?? "req-models",
        });
        res.end(
          JSON.stringify({
            object: "list",
            data: [{ id: "qwen-32b", object: "model", owned_by: "gateway" }],
          }),
        );
        return;
      }

      if (req.method === "POST" && req.url === "/v1/chat/completions") {
        const body = await readJsonBody(req);
        const model = String(body["model"] ?? "");

        if (model === "slow-model") {
          await new Promise((resolve) => setTimeout(resolve, 250));
          res.writeHead(200, { "content-type": "application/json" });
          res.end(JSON.stringify({ id: "slow", object: "chat.completion", model, choices: [] }));
          return;
        }

        if (model === "rate-limited") {
          res.writeHead(429, {
            "content-type": "application/json",
            "x-request-id": "req-429",
            "retry-after": "12",
          });
          res.end(
            JSON.stringify({
              error: { type: "rate_limit_error", message: "quota exceeded" },
              request_id: "req-429",
            }),
          );
          return;
        }

        if (transientFailuresRemaining > 0) {
          transientFailuresRemaining -= 1;
          res.writeHead(502, {
            "content-type": "application/json",
            "x-request-id": "req-502",
          });
          res.end(
            JSON.stringify({
              error: { type: "upstream_unavailable", message: "no upstream could serve" },
              request_id: "req-502",
            }),
          );
          return;
        }

        if (body["stream"] === true) {
          res.writeHead(200, {
            "content-type": "text/event-stream",
            "x-request-id": lastRequestId ?? "req-stream",
            "x-gateway-model": model,
            "x-gateway-upstream": "vllm-primary",
          });
          // Deliberately split an SSE frame across two TCP writes to test line buffering.
          res.write('data: {"id":"c1","choices":[{"index":0,"delta":{"role":"assistant","con');
          res.write('tent":"ISA "},"finish_reason":null}]}\n\n');
          res.write(
            'data: {"id":"c1","choices":[{"index":0,"delta":{"content":"0.36392 kg/m3"},"finish_reason":"stop"}],"usage":{"prompt_tokens":12,"completion_tokens":5}}\n\n',
          );
          res.write("data: [DONE]\n\n");
          res.end();
          return;
        }

        res.writeHead(200, {
          "content-type": "application/json",
          "x-request-id": lastRequestId ?? "req-ok",
          "x-gateway-model": model,
          "x-gateway-upstream": "vllm-primary",
        });
        res.end(
          JSON.stringify({
            id: "cmpl-1",
            object: "chat.completion",
            model: "Qwen/Qwen2.5-32B-Instruct",
            choices: [
              {
                index: 0,
                message: { role: "assistant", content: "Density is 0.36392 kg/m3." },
                finish_reason: "stop",
              },
            ],
            usage: { prompt_tokens: 18, completion_tokens: 9, total_tokens: 27 },
          }),
        );
        return;
      }

      res.writeHead(404);
      res.end();
    });

    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const addr = server.address() as AddressInfo;
    baseUrl = `http://127.0.0.1:${addr.port}`;
  });

  after(async () => {
    await new Promise<void>((resolve, reject) =>
      server.close((err) => (err ? reject(err) : resolve())),
    );
  });

  it("authenticates with Bearer token, lists models, and propagates x-request-id", async () => {
    const client = new GatewayClient({ baseUrl, apiKey: "test-secret" });
    const ready = await client.readyz();
    assert.deepEqual(ready, { status: "ready", routes: ["qwen-32b"] });

    const models = await client.listModels({ requestId: "trace-42" });
    assert.equal(lastAuthHeader, "Bearer test-secret");
    assert.equal(lastRequestId, "trace-42");
    assert.equal(models.data[0]?.id, "qwen-32b");
  });

  it("retries transient 502 responses and returns gateway routing headers", async () => {
    transientFailuresRemaining = 1;
    const client = new GatewayClient({
      baseUrl,
      apiKey: "test-secret",
      retry: { maxAttempts: 2, baseDelayMs: 5 },
    });

    const { completion, route } = await client.chatCompletions(
      {
        model: "qwen-32b",
        messages: [{ role: "user", content: "ISA density at 11000 m?" }],
      },
      { requestId: "req-retry-ok" },
    );

    assert.equal(transientFailuresRemaining, 0);
    assert.equal(completion.choices[0]?.message.content, "Density is 0.36392 kg/m3.");
    assert.deepEqual(route, {
      requestId: "req-retry-ok",
      gatewayModel: "qwen-32b",
      gatewayUpstream: "vllm-primary",
    });
  });

  it("streams chunked SSE frames and preserves final usage + route metadata", async () => {
    const client = new GatewayClient({ baseUrl, apiKey: "test-secret" });
    const gen = client.streamChatCompletions(
      {
        model: "qwen-32b",
        messages: [{ role: "user", content: "stream" }],
      },
      { requestId: "req-sse-1" },
    );

    const chunks: ChatCompletionChunk[] = [];
    let routeMeta;
    while (true) {
      const next = await gen.next();
      if (next.done) {
        routeMeta = next.value;
        break;
      }
      chunks.push(next.value);
    }

    const joined = chunks.map((c) => c.choices[0]?.delta.content ?? "").join("");
    assert.equal(joined, "ISA 0.36392 kg/m3");
    assert.equal(chunks.at(-1)?.usage?.completion_tokens, 5);
    assert.equal(routeMeta.gatewayUpstream, "vllm-primary");
  });

  it("surfaces typed HttpStatusError on 401 and 429 (with retryAfterSeconds)", async () => {
    const badAuth = new GatewayClient({ baseUrl, apiKey: "wrong" });
    await assert.rejects(
      () => badAuth.listModels(),
      (err: unknown) =>
        err instanceof HttpStatusError &&
        err.status === 401 &&
        err.errorType === "authentication_error",
    );

    const client = new GatewayClient({ baseUrl, apiKey: "test-secret" });
    await assert.rejects(
      () =>
        client.chatCompletions({
          model: "rate-limited",
          messages: [{ role: "user", content: "hi" }],
        }),
      (err: unknown) =>
        err instanceof HttpStatusError &&
        err.status === 429 &&
        err.errorType === "rate_limit_error" &&
        err.retryAfterSeconds === 12,
    );
  });

  it("aborts with RequestTimeoutError when timeoutMs is exceeded", async () => {
    const client = new GatewayClient({ baseUrl, apiKey: "test-secret", defaultTimeoutMs: 40 });
    await assert.rejects(
      () =>
        client.chatCompletions({
          model: "slow-model",
          messages: [{ role: "user", content: "wait" }],
        }),
      (err: unknown) => err instanceof RequestTimeoutError && err.timeoutMs === 40,
    );
  });
});

describe("AgentClient & approval workflow", () => {
  let server: http.Server;
  let baseUrl: string;
  const acceptedKeys = new Set<string>();

  before(async () => {
    server = http.createServer(async (req, res) => {
      const rid =
        typeof req.headers["x-request-id"] === "string"
          ? req.headers["x-request-id"]
          : "agent-req-1";

      if (req.method === "GET" && req.url === "/readyz") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(
          JSON.stringify({
            status: "ready",
            model: "qwen-32b",
            tools: ["convert_units", "isa_atmosphere", "submit_simulation_job", "tolerance_stackup"],
          }),
        );
        return;
      }

      if (req.method === "POST" && req.url === "/v1/agent/runs") {
        const body = await readJsonBody(req);
        const task = String(body["task"] ?? "");
        const needsApproval = task.includes("submit");

        const payload: RunResponse = needsApproval
          ? {
              status: "awaiting_approval",
              answer: null,
              steps: [
                {
                  index: 0,
                  tool: "submit_simulation_job",
                  arguments: { case_name: "wing-01", solver: "cfd", mesh_cells: 250_000 },
                  outcome: "approval_required",
                  result: null,
                  error: null,
                  duration_ms: 0.4,
                },
              ],
              model_calls: 1,
              usage: { prompt_tokens: 90, completion_tokens: 24 },
              pending_call: {
                tool: "submit_simulation_job",
                arguments: { case_name: "wing-01", solver: "cfd", mesh_cells: 250_000 },
                tool_version: "1.0",
              },
              record: {
                run_id: "run-approval-1",
                request_id: rid,
                started_at: "2026-12-21T00:00:00Z",
                duration_ms: 4.2,
                service_version: "0.1.0",
                git_sha: "abc123def456",
                prompt_version: "p001",
                model: "qwen-32b",
                tool_versions: { submit_simulation_job: "1.0" },
              },
            }
          : {
              status: "completed",
              answer: "Air density at 11000 m is 0.36392 kg/m3.",
              steps: [
                {
                  index: 0,
                  tool: "isa_atmosphere",
                  arguments: { altitude_m: 11000 },
                  outcome: "ok",
                  result: { altitude_m: 11000, density_kg_m3: 0.36392 },
                  error: null,
                  duration_ms: 0.3,
                },
              ],
              model_calls: 2,
              usage: { prompt_tokens: 120, completion_tokens: 30 },
              pending_call: null,
              record: {
                run_id: "run-isa-1",
                request_id: rid,
                started_at: "2026-12-21T00:00:00Z",
                duration_ms: 3.1,
                service_version: "0.1.0",
                git_sha: "abc123def456",
                prompt_version: "p001",
                model: "qwen-32b",
                tool_versions: { isa_atmosphere: "1.0" },
              },
            };

        res.writeHead(200, { "content-type": "application/json", "x-request-id": rid });
        res.end(JSON.stringify(payload));
        return;
      }

      if (req.method === "POST" && req.url === "/v1/agent/approvals") {
        const body = await readJsonBody(req);
        const runId = String(body["run_id"] ?? "");
        if (!runId) {
          res.writeHead(422, { "content-type": "application/json", "x-request-id": rid });
          res.end(JSON.stringify({ detail: "run_id required", request_id: rid }));
          return;
        }
        const tool = String(body["tool"] ?? "");
        const args = (body["arguments"] ?? {}) as Record<string, unknown>;

        if (tool !== "submit_simulation_job") {
          res.writeHead(400, { "content-type": "application/json", "x-request-id": rid });
          res.end(
            JSON.stringify({
              status: "rejected",
              error: `unknown tool '${tool}'`,
              request_id: rid,
            }),
          );
          return;
        }

        const key = computeApprovalFingerprint(tool, args, "1.0");
        if (acceptedKeys.has(key)) {
          res.writeHead(200, { "content-type": "application/json", "x-request-id": rid });
          res.end(
            JSON.stringify({
              status: "duplicate",
              idempotency_key: key,
              tool,
              arguments: args,
              request_id: rid,
            }),
          );
          return;
        }

        acceptedKeys.add(key);
        res.writeHead(200, { "content-type": "application/json", "x-request-id": rid });
        res.end(
          JSON.stringify({
            status: "accepted",
            idempotency_key: key,
            tool,
            tool_version: "1.0",
            arguments: args,
            job_id: `job-${key.slice(0, 12)}`,
            request_id: rid,
          }),
        );
        return;
      }

      res.writeHead(404);
      res.end();
    });

    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const addr = server.address() as AddressInfo;
    baseUrl = `http://127.0.0.1:${addr.port}`;
  });

  after(async () => {
    await new Promise<void>((resolve, reject) =>
      server.close((err) => (err ? reject(err) : resolve())),
    );
  });

  it("handles read-only completed runs without triggering approval callback", async () => {
    const client = new AgentClient({ baseUrl });
    let called = false;
    const outcome = await client.runWithApprovalHandler(
      { task: "Air density at 11000 m?" },
      () => {
        called = true;
        return { approve: false };
      },
    );
    assert.equal(called, false);
    assert.equal(outcome.run.status, "completed");
    assert.equal(outcome.approval, null);
  });

  it("accepts once, verifies SHA-256 fingerprint, and returns duplicate on replay", async () => {
    const client = new AgentClient({ baseUrl });

    const first = await client.runWithApprovalHandler(
      { task: "Please submit CFD wing-01" },
      (pending) => {
        assert.equal(pending.tool, "submit_simulation_job");
        return { approve: true, approvedBy: "ops-reviewer" };
      },
    );

    assert.equal(first.run.status, "awaiting_approval");
    assert.equal(first.approval?.status, "accepted");
    assert.ok(first.expectedFingerprint);
    if (first.approval?.status === "accepted") {
      assert.equal(first.approval.idempotency_key, first.expectedFingerprint);
      assert.ok(first.approval.job_id.startsWith("job-"));
    }

    const replay = await client.submitApproval({
      run_id: "run-approval-1",
      tool: "submit_simulation_job",
      arguments: { case_name: "wing-01", solver: "cfd", mesh_cells: 250_000 },
      approved_by: "ops-reviewer",
    });
    assert.equal(replay.status, "duplicate");
  });

  it("returns structured rejected response on HTTP 400 and supports operator decline", async () => {
    const client = new AgentClient({ baseUrl });

    const rejected = await client.submitApproval({
      run_id: "run-approval-1",
      tool: "unknown_tool",
      arguments: {},
      approved_by: "ops-reviewer",
    });
    assert.equal(rejected.status, "rejected");

    const declined = await client.runWithApprovalHandler(
      { task: "Please submit CFD wing-01" },
      () => ({ approve: false, reason: "mesh budget exceeded" }),
    );
    assert.equal(declined.approval, null);
    assert.equal(declined.declinedReason, "mesh budget exceeded");
  });
});
