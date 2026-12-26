import {
  FingerprintMismatchError,
  HttpStatusError,
  RequestTimeoutError,
} from "./errors.js";
import { computeApprovalFingerprint } from "./fingerprint.js";
import type {
  AgentReadyzResponse,
  ApprovalDecision,
  ApprovalResponse,
  ApprovalWorkflowResult,
  ApproveRequest,
  ChatCompletionChunk,
  ChatCompletionRequest,
  ChatCompletionResponse,
  ClientConfig,
  GatewayReadyzResponse,
  GatewayRouteMetadata,
  HealthzResponse,
  ModelsListResponse,
  PendingCall,
  RequestOptions,
  RetryPolicy,
  RunRequest,
  RunResponse,
} from "./types.js";

const DEFAULT_TIMEOUT_MS = 30_000;
const DEFAULT_RETRY: RetryPolicy = {
  maxAttempts: 2,
  baseDelayMs: 50,
  retryableStatuses: [502, 503, 504],
};

function normalizeBaseUrl(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, "");
}

function parseRetryAfter(headerValue: string | null): number | null {
  if (!headerValue) {
    return null;
  }
  const numeric = Number(headerValue.trim());
  return Number.isFinite(numeric) && numeric >= 0 ? numeric : null;
}

function extractErrorMeta(body: unknown): {
  errorType: string | null;
  message: string | null;
  requestId: string | null;
} {
  if (typeof body !== "object" || body === null) {
    return { errorType: null, message: null, requestId: null };
  }
  const obj = body as Record<string, unknown>;
  const requestId = typeof obj["request_id"] === "string" ? obj["request_id"] : null;
  const err = obj["error"];
  if (typeof err === "object" && err !== null) {
    const errObj = err as Record<string, unknown>;
    return {
      errorType: typeof errObj["type"] === "string" ? errObj["type"] : null,
      message: typeof errObj["message"] === "string" ? errObj["message"] : null,
      requestId,
    };
  }
  if (typeof err === "string") {
    return { errorType: null, message: err, requestId };
  }
  return { errorType: null, message: null, requestId };
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason ?? new Error("Aborted"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = (): void => {
      clearTimeout(timer);
      reject(signal?.reason ?? new Error("Aborted"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function parseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) {
    return null;
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

class BaseHttpClient {
  protected readonly baseUrl: string;
  protected readonly apiKey: string | undefined;
  protected readonly defaultTimeoutMs: number;
  protected readonly retry: RetryPolicy;
  protected readonly fetchImpl: typeof fetch;

  constructor(config: ClientConfig) {
    this.baseUrl = normalizeBaseUrl(config.baseUrl);
    this.apiKey = config.apiKey;
    this.defaultTimeoutMs = config.defaultTimeoutMs ?? DEFAULT_TIMEOUT_MS;
    this.retry = {
      maxAttempts: Math.max(1, config.retry?.maxAttempts ?? DEFAULT_RETRY.maxAttempts),
      baseDelayMs: Math.max(0, config.retry?.baseDelayMs ?? DEFAULT_RETRY.baseDelayMs),
      retryableStatuses:
        config.retry?.retryableStatuses ?? DEFAULT_RETRY.retryableStatuses ?? [502, 503, 504],
    };
    this.fetchImpl = config.fetchImpl ?? globalThis.fetch;
  }

  protected buildHeaders(
    hasBody: boolean,
    options?: RequestOptions,
  ): Record<string, string> {
    const headers: Record<string, string> = {};
    if (hasBody) {
      headers["content-type"] = "application/json";
    }
    if (this.apiKey) {
      headers["authorization"] = `Bearer ${this.apiKey}`;
    }
    if (options?.requestId) {
      headers["x-request-id"] = options.requestId;
    }
    return headers;
  }

  protected async fetchWithTimeout(
    url: string,
    init: RequestInit,
    options?: RequestOptions,
  ): Promise<Response> {
    const timeoutMs = options?.timeoutMs ?? this.defaultTimeoutMs;
    const controller = new AbortController();
    let timedOut = false;

    const onExternalAbort = (): void => {
      controller.abort(options?.signal?.reason);
    };
    if (options?.signal) {
      if (options.signal.aborted) {
        controller.abort(options.signal.reason);
      } else {
        options.signal.addEventListener("abort", onExternalAbort, { once: true });
      }
    }

    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    try {
      return await this.fetchImpl(url, { ...init, signal: controller.signal });
    } catch (error) {
      if (timedOut) {
        throw new RequestTimeoutError(url, timeoutMs, error);
      }
      throw error;
    } finally {
      clearTimeout(timer);
      options?.signal?.removeEventListener("abort", onExternalAbort);
    }
  }

  protected async requestJson<T>(
    method: "GET" | "POST",
    path: string,
    payload: unknown,
    options?: RequestOptions,
    allowedNon2xxStatuses: readonly number[] = [],
  ): Promise<{ data: T; response: Response }> {
    const url = `${this.baseUrl}${path}`;
    const hasBody = payload !== undefined;
    const init: RequestInit = {
      method,
      headers: this.buildHeaders(hasBody, options),
    };
    if (hasBody) {
      init.body = JSON.stringify(payload);
    }

    const retryable = new Set(this.retry.retryableStatuses ?? []);

    for (let attempt = 1; attempt <= this.retry.maxAttempts; attempt++) {
      let response: Response;
      try {
        response = await this.fetchWithTimeout(url, init, options);
      } catch (error) {
        const isLast = attempt >= this.retry.maxAttempts;
        if (isLast || error instanceof RequestTimeoutError || options?.signal?.aborted) {
          throw error;
        }
        await sleep(this.retry.baseDelayMs * 2 ** (attempt - 1), options?.signal);
        continue;
      }

      if (response.ok || allowedNon2xxStatuses.includes(response.status)) {
        const data = (await parseBody(response)) as T;
        return { data, response };
      }

      const body = await parseBody(response);
      const meta = extractErrorMeta(body);
      const requestId = response.headers.get("x-request-id") ?? meta.requestId;
      const retryAfterSeconds = parseRetryAfter(response.headers.get("retry-after"));

      if (retryable.has(response.status) && attempt < this.retry.maxAttempts) {
        const delayMs =
          retryAfterSeconds !== null
            ? retryAfterSeconds * 1000
            : this.retry.baseDelayMs * 2 ** (attempt - 1);
        await sleep(delayMs, options?.signal);
        continue;
      }

      const detail = meta.message ?? meta.errorType ?? `HTTP ${response.status}`;
      throw new HttpStatusError(`${method} ${path} failed (${response.status}): ${detail}`, {
        status: response.status,
        errorType: meta.errorType,
        requestId,
        retryAfterSeconds,
        body,
      });
    }

    throw new Error(`Unreachable retry termination for ${method} ${path}`);
  }
}

/**
 * Typed client for the OpenAI-compatible AI gateway (`src/agent_stack/gateway/app.py`).
 */
export class GatewayClient extends BaseHttpClient {
  async healthz(options?: RequestOptions): Promise<HealthzResponse> {
    const { data } = await this.requestJson<HealthzResponse>("GET", "/healthz", undefined, options);
    return data;
  }

  async readyz(options?: RequestOptions): Promise<GatewayReadyzResponse> {
    const { data } = await this.requestJson<GatewayReadyzResponse>(
      "GET",
      "/readyz",
      undefined,
      options,
    );
    return data;
  }

  async listModels(options?: RequestOptions): Promise<ModelsListResponse> {
    const { data } = await this.requestJson<ModelsListResponse>(
      "GET",
      "/v1/models",
      undefined,
      options,
    );
    return data;
  }

  async chatCompletions(
    request: ChatCompletionRequest,
    options?: RequestOptions,
  ): Promise<{ completion: ChatCompletionResponse; route: GatewayRouteMetadata }> {
    const { data, response } = await this.requestJson<ChatCompletionResponse>(
      "POST",
      "/v1/chat/completions",
      { ...request, stream: false },
      options,
    );
    return {
      completion: data,
      route: {
        requestId: response.headers.get("x-request-id"),
        gatewayModel: response.headers.get("x-gateway-model"),
        gatewayUpstream: response.headers.get("x-gateway-upstream"),
      },
    };
  }

  /**
   * Streams SSE `data: {...}` frames from `POST /v1/chat/completions` with `stream: true`.
   */
  async *streamChatCompletions(
    request: ChatCompletionRequest,
    options?: RequestOptions,
  ): AsyncGenerator<ChatCompletionChunk, GatewayRouteMetadata, void> {
    const url = `${this.baseUrl}/v1/chat/completions`;
    const response = await this.fetchWithTimeout(
      url,
      {
        method: "POST",
        headers: this.buildHeaders(true, options),
        body: JSON.stringify({ ...request, stream: true }),
      },
      options,
    );

    if (!response.ok) {
      const body = await parseBody(response);
      const meta = extractErrorMeta(body);
      throw new HttpStatusError(
        `POST /v1/chat/completions failed (${response.status}): ${meta.message ?? meta.errorType ?? response.status}`,
        {
          status: response.status,
          errorType: meta.errorType,
          requestId: response.headers.get("x-request-id") ?? meta.requestId,
          retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after")),
          body,
        },
      );
    }

    const route: GatewayRouteMetadata = {
      requestId: response.headers.get("x-request-id"),
      gatewayModel: response.headers.get("x-gateway-model"),
      gatewayUpstream: response.headers.get("x-gateway-upstream"),
    };

    if (!response.body) {
      return route;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith("data:")) {
            continue;
          }
          const payload = line.slice(5).trim();
          if (!payload || payload === "[DONE]") {
            continue;
          }
          yield JSON.parse(payload) as ChatCompletionChunk;
        }
      }
      const trailing = (buffer + decoder.decode()).trim();
      if (trailing.startsWith("data:")) {
        const payload = trailing.slice(5).trim();
        if (payload && payload !== "[DONE]") {
          yield JSON.parse(payload) as ChatCompletionChunk;
        }
      }
    } finally {
      reader.releaseLock();
    }

    return route;
  }
}

/**
 * Typed client for the bounded tool-calling agent & approval service
 * (`src/agent_stack/agent/app.py`).
 */
export class AgentClient extends BaseHttpClient {
  async healthz(options?: RequestOptions): Promise<HealthzResponse> {
    const { data } = await this.requestJson<HealthzResponse>("GET", "/healthz", undefined, options);
    return data;
  }

  async readyz(options?: RequestOptions): Promise<AgentReadyzResponse> {
    const { data } = await this.requestJson<AgentReadyzResponse>(
      "GET",
      "/readyz",
      undefined,
      options,
    );
    return data;
  }

  async createRun(request: RunRequest, options?: RequestOptions): Promise<RunResponse> {
    const { data } = await this.requestJson<RunResponse>("POST", "/v1/agent/runs", request, options);
    return data;
  }

  /**
   * Submits a human-reviewed tool call to `POST /v1/agent/approvals`.
   * Returns the typed discriminated union (`accepted` | `duplicate` | `rejected`),
   * treating HTTP 400 domain rejections as structured `ApprovalRejectedResponse`.
   */
  async submitApproval(
    request: ApproveRequest,
    options?: RequestOptions,
  ): Promise<ApprovalResponse> {
    const { data } = await this.requestJson<ApprovalResponse>(
      "POST",
      "/v1/agent/approvals",
      request,
      options,
      [400],
    );
    return data;
  }

  /**
   * End-to-end human-in-the-loop helper: runs the agent task and, if the run
   * pauses with `status === "awaiting_approval"`, delegates review to `onApproval`
   * and verifies the returned SHA-256 idempotency key against the local fingerprint.
   */
  async runWithApprovalHandler(
    request: RunRequest,
    onApproval: (
      pendingCall: PendingCall,
      run: RunResponse,
    ) => ApprovalDecision | Promise<ApprovalDecision>,
    options?: RequestOptions,
  ): Promise<ApprovalWorkflowResult> {
    const run = await this.createRun(request, options);
    if (run.status !== "awaiting_approval" || run.pending_call === null) {
      return {
        run,
        approval: null,
        declinedReason: null,
        expectedFingerprint: null,
      };
    }

    const pending = run.pending_call;
    const args = pending.arguments ?? {};
    const expectedFingerprint = computeApprovalFingerprint(
      pending.tool,
      args,
      pending.tool_version,
    );

    const decision = await onApproval(pending, run);
    if (!decision.approve) {
      return {
        run,
        approval: null,
        declinedReason: decision.reason ?? "declined by operator",
        expectedFingerprint,
      };
    }

    const approval = await this.submitApproval(
      {
        run_id: run.record.run_id,
        tool: pending.tool,
        arguments: args,
        approved_by: decision.approvedBy,
      },
      options,
    );

    if (
      (approval.status === "accepted" || approval.status === "duplicate") &&
      approval.idempotency_key !== expectedFingerprint
    ) {
      throw new FingerprintMismatchError(expectedFingerprint, approval.idempotency_key);
    }

    return {
      run,
      approval,
      declinedReason: null,
      expectedFingerprint,
    };
  }
}
