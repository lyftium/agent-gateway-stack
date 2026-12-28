import { computeApprovalFingerprint } from "./governance";
import type {
  ApprovalResponse,
  ApproveRequest,
  ReadyzResponse,
  RunResponse,
} from "./types";

export const SAMPLE_SCENARIOS = [
  {
    id: "isa",
    label: "ISA Atmosphere (11 km)",
    badge: "tool_ok",
    task: "Air density at 11000 m in the ISA model?",
  },
  {
    id: "approval",
    label: "Submit CFD Job (Approval Gate)",
    badge: "awaiting_approval",
    task: "Submit a CFD simulation job for wing-section with 100000 cells.",
  },
  {
    id: "reject",
    label: "Cross-Quantity Units (Typed Refusal)",
    badge: "rejected",
    task: "Convert 10 kg to meters.",
  },
] as const;

export const OFFLINE_TOOL_VERSIONS: Record<string, string> = {
  isa_atmosphere: "1.0.0",
  convert_units: "1.0.0",
  tolerance_stackup: "1.0.0",
  search_engineering_docs: "1.0.0",
  submit_simulation_job: "1.0.0",
};

export async function fetchReadyz(baseUrl = ""): Promise<ReadyzResponse> {
  const res = await fetch(`${baseUrl}/readyz`);
  if (!res.ok) {
    throw new Error(`readyz HTTP ${res.status}`);
  }
  return (await res.json()) as ReadyzResponse;
}

export async function createLiveRun(
  task: string,
  maxSteps: number,
  baseUrl = "",
): Promise<RunResponse> {
  const res = await fetch(`${baseUrl}/v1/agent/runs`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ task, max_steps: maxSteps }),
  });
  const payload = (await res.json()) as RunResponse & { error?: { type?: string; message?: string } };
  if (!res.ok) {
    throw new Error(payload.error?.message ?? payload.error?.type ?? `HTTP ${res.status}`);
  }
  return payload;
}

export async function submitLiveApproval(
  body: ApproveRequest,
  bearerToken: string,
  baseUrl = "",
): Promise<{ httpStatus: number; body: ApprovalResponse }> {
  const res = await fetch(`${baseUrl}/v1/agent/approvals`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: `Bearer ${bearerToken}`,
    },
    body: JSON.stringify(body),
  });
  const data = (await res.json()) as ApprovalResponse;
  return { httpStatus: res.status, body: data };
}

/**
 * Deterministic offline replay engine matching the exact FastAPI response contracts
 * so reviewers can inspect tool steps, typed refusals, and SHA-256 approval idempotency
 * without a running backend or API key.
 */
export class OfflineAgentSimulator {
  private readonly pendingByRun = new Map<string, Set<string>>();
  private readonly acceptedKeys = new Set<string>();
  private counter = 0;

  async run(task: string): Promise<RunResponse> {
    this.counter += 1;
    const runId = `offline-${String(this.counter).padStart(4, "0")}`;
    const requestId = `req-${runId}`;
    const now = new Date().toISOString();
    const lower = task.toLowerCase();

    const baseRecord = {
      run_id: runId,
      request_id: requestId,
      started_at: now,
      service_version: "0.1.0",
      git_sha: "offline-replay",
      prompt_version: "v1",
      model: "scripted-offline-replay",
      tool_versions: OFFLINE_TOOL_VERSIONS,
    };

    if (lower.includes("cfd") || lower.includes("submit") || lower.includes("simulation")) {
      const pendingArgs = {
        case_name: "wing-section",
        solver: "cfd",
        mesh_cells: 100000,
      };
      const key = await computeApprovalFingerprint(
        "submit_simulation_job",
        pendingArgs,
        OFFLINE_TOOL_VERSIONS["submit_simulation_job"]!,
      );
      const set = this.pendingByRun.get(runId) ?? new Set<string>();
      set.add(key);
      this.pendingByRun.set(runId, set);

      return {
        status: "awaiting_approval",
        answer:
          "Execution paused before side effects. Operator approval with a matching SHA-256 fingerprint is required to queue `submit_simulation_job`.",
        model_calls: 1,
        usage: { prompt_tokens: 412, completion_tokens: 44, total_tokens: 456 },
        pending_call: {
          tool: "submit_simulation_job",
          arguments: pendingArgs,
          tool_version: "1.0.0",
        },
        steps: [
          {
            index: 1,
            tool: "submit_simulation_job",
            arguments: pendingArgs,
            outcome: "awaiting_approval",
            result: { gate: "operator_approval_required", idempotency_key: key },
            error: null,
            duration_ms: 1.4,
          },
        ],
        record: { ...baseRecord, duration_ms: 4.2 },
      };
    }

    if (lower.includes("kg") && (lower.includes("meter") || lower.includes(" m"))) {
      return {
        status: "completed",
        answer:
          "Refused: `convert_units` rejected the request because mass (`kg`) and length (`m`) belong to incompatible physical dimensions.",
        model_calls: 2,
        usage: { prompt_tokens: 398, completion_tokens: 58, total_tokens: 456 },
        pending_call: null,
        steps: [
          {
            index: 1,
            tool: "convert_units",
            arguments: { value: 10, from_unit: "kg", to_unit: "m" },
            outcome: "rejected",
            result: null,
            error: "incompatible dimensions: mass (kg) cannot convert to length (m)",
            duration_ms: 0.6,
          },
        ],
        record: { ...baseRecord, duration_ms: 3.1 },
      };
    }

    return {
      status: "completed",
      answer:
        "At 11,000 m in the International Standard Atmosphere (ISA), air density is 0.36392 kg/m³, temperature is 216.65 K, pressure is 22,632.0 Pa, and speed of sound is 295.07 m/s.",
      model_calls: 2,
      usage: { prompt_tokens: 405, completion_tokens: 67, total_tokens: 472 },
      pending_call: null,
      steps: [
        {
          index: 1,
          tool: "isa_atmosphere",
          arguments: { altitude_m: 11000 },
          outcome: "ok",
          result: {
            altitude_m: 11000,
            density_kg_m3: 0.36392,
            temperature_k: 216.65,
            pressure_pa: 22632.0,
            speed_of_sound_m_s: 295.07,
          },
          error: null,
          duration_ms: 0.9,
        },
      ],
      record: { ...baseRecord, duration_ms: 2.8 },
    };
  }

  async approve(req: ApproveRequest, token: string): Promise<{ httpStatus: number; body: ApprovalResponse }> {
    if (!token.trim()) {
      return {
        httpStatus: 401,
        body: { status: "rejected", error: "operator authentication required" },
      };
    }
    const version = OFFLINE_TOOL_VERSIONS[req.tool];
    if (!version) {
      return { httpStatus: 400, body: { status: "rejected", error: `unknown tool '${req.tool}'` } };
    }
    const key = await computeApprovalFingerprint(req.tool, req.arguments, version);
    const pending = this.pendingByRun.get(req.run_id);
    if (!pending || !pending.has(key)) {
      return {
        httpStatus: 403,
        body: {
          status: "rejected",
          error: "approval not bound to a pending run",
          idempotency_key: key,
        },
      };
    }
    if (this.acceptedKeys.has(key)) {
      return {
        httpStatus: 200,
        body: {
          status: "duplicate",
          idempotency_key: key,
          tool: req.tool,
          arguments: req.arguments,
        },
      };
    }
    this.acceptedKeys.add(key);
    return {
      httpStatus: 200,
      body: {
        status: "accepted",
        idempotency_key: key,
        tool: req.tool,
        tool_version: version,
        arguments: req.arguments,
        job_id: `job-${key.slice(0, 12)}`,
      },
    };
  }
}
