export type RunStatus = "completed" | "awaiting_approval" | "max_steps_reached" | "error";

export type StepOutcome = "ok" | "rejected" | "awaiting_approval" | "error";

export type RoleName = "viewer" | "engineer" | "approver" | "admin";

export interface ReadyzResponse {
  readonly status: string;
  readonly model: string;
  readonly tools: readonly string[];
}

export interface AgentStep {
  readonly index: number;
  readonly tool: string;
  readonly arguments: Record<string, unknown>;
  readonly outcome: StepOutcome;
  readonly result?: Record<string, unknown> | null;
  readonly error?: string | null;
  readonly duration_ms: number;
}

export interface PendingCall {
  readonly tool: string;
  readonly arguments: Record<string, unknown>;
  readonly tool_version?: string;
}

export interface RunRecord {
  readonly run_id: string;
  readonly request_id: string;
  readonly started_at: string;
  readonly duration_ms: number;
  readonly service_version: string;
  readonly git_sha: string;
  readonly prompt_version: string;
  readonly model: string;
  readonly tool_versions: Record<string, string>;
}

export interface TokenUsage {
  readonly prompt_tokens?: number;
  readonly completion_tokens?: number;
  readonly total_tokens?: number;
}

export interface RunResponse {
  readonly status: RunStatus;
  readonly answer: string | null;
  readonly steps: readonly AgentStep[];
  readonly pending_call?: PendingCall | null;
  readonly model_calls: number;
  readonly usage?: TokenUsage;
  readonly record: RunRecord;
}

export interface ApproveRequest {
  readonly run_id: string;
  readonly tool: string;
  readonly arguments: Record<string, unknown>;
  readonly approved_by: string;
}

export interface ApprovalResponse {
  readonly status: "accepted" | "duplicate" | "rejected";
  readonly idempotency_key?: string;
  readonly tool?: string;
  readonly tool_version?: string;
  readonly arguments?: Record<string, unknown>;
  readonly job_id?: string;
  readonly error?: string;
  readonly request_id?: string;
}

export interface AuditEntry {
  readonly seq: number;
  readonly timestamp: string;
  readonly actor: string;
  readonly role: RoleName;
  readonly action: string;
  readonly status: string;
  readonly prev_hash: string;
  readonly entry_hash: string;
}
