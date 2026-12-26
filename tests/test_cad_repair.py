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
