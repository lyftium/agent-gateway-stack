import { useEffect, useMemo, useRef, useState } from "react";
import {
  createLiveRun,
  fetchReadyz,
  OfflineAgentSimulator,
  SAMPLE_SCENARIOS,
  submitLiveApproval,
} from "./api";
import {
  appendAuditEntry,
  checkRolePermission,
  computeApprovalFingerprint,
  verifyAuditEntries,
} from "./governance";
import type {
  ApprovalResponse,
  AuditEntry,
  ReadyzResponse,
  RoleName,
  RunResponse,
} from "./types";

const ROLES: readonly RoleName[] = ["viewer", "engineer", "approver", "admin"];

export function App() {
  const simulator = useMemo(() => new OfflineAgentSimulator(), []);
  const [mode, setMode] = useState<"offline" | "live">("offline");
  const [role, setRole] = useState<RoleName>("approver");
  const [ready, setReady] = useState<ReadyzResponse | null>(null);
  const [readyError, setReadyError] = useState<string | null>(null);

  const [task, setTask] = useState<string>(SAMPLE_SCENARIOS[1].task);
  const [maxSteps, setMaxSteps] = useState<number>(6);
  const [running, setRunning] = useState<boolean>(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [runResult, setRunResult] = useState<RunResponse | null>(null);

  const [pendingFingerprint, setPendingFingerprint] = useState<string | null>(null);
  const [approvedBy, setApprovedBy] = useState<string>("ops-lead");
  const [approvalToken, setApprovalToken] = useState<string>("dev-agent-key");
  const [approving, setApproving] = useState<boolean>(false);
  const [approvalReply, setApprovalReply] = useState<{
    httpStatus: number;
    body: ApprovalResponse;
  } | null>(null);

  const [auditLog, setAuditLog] = useState<readonly AuditEntry[]>([]);
  const [chainValid, setChainValid] = useState<boolean>(true);
  const [brokenSeq, setBrokenSeq] = useState<number | null>(null);
  const [cleanSnapshot, setCleanSnapshot] = useState<readonly AuditEntry[] | null>(null);

  useEffect(() => {
    if (mode === "offline") {
      setReady({
        status: "offline-replay",
        model: "scripted-offline-replay",
        tools: [
          "convert_units",
          "isa_atmosphere",
          "search_engineering_docs",
          "submit_simulation_job",
          "tolerance_stackup",
        ],
      });
      setReadyError(null);
      return;
    }

    let cancelled = false;
    fetchReadyz()
      .then((res) => {
        if (!cancelled) {
          setReady(res);
          setReadyError(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setReady(null);
          setReadyError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mode]);

  useEffect(() => {
    const pending = runResult?.pending_call;
    if (!pending) {
      setPendingFingerprint(null);
      return;
    }
    const version =
      pending.tool_version ??
      runResult?.record.tool_versions[pending.tool] ??
      "1.0.0";
    let cancelled = false;
    computeApprovalFingerprint(pending.tool, pending.arguments, version).then((fp) => {
      if (!cancelled) setPendingFingerprint(fp);
    });
    return () => {
      cancelled = true;
    };
  }, [runResult]);

  const bootedRef = useRef(false);

  useEffect(() => {
    if (bootedRef.current || mode !== "offline") return;
    bootedRef.current = true;
    let cancelled = false;
    const initialTask = SAMPLE_SCENARIOS[1].task;
    simulator.run(initialTask).then(async (response) => {
      if (cancelled) return;
      setRunResult(response);
      const nextLog = await appendAuditEntry(
        [],
        "ops-lead",
        "approver",
        `agent.run:${response.record.run_id}`,
        response.status,
      );
      if (!cancelled) setAuditLog(nextLog);
    });
    return () => {
      cancelled = true;
    };
  }, [mode, simulator]);

  useEffect(() => {
    verifyAuditEntries(auditLog).then((res) => {
      setChainValid(res.ok);
      setBrokenSeq(res.brokenSeq);
    });
  }, [auditLog]);

  const approvalRbac = checkRolePermission(role, "approve_action");

  function handleSimulateTamper() {
    if (auditLog.length === 0) return;
    if (!cleanSnapshot) {
      setCleanSnapshot(auditLog);
    }
    const next = auditLog.map((entry, idx) =>
      idx === auditLog.length - 1
        ? { ...entry, status: "tampered_override" }
        : entry,
    );
    setAuditLog(next);
  }

  function handleRestoreChain() {
    if (!cleanSnapshot) return;
    setAuditLog(cleanSnapshot);
    setCleanSnapshot(null);
  }

  async function executeTask(promptText: string) {
    if (!promptText.trim()) return;
    setRunning(true);
    setRunError(null);
    setApprovalReply(null);
    try {
      const response =
        mode === "offline"
          ? await simulator.run(promptText)
          : await createLiveRun(promptText, maxSteps);
      setRunResult(response);
      const baseLog = cleanSnapshot ?? auditLog;
      if (cleanSnapshot) setCleanSnapshot(null);
      const nextLog = await appendAuditEntry(
        baseLog,
        approvedBy || "operator",
        role,
        `agent.run:${response.record.run_id}`,
        response.status,
      );
      setAuditLog(nextLog);
    } catch (err: unknown) {
      setRunError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  }

  async function handleRun(e: React.FormEvent) {
    e.preventDefault();
    await executeTask(task);
  }

  async function handleApprove(e: React.FormEvent) {
    e.preventDefault();
    if (!runResult?.pending_call) return;
    const baseLog = cleanSnapshot ?? auditLog;
    if (cleanSnapshot) setCleanSnapshot(null);
    if (!approvalRbac.allowed) {
      setApprovalReply({
        httpStatus: 403,
        body: { status: "rejected", error: approvalRbac.reason },
      });
      const deniedLog = await appendAuditEntry(
        baseLog,
        approvedBy || "operator",
        role,
        `approval:${runResult.pending_call.tool}`,
        approvalRbac.reason,
      );
      setAuditLog(deniedLog);
      return;
    }

    setApproving(true);
    try {
      const req = {
        run_id: runResult.record.run_id,
        tool: runResult.pending_call.tool,
        arguments: runResult.pending_call.arguments,
        approved_by: approvedBy.trim() || "operator",
      };
      const out =
        mode === "offline"
          ? await simulator.approve(req, approvalToken)
          : await submitLiveApproval(req, approvalToken);
      setApprovalReply(out);
      const nextLog = await appendAuditEntry(
        baseLog,
        req.approved_by,
        role,
        `approval:${req.tool}`,
        `${out.body.status} (${out.httpStatus})`,
      );
      setAuditLog(nextLog);
    } catch (err: unknown) {
      setApprovalReply({
        httpStatus: 500,
        body: { status: "rejected", error: err instanceof Error ? err.message : String(err) },
      });
    } finally {
      setApproving(false);
    }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand-wrap">
          <h1>Agent Gateway Studio</h1>
          <div className="brand-sub">
            FastAPI + React/TypeScript · Tool-call trace, SHA-256 approval gate &amp; RBAC audit
          </div>
        </div>
        <div className="controls">
          <div className="seg" role="group" aria-label="Backend mode">
            <button
              type="button"
              className={mode === "offline" ? "active" : ""}
              onClick={() => setMode("offline")}
            >
              Offline Replay
            </button>
            <button
              type="button"
              className={mode === "live" ? "active" : ""}
              onClick={() => setMode("live")}
            >
              Live FastAPI (:8000)
            </button>
          </div>
          <label className="muted" htmlFor="role-select">
            Role
          </label>
          <select
            id="role-select"
            value={role}
            onChange={(e) => setRole(e.target.value as RoleName)}
          >
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <span className={`pill ${ready ? "ok" : "err"}`}>
            {ready ? `${ready.status} · ${ready.tools.length} tools` : `unreachable (${readyError})`}
          </span>
        </div>
      </header>

      <div className="grid">
        <div>
          <section className="card composer">
            <h2>
              <span>1. Agent Task Runner</span>
              <span className="pill">{mode === "offline" ? "deterministic mock" : "POST /v1/agent/runs"}</span>
            </h2>
            <div className="scenarios">
              {SAMPLE_SCENARIOS.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={task === s.task ? "chip active" : "chip"}
                  onClick={() => {
                    setTask(s.task);
                    void executeTask(s.task);
                  }}
                >
                  {s.label}
                </button>
              ))}
            </div>
            <form onSubmit={handleRun}>
              <textarea
                value={task}
                onChange={(e) => setTask(e.target.value)}
                placeholder="Enter an engineering query or simulation job request..."
                aria-label="Agent task prompt"
              />
              <div className="row">
                <label className="muted">
                  max_steps: <strong>{maxSteps}</strong>{" "}
                  <input
                    type="range"
                    min={1}
                    max={10}
                    value={maxSteps}
                    onChange={(e) => setMaxSteps(Number(e.target.value))}
                  />
                </label>
                <button className="btn" type="submit" disabled={running}>
                  {running ? "Running..." : "Execute Run"}
                </button>
              </div>
            </form>
            {runError && (
              <p className="pill err" style={{ marginTop: 10 }}>
                Error: {runError}
              </p>
            )}
          </section>

          <section className="card">
            <h2>
              <span>2. Execution Trace &amp; Tool Outcomes</span>
              {runResult && (
                <span
                  className={`pill ${
                    runResult.status === "completed"
                      ? "ok"
                      : runResult.status === "awaiting_approval"
                        ? "warn"
                        : "err"
                  }`}
                >
                  {runResult.status}
                </span>
              )}
            </h2>
            {!runResult ? (
              <p className="muted">
                Run a scenario above to inspect typed tool arguments, validation errors, token usage, and approval pauses.
              </p>
            ) : (
              <>
                <div className="meta-grid">
                  <div className="meta-box">
                    <div className="k">run_id</div>
                    <div className="v">{runResult.record.run_id}</div>
                  </div>
                  <div className="meta-box">
                    <div className="k">model</div>
                    <div className="v">{runResult.record.model}</div>
                  </div>
                  <div className="meta-box">
                    <div className="k">duration</div>
                    <div className="v">{runResult.record.duration_ms} ms</div>
                  </div>
                  <div className="meta-box">
                    <div className="k">tokens</div>
                    <div className="v">{runResult.usage?.total_tokens ?? "—"}</div>
                  </div>
                </div>
                {runResult.answer && (
                  <div className="answer-box">
                    <div className="muted" style={{ marginBottom: 4 }}>
                      Assistant response
                    </div>
                    <div>{runResult.answer}</div>
                  </div>
                )}
                {runResult.steps.map((step) => (
                  <article key={step.index} className="step">
                    <div className="step-head">
                      <span>
                        #{step.index} · {step.tool} ({step.duration_ms} ms)
                      </span>
                      <span
                        className={`pill ${
                          step.outcome === "ok"
                            ? "ok"
                            : step.outcome === "awaiting_approval"
                              ? "warn"
                              : "err"
                        }`}
                      >
                        {step.outcome}
                      </span>
                    </div>
                    <pre>
                      {JSON.stringify(
                        {
                          arguments: step.arguments,
                          result: step.result ?? null,
                          error: step.error ?? null,
                        },
                        null,
                        2,
                      )}
                    </pre>
                  </article>
                ))}
              </>
            )}
          </section>
        </div>

        <div>
          <section className="card">
            <h2>
              <span>3. Human Approval Gate</span>
              <span className={`pill ${approvalRbac.allowed ? "ok" : "err"}`}>
                RBAC: {approvalRbac.allowed ? `${role} allowed` : `${role} denied`}
              </span>
            </h2>
            {!runResult?.pending_call ? (
              <p className="muted">
                No side-effect call pending. Trigger the <strong>Submit CFD Job</strong> scenario to test pending-run binding, client-side SHA-256 fingerprinting, and accept-once idempotency.
              </p>
            ) : (
              <>
                <div className="muted" style={{ marginBottom: 6 }}>
                  Canonical SHA-256 fingerprint (Python &amp; TS parity)
                </div>
                <div className="hash">{pendingFingerprint ?? "computing..."}</div>
                <div className="step">
                  <div className="step-head">
                    <span>pending_call: {runResult.pending_call.tool}</span>
                  </div>
                  <pre>{JSON.stringify(runResult.pending_call.arguments, null, 2)}</pre>
                </div>
                <form onSubmit={handleApprove}>
                  <div className="field">
                    <label htmlFor="approved-by">Operator ID (`approved_by`)</label>
                    <input
                      id="approved-by"
                      value={approvedBy}
                      onChange={(e) => setApprovedBy(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="approval-token">Bearer approval token</label>
                    <input
                      id="approval-token"
                      type="password"
                      value={approvalToken}
                      onChange={(e) => setApprovalToken(e.target.value)}
                    />
                  </div>
                  <div className="row">
                    <button className="btn" type="submit" disabled={approving}>
                      {approving ? "Submitting..." : "Approve Pending Call"}
                    </button>
                    <span className="muted">Submit twice to test duplicate guard</span>
                  </div>
                </form>
                {approvalReply && (
                  <div className="step" style={{ marginTop: 12 }}>
                    <div className="step-head">
                      <span>HTTP {approvalReply.httpStatus}</span>
                      <span
                        className={`pill ${
                          approvalReply.body.status === "accepted"
                            ? "ok"
                            : approvalReply.body.status === "duplicate"
                              ? "warn"
                              : "err"
                        }`}
                      >
                        {approvalReply.body.status}
                      </span>
                    </div>
                    <pre>{JSON.stringify(approvalReply.body, null, 2)}</pre>
                  </div>
                )}
              </>
            )}
          </section>

          <section className="card">
            <h2>
              <span>4. Session SHA-256 Audit Chain</span>
              <span className={`pill ${chainValid ? "ok" : "err"}`}>
                {chainValid
                  ? `verified (${auditLog.length})`
                  : `tamper detected (#${brokenSeq ?? "?"})`}
              </span>
            </h2>
            {auditLog.length === 0 ? (
              <p className="muted">
                Every run and approval decision is linked via SHA-256 hash chaining (`prev_hash → entry_hash`).
              </p>
            ) : (
              <div>
                <div className="audit-actions">
                  <span className="muted">
                    {chainValid
                      ? "All prev_hash links match canonical digests."
                      : `Entry #${brokenSeq ?? "?"} hash mismatch after mutation.`}
                  </span>
                  {chainValid ? (
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={handleSimulateTamper}
                    >
                      Simulate Tamper
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={handleRestoreChain}
                    >
                      Restore Chain
                    </button>
                  )}
                </div>
                {auditLog.map((entry) => (
                  <div
                    key={entry.seq}
                    className={
                      entry.seq === brokenSeq ? "audit-row tampered" : "audit-row"
                    }
                  >
                    <span>#{entry.seq}</span>
                    <div>
                      <div>
                        {entry.action} · <strong>{entry.status}</strong>
                      </div>
                      <div className="muted">
                        {entry.actor} ({entry.role}) · {entry.entry_hash.slice(0, 16)}…
                      </div>
                    </div>
                    <span className="muted">{entry.timestamp.slice(11, 19)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
