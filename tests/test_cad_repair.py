import json

import pytest
from fastapi.testclient import TestClient

from agent_stack.cad_repair.core import COMPLIANT, INSUFFICIENT, run_repair, scenarios
from agent_stack.cad_repair.export import build
from agent_stack.maintenance.web import create_app


def headers(client):
    token = client.get("/cad").text.split('name="session-token" content="')[1].split('"')[0]
    return {"x-session-token": token}


@pytest.mark.parametrize("scenario", ["edge", "overlap", "missing"])
def test_repair_requires_designer_approval(scenario):
    model = scenarios()[scenario]["model"]
    with TestClient(create_app(), base_url="http://localhost") as client:
        h = headers(client)
        assert client.post("/api/cad/repair", json={"model": model}).status_code == 403
        response = client.post("/api/cad/repair", headers=h, json={"model": model})
        assert response.status_code == 200
        result = response.json()
        assert result["before"]["status"] != COMPLIANT
        assert result["verification"]["status"] == COMPLIANT
        assert result["can_approve"]
        assert result["trace"][-1]["tool"] == "verify_model"
        url = "/api/cad/proposals/" + result["proposal_id"]
        rejected = client.post(url, headers=h, json={"approve": False}).json()
        assert rejected == {"approved": False, "model": model}
        assert client.post(url, headers=h, json={"approve": True}).status_code == 404

        result = client.post("/api/cad/repair", headers=h, json={"model": model}).json()
        approved = client.post(
            "/api/cad/proposals/" + result["proposal_id"],
            headers=h,
            json={"approve": True},
        ).json()
        assert approved["approved"]
        assert approved["model"] == result["proposed"]


def test_model_claim_does_not_override_verifier():
    def complete(messages, tools):
        return {"choices": [{"message": {"content": "Everything is fixed."}}]}

    result = run_repair(scenarios()["missing"]["model"], complete)
    assert result["verification"]["status"] == INSUFFICIENT
    assert not result["can_approve"]


def test_tool_errors_explain_how_to_recover():
    calls = iter(
        [
            [("set_dimension", {"dimension": "length", "value": 120})],
            [("rotate_plate", {})],
            [("verify_model", {"strict": True})],
            [("set_dimension", {"dimension": "thickness", "value": 8})],
        ]
    )

    def complete(messages, tools):
        batch = next(calls, None)
        if batch is None:
            return {"choices": [{"message": {"content": "Thickness corrected."}}]}
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"c{len(messages)}",
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                            for name, args in batch
                        ],
                    }
                }
            ]
        }

    model = scenarios()["edge"]["model"]
    model["thickness"] = 3.0
    result = run_repair(model, complete)
    errors = [t["result"] for t in result["trace"] if not t["result"]["ok"]]
    assert [e["error"] for e in errors] == [
        "invalid_arguments",
        "unknown_tool",
        "unexpected_arguments",
    ]
    assert "dimension" in errors[0]["detail"] and "length" not in errors[0]["detail"]
    assert "set_hole" in errors[1]["detail"]
    assert result["trace"][0]["model"]["thickness"] == 3.0
    assert result["proposed"]["thickness"] == 8.0
    assert result["outcome"] == "completed"


def test_invalid_model_is_rejected():
    model = scenarios()["edge"]["model"]
    model["width"] = True
    with TestClient(create_app(), base_url="http://localhost") as client:
        response = client.post("/api/cad/repair", headers=headers(client), json={"model": model})
        assert response.status_code == 422


def test_static_export_is_self_contained():
    html = build()
    assert "scripted agent, not an LLM" in html
    assert "__STATIC_DATA__" not in html
    assert "__SCRIPTS__" not in html
    assert 'src="/cad/' not in html
    assert 'href="/cad/' not in html
