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
  {
    id: "rag",
    label: "Hybrid RAG + Citations",
    badge: "grounded",
    task: "Search engineering docs for ASME Y14.5 GD&T tolerance and approval idempotency.",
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

    if (
      lower.includes("search") ||
      lower.includes("doc") ||
      lower.includes("rag") ||
      lower.includes("gd&t") ||
      lower.includes("asme") ||
      lower.includes("idempotency")
    ) {
      return {
        status: "completed",
        answer:
          "Grounded answer [ag-02][gdt-01][gdt-02]: Side-effecting tools marked requires_approval=True halt with awaiting_approval and bind POST /v1/agent/approvals to a canonical-JSON SHA-256 fingerprint accepted once [ag-02]. Under ASME Y14.5, a datum reference frame (A|B|C) constrains six degrees of freedom [gdt-01], and applying MMC (M) grants bonus positional tolerance equal to size departure from Maximum Material Condition [gdt-02].",
        model_calls: 2,
        usage: { prompt_tokens: 468, completion_tokens: 94, total_tokens: 562 },
        pending_call: null,
        steps: [
          {
            index: 1,
            tool: "search_engineering_docs",
            arguments: {
              query: "ASME Y14.5 GD&T tolerance approval idempotency",
              top_k: 3,
            },
            outcome: "ok",
            result: {
              status: "ok",
              mode: "hybrid_rrf",
              query: "ASME Y14.5 GD&T tolerance approval idempotency",
              max_bm25: 5.7467,
              max_tfidf: 0.3634,
              citation_grounding: {
                cited_doc_ids: ["ag-02", "gdt-01", "gdt-02"],
                grounded_claims: 3,
                ungrounded_claims: 0,
              },
              hits: [
                {
                  doc_id: "ag-02",
                  domain: "agent_safety",
                  section: "Human Approval Boundary and Idempotency",
                  score: 0.03279,
                  bm25: 5.7467,
                  tfidf_cosine: 0.3634,
                  snippet:
                    "Side-effecting tools marked requires_approval=True halt the loop with status awaiting_approval; POST /v1/agent/approvals computes a canonical-JSON SHA-256 fingerprint and accepts each intent once.",
                },
                {
                  doc_id: "gdt-01",
                  domain: "drafting_gdt",
                  section: "ASME Y14.5 Datum Reference Frame",
                  score: 0.03151,
                  bm25: 5.664,
                  tfidf_cosine: 0.095,
                  snippet:
                    "A feature control frame establishes primary, secondary, and tertiary datum precedence (A|B|C) constraining six degrees of freedom (3 translations, 3 rotations) during inspection setup.",
                },
                {
                  doc_id: "gdt-02",
                  domain: "drafting_gdt",
                  section: "Maximum Material Condition Bonus Tolerance",
                  score: 0.0315,
                  bm25: 2.3642,
                  tfidf_cosine: 0.1168,
                  snippet:
                    "Applying the MMC modifier (M) to a feature of size allows bonus positional tolerance equal to the departure of actual produced size from Maximum Material Condition, checked via functional gage.",
                },
              ],
            },
            error: null,
            duration_ms: 1.8,
          },
        ],
        record: { ...baseRecord, duration_ms: 3.9 },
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
