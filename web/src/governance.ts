import type { AuditEntry, RoleName } from "./types";

/**
 * Mirrors `agent_stack.gateway.governance.ROLES` for client-side RBAC previews.
 * Authoritative enforcement remains on the FastAPI gateway / agent service.
 */
export const ROLE_PERMISSIONS: Readonly<Record<RoleName, readonly string[]>> = {
  viewer: ["read_status", "search_docs", "list_tools"],
  engineer: [
    "read_status",
    "search_docs",
    "list_tools",
    "convert_units",
    "inspect_step",
    "run_eval",
  ],
  approver: [
    "read_status",
    "search_docs",
    "list_tools",
    "convert_units",
    "inspect_step",
    "run_eval",
    "approve_action",
  ],
  admin: ["*"],
};

export interface RbacCheck {
  readonly allowed: boolean;
  readonly role: RoleName;
  readonly action: string;
  readonly reason: string;
}

export function checkRolePermission(role: RoleName, action: string): RbacCheck {
  const perms = ROLE_PERMISSIONS[role];
  if (perms.includes("*") || perms.includes(action)) {
    return { allowed: true, role, action, reason: "allowed" };
  }
  return {
    allowed: false,
    role,
    action,
    reason: `role_denied:${role}_cannot_call_${action}`,
  };
}

/**
 * Recursive canonical JSON serializer matching Python's
 * `json.dumps(obj, sort_keys=True, separators=(",", ":"))`.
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

export async function sha256Hex(input: string): Promise<string> {
  const bytes = new TextEncoder().encode(input);
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

/**
 * Byte-for-byte parity with `agent_stack.agent.approval.approval_fingerprint`.
 */
export async function computeApprovalFingerprint(
  toolName: string,
  args: Record<string, unknown>,
  toolVersion: string,
): Promise<string> {
  const blob = canonicalJson({
    tool: toolName,
    arguments: args,
    tool_version: toolVersion,
  });
  return sha256Hex(blob);
}

export const GENESIS_HASH = "0".repeat(64);

export async function appendAuditEntry(
  entries: readonly AuditEntry[],
  actor: string,
  role: RoleName,
  action: string,
  status: string,
): Promise<readonly AuditEntry[]> {
  const prev = entries.length > 0 ? entries[entries.length - 1]!.entry_hash : GENESIS_HASH;
  const seq = entries.length + 1;
  const timestamp = new Date().toISOString();
  const entryHash = await sha256Hex(`${prev}|${seq}|${timestamp}|${actor}|${role}|${action}|${status}`);
  return [
    ...entries,
    {
      seq,
      timestamp,
      actor,
      role,
      action,
      status,
      prev_hash: prev,
      entry_hash: entryHash,
    },
  ];
}

export async function verifyAuditEntries(entries: readonly AuditEntry[]): Promise<{
  readonly ok: boolean;
  readonly checked: number;
  readonly brokenSeq: number | null;
}> {
  let expectedPrev = GENESIS_HASH;
  for (const entry of entries) {
    if (entry.prev_hash !== expectedPrev) {
      return { ok: false, checked: entries.length, brokenSeq: entry.seq };
    }
    const recomputed = await sha256Hex(
      `${entry.prev_hash}|${entry.seq}|${entry.timestamp}|${entry.actor}|${entry.role}|${entry.action}|${entry.status}`,
    );
    if (recomputed !== entry.entry_hash) {
      return { ok: false, checked: entries.length, brokenSeq: entry.seq };
    }
    expectedPrev = entry.entry_hash;
  }
  return { ok: true, checked: entries.length, brokenSeq: null };
}
