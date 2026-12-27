from __future__ import annotations

import random

from agent_stack.gateway.governance import (
    AuditLedger,
    FinOpsBudgetGate,
    check_tool_access,
    evaluate_telemetry_drift,
)


def test_rbac_tool_acl_matrix() -> None:
    assert check_tool_access("viewer", "search_docs").allowed is True
    assert check_tool_access("viewer", "approve_action").allowed is False
    assert check_tool_access("engineer", "inspect_step").allowed is True
    assert check_tool_access("engineer", "approve_action").allowed is False
    assert check_tool_access("approver", "approve_action").allowed is True
    assert check_tool_access("admin", "any_future_tool").allowed is True
    assert check_tool_access("guest", "search_docs").allowed is False


def test_audit_ledger_detects_tampering() -> None:
    ledger = AuditLedger(":memory:")
    try:
        ledger.append("t1", "eng", {"tool": "inspect_step", "ok": True})
        ledger.append("t1", "appr", {"tool": "approve_action", "ok": True})
        ok_res = ledger.verify_audit_chain()
        assert ok_res["ok"] is True
        assert ok_res["rows_checked"] == 2

        # Tamper with row 1 payload directly in SQLite.
        ledger.raw_conn().execute(
            "UPDATE audit_events SET payload_json = ? WHERE seq = 1",
            ('{"ok":false,"tool":"inspect_step"}',),
        )
        ledger.raw_conn().commit()
        bad_res = ledger.verify_audit_chain()
        assert bad_res["ok"] is False
        assert bad_res["broken_seq"] == 1
        assert bad_res["reason"] == "entry_hash_mismatch"
    finally:
        ledger.close()


def test_finops_budget_gate_enforces_cutoff() -> None:
    gate = FinOpsBudgetGate(cost_per_1k_tokens_usd=0.01)
    gate.set_limit("aero-team", 0.05)
    assert gate.check_and_record("aero-team", 3000)["allowed"] is True
    assert gate.check_and_record("aero-team", 2000)["allowed"] is True
    denied = gate.check_and_record("aero-team", 500)
    assert denied["allowed"] is False
    assert denied["reason"] == "finops_budget_exceeded"


def test_psi_drift_monitor_separates_normal_vs_shifted() -> None:
    rng = random.Random(42)
    baseline = [max(1.0, rng.gauss(20.0, 3.0)) for _ in range(400)]
    normal = [max(1.0, rng.gauss(20.2, 3.1)) for _ in range(400)]
    shifted = [max(1.0, rng.gauss(34.0, 6.0)) for _ in range(400)]

    ok = evaluate_telemetry_drift(baseline, normal)
    alert = evaluate_telemetry_drift(baseline, shifted)
    assert ok["status"] == "ok"
    assert ok["psi"] < 0.10
    assert alert["status"] == "alert"
    assert alert["psi"] >= 0.25
    assert alert["p95_ratio"] > 1.5
