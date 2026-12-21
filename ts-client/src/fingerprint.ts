import { createHash } from "node:crypto";

/**
 * Recursive canonical JSON serializer matching Python's
 * `json.dumps(obj, sort_keys=True, separators=(",", ":"))` for JSON values.
 */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  const entries: string[] = [];
  for (const key of keys) {
    const val = record[key];
    if (val === undefined) {
      continue;
    }
    entries.push(`${JSON.stringify(key)}:${canonicalJson(val)}`);
  }
  return `{${entries.join(",")}}`;
}

/**
 * Deterministic SHA-256 fingerprint matching
 * `agent_stack.agent.approval.approval_fingerprint(tool_name, arguments, tool_version)`.
 */
export function computeApprovalFingerprint(
  toolName: string,
  args: Record<string, unknown>,
  toolVersion: string,
): string {
  const blob = canonicalJson({
    tool: toolName,
    arguments: args,
    tool_version: toolVersion,
  });
  return createHash("sha256").update(blob, "utf8").digest("hex");
}
