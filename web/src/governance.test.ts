import { describe, expect, it } from "vitest";
import { OfflineAgentSimulator } from "./api";
import {
  appendAuditEntry,
  canonicalJson,
  checkRolePermission,
  computeApprovalFingerprint,
  verifyAuditEntries,
} from "./governance";

describe("governance & approval parity", () => {
  it("serializes canonical JSON with recursively sorted keys", () => {
    const out = canonicalJson({ b: 2, a: { z: true, m: [3, { y: 1, x: 0 }] } });
    expect(out).toBe('{"a":{"m":[3,{"x":0,"y":1}],"z":true},"b":2}');
  });

  it("matches Python approval_fingerprint SHA-256 output identically", async () => {
    const fpA = await computeApprovalFingerprint(
      "submit_simulation_job",
      { solver: "cfd", mesh_cells: 100000, case_name: "wing-section" },
      "1.0.0",
    );
    const fpB = await computeApprovalFingerprint(
      "submit_simulation_job",
      { case_name: "wing-section", mesh_cells: 100000, solver: "cfd" },
      "1.0.0",
    );
    expect(fpA).toBe(fpB);
    expect(fpA).toBe("d9f41086f7fff8cf964f1462d29cf967ef1307bd8b1faa82f1da336a55b79361");
  });

  it("enforces least-privilege RBAC for approval actions", () => {
    expect(checkRolePermission("viewer", "approve_action").allowed).toBe(false);
    expect(checkRolePermission("engineer", "approve_action").allowed).toBe(false);
    expect(checkRolePermission("approver", "approve_action").allowed).toBe(true);
    expect(checkRolePermission("admin", "approve_action").allowed).toBe(true);
  });

  it("detects audit chain tampering immediately", async () => {
    let entries = await appendAuditEntry([], "alice", "engineer", "agent.run:1", "awaiting_approval");
    entries = await appendAuditEntry(entries, "bob", "approver", "approval:cfd", "accepted");
    expect((await verifyAuditEntries(entries)).ok).toBe(true);

    const tampered = [
      entries[0]!,
      { ...entries[1]!, status: "rejected" },
    ];
    const check = await verifyAuditEntries(tampered);
    expect(check.ok).toBe(false);
    expect(check.brokenSeq).toBe(2);
  });
});

describe("OfflineAgentSimulator approval workflow", () => {
  it("enforces awaiting_approval -> accepted -> duplicate idempotency", async () => {
    const sim = new OfflineAgentSimulator();
    const run = await sim.run("Submit a CFD simulation job for wing-section");
    expect(run.status).toBe("awaiting_approval");
    expect(run.pending_call?.tool).toBe("submit_simulation_job");

    const req = {
      run_id: run.record.run_id,
      tool: run.pending_call!.tool,
      arguments: run.pending_call!.arguments,
      approved_by: "ops-lead",
    };

    const unauth = await sim.approve(req, "");
    expect(unauth.httpStatus).toBe(401);

    const first = await sim.approve(req, "dev-agent-key");
    expect(first.httpStatus).toBe(200);
    expect(first.body.status).toBe("accepted");
    expect(first.body.job_id).toMatch(/^job-[0-9a-f]{12}$/);

    const second = await sim.approve(req, "dev-agent-key");
    expect(second.httpStatus).toBe(200);
    expect(second.body.status).toBe("duplicate");
    expect(second.body.idempotency_key).toBe(first.body.idempotency_key);
  });

  it("returns grounded hybrid RRF citations for the RAG scenario", async () => {
    const sim = new OfflineAgentSimulator();
    const run = await sim.run(
      "Search engineering docs for ASME Y14.5 GD&T tolerance and approval idempotency.",
    );
    expect(run.status).toBe("completed");
    expect(run.pending_call).toBeNull();
    expect(run.steps[0]?.tool).toBe("search_engineering_docs");
    const result = run.steps[0]?.result as {
      mode: string;
      hits: Array<{ doc_id: string }>;
    };
    expect(result.mode).toBe("hybrid_rrf");
    expect(result.hits.map((h) => h.doc_id)).toEqual(["ag-02", "gdt-01", "gdt-02"]);
  });
});
