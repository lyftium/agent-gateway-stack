/**
 * Strict TypeScript schemas mirroring `src/agent_stack/{gateway,agent}/app.py`,
 * `loop.py`, `approval.py`, and `tools.py`.
 */

export type ChatRole = "system" | "user" | "assistant" | "tool";

export interface ToolCallFunction {
  readonly name: string;
  readonly arguments: string;
}

export interface ToolCall {
  readonly id: string;
  readonly type: "function";
  readonly function: ToolCallFunction;
}

export interface ChatMessage {
  readonly role: ChatRole;
  readonly content: string | null;
  readonly tool_calls?: readonly ToolCall[];
  readonly tool_call_id?: string;
}

export interface TokenUsage {
  readonly prompt_tokens: number;
  readonly completion_tokens: number;
  readonly total_tokens?: number;
}

export interface ChatCompletionRequest {
  readonly model: string;
  readonly messages: readonly ChatMessage[];
  readonly max_tokens?: number;
  readonly temperature?: number;
  readonly stream?: boolean;
  readonly tools?: readonly Record<string, unknown>[];
  readonly tool_choice?: "auto" | "none" | Record<string, unknown>;
}

export interface ChatCompletionChoice {
  readonly index: number;
  readonly message: ChatMessage;
  readonly finish_reason: string | null;
}

export interface ChatCompletionResponse {
  readonly id: string;
  readonly object: string;
  readonly created?: number;
  readonly model: string;
  readonly choices: readonly ChatCompletionChoice[];
  readonly usage?: TokenUsage;
}

export interface ChatCompletionChunkDelta {
  readonly role?: ChatRole;
  readonly content?: string | null;
}

export interface ChatCompletionChunkChoice {
  readonly index: number;
  readonly delta: ChatCompletionChunkDelta;
  readonly finish_reason: string | null;
}

export interface ChatCompletionChunk {
  readonly id?: string;
  readonly object?: string;
  readonly model?: string;
  readonly choices: readonly ChatCompletionChunkChoice[];
  readonly usage?: TokenUsage | null;
}

export interface GatewayRouteMetadata {
  readonly requestId: string | null;
  readonly gatewayModel: string | null;
  readonly gatewayUpstream: string | null;
}

export interface ModelDescriptor {
  readonly id: string;
  readonly object: "model";
  readonly owned_by: string;
}

export interface ModelsListResponse {
  readonly object: "list";
  readonly data: readonly ModelDescriptor[];
}

export interface GatewayReadyzResponse {
  readonly status: "ready";
  readonly routes: readonly string[];
}

export interface HealthzResponse {
  readonly status: "ok";
}

export interface AgentReadyzResponse {
  readonly status: "ready";
  readonly model: string;
  readonly tools: readonly AllowedToolName[];
}

export type AllowedToolName =
  | "isa_atmosphere"
  | "convert_units"
  | "tolerance_stackup"
  | "search_engineering_docs"
  | "submit_simulation_job";

export type SupportedUnit =
  | "m"
  | "mm"
  | "in"
  | "ft"
  | "pa"
  | "kpa"
  | "bar"
  | "psi"
  | "n"
  | "kn"
  | "lbf"
  | "kg"
  | "lb"
  | "k"
  | "c"
  | "f";

export interface IsaArgs {
  readonly altitude_m: number;
}

export interface ConvertArgs {
  readonly value: number;
  readonly from_unit: SupportedUnit;
  readonly to_unit: SupportedUnit;
}

export interface StackupDimension {
  readonly nominal: number;
  readonly tolerance: number;
  readonly direction?: 1 | -1;
}

export interface StackupArgs {
  readonly dimensions: readonly StackupDimension[];
}

export interface SubmitJobArgs {
  readonly case_name: string;
  readonly solver: "cfd" | "fea";
  readonly mesh_cells: number;
}

export interface RunRequest {
  readonly task: string;
  readonly max_steps?: number;
}

export type RunStatus = "completed" | "awaiting_approval" | "max_steps";
export type StepOutcome = "ok" | "error" | "approval_required";

export interface AgentStep {
  readonly index: number;
  readonly tool: string;
  readonly arguments: Record<string, unknown> | null;
  readonly outcome: StepOutcome;
  readonly result: Record<string, unknown> | null;
  readonly error: string | null;
  readonly duration_ms: number;
}

export interface PendingCall {
  readonly tool: string;
  readonly arguments: Record<string, unknown> | null;
  readonly tool_version: string;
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
  readonly tool_versions: Readonly<Record<string, string>>;
}

export interface RunResponse {
  readonly status: RunStatus;
  readonly answer: string | null;
  readonly steps: readonly AgentStep[];
  readonly model_calls: number;
  readonly usage: {
    readonly prompt_tokens: number;
    readonly completion_tokens: number;
  };
  readonly pending_call: PendingCall | null;
  readonly record: RunRecord;
}

export interface ApproveRequest {
  readonly run_id: string;
  readonly tool: string;
  readonly arguments: Record<string, unknown>;
  readonly approved_by: string;
}

export interface ApprovalAcceptedResponse {
  readonly status: "accepted";
  readonly idempotency_key: string;
  readonly tool: string;
  readonly tool_version: string;
  readonly arguments: Record<string, unknown>;
  readonly job_id: string;
  readonly request_id: string;
}

export interface ApprovalDuplicateResponse {
  readonly status: "duplicate";
  readonly idempotency_key: string;
  readonly tool: string;
  readonly arguments: Record<string, unknown>;
  readonly request_id: string;
}

export interface ApprovalRejectedResponse {
  readonly status: "rejected";
  readonly error: string;
  readonly request_id: string;
}

export type ApprovalResponse =
  | ApprovalAcceptedResponse
  | ApprovalDuplicateResponse
  | ApprovalRejectedResponse;

export interface RequestOptions {
  readonly requestId?: string;
  readonly timeoutMs?: number;
  readonly signal?: AbortSignal;
}

export interface RetryPolicy {
  readonly maxAttempts: number;
  readonly baseDelayMs: number;
  readonly retryableStatuses?: readonly number[];
}

export interface ClientConfig {
  readonly baseUrl: string;
  readonly apiKey?: string;
  readonly defaultTimeoutMs?: number;
  readonly retry?: Partial<RetryPolicy>;
  readonly fetchImpl?: typeof fetch;
}

export type ApprovalDecision =
  | { readonly approve: true; readonly approvedBy: string }
  | { readonly approve: false; readonly reason?: string };

export interface ApprovalWorkflowResult {
  readonly run: RunResponse;
  readonly approval: ApprovalResponse | null;
  readonly declinedReason: string | null;
  readonly expectedFingerprint: string | null;
}
