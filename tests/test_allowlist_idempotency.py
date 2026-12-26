"""Closed tool allowlist + approve-once idempotency for side effects."""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import AGENT_KEY, HostRouter, make_config

from agent_stack.agent.app import create_app as create_agent
from agent_stack.agent.approval import ApprovalLedger, approval_fingerprint, execute_approved
from agent_stack.agent.loop import run_agent
from agent_stack.agent.tools import ALLOWED_TOOL_NAMES, TOOLS, submit_simulation_job
from agent_stack.gateway.app import create_app as create_gateway


def test_registry_matches_closed_allowlist():
    assert set(TOOLS) == ALLOWED_TOOL_NAMES
    assert "bash" not in ALLOWED_TOOL_NAMES
    assert "submit_simulation_job" in ALLOWED_TOOL_NAMES


def test_schemas_only_advertise_allowlisted_names():
    names = {t.schema()["function"]["name"] for t in TOOLS.values()}
    assert names == ALLOWED_TOOL_NAMES


def test_side_effect_fn_refuses_direct_call():
    from agent_stack.agent.tools import SubmitJobArgs

    with pytest.raises(RuntimeError, match="human approval"):
        submit_simulation_job(SubmitJobArgs(case_name="direct", solver="cfd", mesh_cells=100))


@pytest.mark.anyio
async def test_unknown_tool_is_allowlist_miss_not_execution():
    calls = []

    async def llm(messages, tools):
        calls.append(1)
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "x",
                                    "type": "function",
                                    "function": {
                                        "name": "rm_rf",
                                        "arguments": "{}",
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {},
            }
        return {
            "choices": [{"message": {"role": "assistant", "content": "done"}}],
            "usage": {},
        }

    run = await run_agent("delete everything", llm, TOOLS)
    assert run.steps[0].outcome == "error"
    assert "unknown tool" in json.loads(run.steps[0].error)["error"]


def test_execute_approved_is_idempotent():
    ledger = ApprovalLedger()
    args = {"case_name": "wing-box", "solver": "fea", "mesh_cells": 5000}
    first = execute_approved("submit_simulation_job", args, ledger)
    second = execute_approved("submit_simulation_job", args, ledger)
    assert first["status"] == "accepted"
    assert second["status"] == "duplicate"
    assert first["idempotency_key"] == second["idempotency_key"]
    assert first["idempotency_key"] == approval_fingerprint(
        "submit_simulation_job", args, TOOLS["submit_simulation_job"].version
    )


def test_execute_approved_rejects_non_approval_tools():
    out = execute_approved("isa_atmosphere", {"altitude_m": 0}, ApprovalLedger())
    assert out["status"] == "rejected"


def _approval_client(mock_app, approval_token: str = "op-secret-token") -> httpx.AsyncClient:
    gateway = create_gateway(
        make_config(["mock"]),
        client=httpx.AsyncClient(transport=HostRouter({"mock": mock_app})),
    )
    agent = create_agent(
        gateway_url="http://gateway/v1",
        api_key=AGENT_KEY,
        model="chat",
        client=httpx.AsyncClient(transport=HostRouter({"gateway": gateway})),
        approval_token=approval_token,
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=agent), base_url="http://agent")


@pytest.mark.anyio
async def test_approvals_http_endpoint_is_idempotent(mock_app):
    client = _approval_client(mock_app)
    run_resp = await client.post(
        "/v1/agent/runs", json={"task": "Submit a cfd run with 2000000 cells"}
    )
    run_body = run_resp.json()
    assert run_resp.status_code == 200 and run_body["status"] == "awaiting_approval"
    body = {
        "run_id": run_body["record"]["run_id"],
        "tool": run_body["pending_call"]["tool"],
        "arguments": run_body["pending_call"]["arguments"],
        "approved_by": "operator",
    }
    headers = {"authorization": "Bearer op-secret-token"}
    r1 = await client.post("/v1/agent/approvals", json=body, headers=headers)
    r2 = await client.post("/v1/agent/approvals", json=body, headers=headers)
    assert r1.status_code == 200 and r1.json()["status"] == "accepted"
    assert r2.status_code == 200 and r2.json()["status"] == "duplicate"
    assert r1.json()["idempotency_key"] == r2.json()["idempotency_key"]
    await client.aclose()


@pytest.mark.anyio
async def test_approvals_requires_operator_bearer_auth(mock_app):
    client = _approval_client(mock_app)
    body = {
        "run_id": "run-unauth",
        "tool": "submit_simulation_job",
        "arguments": {"case_name": "never-proposed", "solver": "cfd", "mesh_cells": 100},
        "approved_by": "operator",
    }
    no_auth = await client.post("/v1/agent/approvals", json=body)
    bad_auth = await client.post(
        "/v1/agent/approvals", json=body, headers={"authorization": "Bearer wrong-token"}
    )
    assert no_auth.status_code == 401 and no_auth.json()["status"] == "rejected"
    assert bad_auth.status_code == 401 and bad_auth.json()["status"] == "rejected"
    await client.aclose()


@pytest.mark.anyio
async def test_approvals_rejects_blank_approved_by(mock_app):
    client = _approval_client(mock_app)
    body = {
        "run_id": "run-blank",
        "tool": "submit_simulation_job",
        "arguments": {"case_name": "blank-op", "solver": "cfd", "mesh_cells": 100},
        "approved_by": "   ",
    }
    resp = await client.post(
        "/v1/agent/approvals", json=body, headers={"authorization": "Bearer op-secret-token"}
    )
    assert resp.status_code == 422
    await client.aclose()


@pytest.mark.anyio
async def test_approvals_rejects_unproposed_job_and_tampered_args(mock_app):
    client = _approval_client(mock_app)
    headers = {"authorization": "Bearer op-secret-token"}

    # 1. Forged run_id that never proposed any job -> 403
    unproposed = await client.post(
        "/v1/agent/approvals",
        json={
            "run_id": "forged-run-id",
            "tool": "submit_simulation_job",
            "arguments": {"case_name": "never-proposed", "solver": "cfd", "mesh_cells": 100},
            "approved_by": "operator",
        },
        headers=headers,
    )
    assert unproposed.status_code == 403
    assert unproposed.json()["status"] == "rejected"

    # 2. Real pending run_id, but tampered mesh_cells -> 403
    run_body = (
        await client.post("/v1/agent/runs", json={"task": "Submit a cfd run with 2000000 cells"})
    ).json()
    tampered_args = dict(run_body["pending_call"]["arguments"])
    tampered_args["mesh_cells"] = 49_000_000
    tampered = await client.post(
        "/v1/agent/approvals",
        json={
            "run_id": run_body["record"]["run_id"],
            "tool": run_body["pending_call"]["tool"],
            "arguments": tampered_args,
            "approved_by": "operator",
        },
        headers=headers,
    )
    assert tampered.status_code == 403
    assert tampered.json()["status"] == "rejected"
    await client.aclose()


def test_review_ui_and_sources_send_bound_approval():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    js = (root / "src/agent_stack/agent/static/review.js").read_text(encoding="utf-8")
    html = (root / "src/agent_stack/agent/static/index.html").read_text(encoding="utf-8")
    client = (root / "ts-client/src/client.ts").read_text(encoding="utf-8")
    types = (root / "ts-client/src/types.ts").read_text(encoding="utf-8")
    assert "run_id: pendingRunId" in js
    assert "authorization: `Bearer ${approvalToken}`" in js
    assert 'id="approval-token"' in html
    assert "run_id: run.record.run_id" in client
    assert "readonly run_id: string;" in types
