"""Human-approved side effects with idempotency keys and pending-run binding.

The agent loop never executes `requires_approval` tools. When a run stops with
`awaiting_approval`, the agent service registers `(run_id, fingerprint)` in the
`ApprovalLedger`. After a human reviews `pending_call`, the authenticated
operator invokes `POST /v1/agent/approvals` with that `run_id`. A second submit
with the same fingerprint returns `duplicate` instead of re-queuing; an
unproposed job or tampered arguments are rejected.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from agent_stack.agent.tools import TOOLS, Tool
from agent_stack.common import sha256_hex


def approval_fingerprint(tool_name: str, arguments: dict[str, Any], tool_version: str) -> str:
    blob = json.dumps(
        {"tool": tool_name, "arguments": arguments, "tool_version": tool_version},
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_hex(blob)


@dataclass
class ApprovalLedger:
    """In-memory accept-once ledger with pending-run binding (swap for Redis/DB in prod)."""

    _accepted: set[str] = field(default_factory=set)
    _pending: dict[str, set[str]] = field(default_factory=dict)

    def register_pending(self, run_id: str, key: str) -> None:
        """Record that `run_id` proposed a side-effect call with fingerprint `key`."""
        self._pending.setdefault(run_id, set()).add(key)

    def is_pending(self, run_id: str, key: str) -> bool:
        """Return True iff `(run_id, key)` was proposed by an awaiting_approval run."""
        return key in self._pending.get(run_id, ())

    def seen(self, key: str) -> bool:
        return key in self._accepted

    def claim(self, key: str) -> bool:
        """Return True if this is the first claim; False if already accepted."""
        if key in self._accepted:
            return False
        self._accepted.add(key)
        return True


def execute_approved(
    tool_name: str,
    arguments: dict[str, Any],
    ledger: ApprovalLedger,
    *,
    run_id: str | None = None,
    tools: dict[str, Tool] | None = None,
) -> dict[str, Any]:
    """Run a previously reviewed side-effect tool at most once per fingerprint.

    Does **not** call tools that raise on direct invoke; records an accepted
    queue intent. Unknown / non-approval tools are rejected. When `run_id` is
    supplied (always required on the HTTP endpoint), the `(run_id, fingerprint)`
    pair must have been registered by an `awaiting_approval` run.
    """
    registry = tools if tools is not None else TOOLS
    tool = registry.get(tool_name)
    if tool is None:
        return {"status": "rejected", "error": f"unknown tool {tool_name!r}"}
    if not tool.requires_approval:
        return {
            "status": "rejected",
            "error": f"{tool_name!r} does not require approval; call it via the agent loop",
        }
    try:
        validated = tool.args.model_validate(arguments).model_dump()
    except Exception as exc:  # noqa: BLE001 — surface validation to caller
        return {"status": "rejected", "error": f"invalid arguments: {exc}"}

    key = approval_fingerprint(tool_name, validated, tool.version)
    if run_id is not None and not ledger.is_pending(run_id, key):
        return {
            "status": "rejected",
            "error": "approval not bound to a pending run",
            "idempotency_key": key,
        }

    if not ledger.claim(key):
        return {
            "status": "duplicate",
            "idempotency_key": key,
            "tool": tool_name,
            "arguments": validated,
        }
    # Demonstrator: accept the job record without talking to a real queue.
    return {
        "status": "accepted",
        "idempotency_key": key,
        "tool": tool_name,
        "tool_version": tool.version,
        "arguments": validated,
        "job_id": f"job-{key[:12]}",
    }
