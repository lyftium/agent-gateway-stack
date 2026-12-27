"""RBAC ACL, SHA-256 hash-chained SQLite audit log, FinOps budget gate, and PSI drift monitor."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROLES: dict[str, frozenset[str]] = {
    "viewer": frozenset({"read_status", "search_docs", "list_tools"}),
    "engineer": frozenset(
        {"read_status", "search_docs", "list_tools", "convert_units", "inspect_step", "run_eval"}
    ),
    "approver": frozenset(
        {
            "read_status",
            "search_docs",
            "list_tools",
            "convert_units",
            "inspect_step",
            "run_eval",
            "approve_action",
        }
    ),
    "admin": frozenset({"*"}),
}


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    role: str
    tool: str
    reason: str


def check_tool_access(role: str, tool: str) -> AccessDecision:
    """Enforce least-privilege role-based access control for gateway tool & approval calls."""
    norm_role = (role or "").strip().lower()
    norm_tool = (tool or "").strip()
    perms = ROLES.get(norm_role)
    if perms is None:
        return AccessDecision(False, norm_role, norm_tool, f"unknown_role:{norm_role or 'empty'}")
    if "*" in perms or norm_tool in perms:
        return AccessDecision(True, norm_role, norm_tool, "allowed")
    return AccessDecision(
        False,
        norm_role,
        norm_tool,
        f"role_denied:{norm_role}_cannot_call_{norm_tool}",
    )


class FinOpsBudgetGate:
    """Per-tenant cumulative token/USD budget gate with deterministic cutoff."""

    def __init__(self, cost_per_1k_tokens_usd: float = 0.002) -> None:
        if cost_per_1k_tokens_usd < 0:
            raise ValueError("cost_per_1k_tokens_usd must be >= 0")
        self._cost_per_1k = cost_per_1k_tokens_usd
        self._limits_usd: dict[str, float] = {}
        self._spent_usd: dict[str, float] = {}
        self._tokens: dict[str, int] = {}

    def set_limit(self, tenant: str, max_usd: float) -> None:
        if max_usd < 0:
            raise ValueError("max_usd must be >= 0")
        self._limits_usd[tenant] = float(max_usd)

    def estimate_cost_usd(self, tokens: int) -> float:
        return (max(0, int(tokens)) / 1000.0) * self._cost_per_1k

    def check_and_record(self, tenant: str, tokens: int) -> dict[str, Any]:
        limit = self._limits_usd.get(tenant)
        spent = self._spent_usd.get(tenant, 0.0)
        est = self.estimate_cost_usd(tokens)
        if limit is not None and (spent + est) > limit + 1e-12:
            return {
                "allowed": False,
                "reason": "finops_budget_exceeded",
                "tenant": tenant,
                "spent_usd": round(spent, 6),
                "requested_usd": round(est, 6),
                "limit_usd": round(limit, 6),
            }
        self._spent_usd[tenant] = spent + est
        self._tokens[tenant] = self._tokens.get(tenant, 0) + max(0, int(tokens))
        return {
            "allowed": True,
            "reason": "within_budget",
            "tenant": tenant,
            "spent_usd": round(self._spent_usd[tenant], 6),
            "tokens_total": self._tokens[tenant],
            "limit_usd": round(limit, 6) if limit is not None else None,
        }


def _compute_entry_hash(
    prev_hash: str,
    payload_json: str,
    created_ns: int,
    tenant: str,
    actor: str,
) -> str:
    body = f"{prev_hash}|{created_ns}|{tenant}|{actor}|{payload_json}".encode()
    return hashlib.sha256(body).hexdigest()


class AuditLedger:
    """Append-only SQLite audit log protected by a SHA-256 hash chain."""

    GENESIS = "0" * 64

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                created_ns INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                actor TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def append(self, tenant: str, actor: str, payload: dict[str, Any]) -> str:
        row = self._conn.execute(
            "SELECT entry_hash FROM audit_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = row[0] if row else self.GENESIS
        created_ns = time.time_ns()
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        entry_hash = _compute_entry_hash(prev_hash, payload_json, created_ns, tenant, actor)
        self._conn.execute(
            """
            INSERT INTO audit_events
                (created_ns, tenant, actor, payload_json, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (created_ns, tenant, actor, payload_json, prev_hash, entry_hash),
        )
        self._conn.commit()
        return entry_hash

    def verify_audit_chain(self) -> dict[str, Any]:
        rows = self._conn.execute(
            "SELECT seq, created_ns, tenant, actor, payload_json, prev_hash, entry_hash "
            "FROM audit_events ORDER BY seq ASC"
        ).fetchall()
        expected_prev = self.GENESIS
        for seq, created_ns, tenant, actor, payload_json, prev_hash, entry_hash in rows:
            if prev_hash != expected_prev:
                return {
                    "ok": False,
                    "rows_checked": len(rows),
                    "broken_seq": seq,
                    "reason": "prev_hash_mismatch",
                }
            recomputed = _compute_entry_hash(prev_hash, payload_json, created_ns, tenant, actor)
            if recomputed != entry_hash:
                return {
                    "ok": False,
                    "rows_checked": len(rows),
                    "broken_seq": seq,
                    "reason": "entry_hash_mismatch",
                }
            expected_prev = entry_hash
        return {"ok": True, "rows_checked": len(rows), "head_hash": expected_prev}

    def raw_conn(self) -> sqlite3.Connection:
        return self._conn


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def compute_psi(
    baseline: list[float],
    current: list[float],
    *,
    n_bins: int = 10,
    eps: float = 1e-6,
) -> float:
    """Compute Population Stability Index (PSI) using baseline quantile edges."""
    if len(baseline) < 2 or len(current) < 2:
        raise ValueError("baseline and current require at least 2 samples")
    ordered = sorted(baseline)
    edges = [
        ordered[min(len(ordered) - 1, int((i / n_bins) * len(ordered)))]
        for i in range(1, n_bins)
    ]
    unique_edges = sorted(set(edges))

    def histogram(vals: list[float]) -> list[float]:
        counts = [0] * (len(unique_edges) + 1)
        for v in vals:
            placed = False
            for i, edge in enumerate(unique_edges):
                if v <= edge:
                    counts[i] += 1
                    placed = True
                    break
            if not placed:
                counts[-1] += 1
        total = float(len(vals))
        return [max(eps, c / total) for c in counts]

    p = histogram(baseline)
    q = histogram(current)
    psi = sum((qi - pi) * math.log(qi / pi) for pi, qi in zip(p, q, strict=True))
    return round(float(psi), 6)


def evaluate_telemetry_drift(
    baseline_latency_ms: list[float],
    current_latency_ms: list[float],
    *,
    psi_warn: float = 0.10,
    psi_alert: float = 0.25,
    p95_ratio_alert: float = 1.50,
) -> dict[str, Any]:
    """Compare baseline vs current latency telemetry using PSI and p95 shift ratio."""
    psi = compute_psi(baseline_latency_ms, current_latency_ms)
    base_p95 = _percentile(baseline_latency_ms, 95.0)
    curr_p95 = _percentile(current_latency_ms, 95.0)
    p95_ratio = (curr_p95 / base_p95) if base_p95 > 0 else 1.0

    if psi >= psi_alert or p95_ratio >= p95_ratio_alert:
        status = "alert"
    elif psi >= psi_warn:
        status = "warn"
    else:
        status = "ok"

    return {
        "status": status,
        "psi": psi,
        "baseline_p95_ms": round(base_p95, 3),
        "current_p95_ms": round(curr_p95, 3),
        "p95_ratio": round(p95_ratio, 3),
    }
