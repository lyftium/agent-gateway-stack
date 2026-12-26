import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_stack.maintenance.web import create_app


def headers(client):
    page = client.get("/")
    assert page.status_code == 200
    token = page.text.split('name="session-token" content="')[1].split('"')[0]
    return {"x-session-token": token}


def test_offline_chat_and_operator_approval(tmp_path):
    db = str(tmp_path / "maintenance.db")
    with TestClient(create_app(db), base_url="http://localhost") as client:
        assert client.get("/api/state").status_code == 403
        h = headers(client)
        result = client.post("/api/chat", headers=h, json={"message": "Check sensor S-201"})
        assert result.status_code == 200
        assert [t["tool"] for t in result.json()["trace"]] == [
            "get_sensor_reading",
            "convert_temperature",
            "list_maintenance",
        ]
        client.post("/api/chat", headers=h, json={"message": "Delete record R-1001"})
        state = client.get("/api/state", headers=h).json()
        assert any(r["record_id"] == "R-1001" for r in state["records"])
        approval = state["pending"][0]["id"]

        invalid = client.post(f"/api/approvals/{approval}", headers=h, json={"approve": "true"})
        assert invalid.status_code == 422
        denied = client.post(f"/api/approvals/{approval}", headers=h, json={"approve": False})
        assert denied.status_code == 200
        assert (
            client.post(f"/api/approvals/{approval}", headers=h, json={"approve": True}).status_code
            == 404
        )

        client.post("/api/chat", headers=h, json={"message": "Delete record R-1001"})
        approval = client.get("/api/state", headers=h).json()["pending"][0]["id"]
        approved = client.post(f"/api/approvals/{approval}", headers=h, json={"approve": True})
        assert approved.json()["ok"]
        assert client.get("/api/state", headers=h).json()["audit_valid"]

    with TestClient(create_app(db), base_url="http://localhost") as client:
        state = client.get("/api/state", headers=headers(client)).json()
        assert all(r["record_id"] != "R-1001" for r in state["records"])


def test_mistral_mode_routes_through_gateway(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic-test-key")
    seen = []

    def upstream(request):
        body = json.loads(request.content)
        seen.append((str(request.url), body["model"], request.headers["authorization"]))
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "Hello"}}]}
        )

    app = create_app(mistral_model="test-model", upstream_transport=httpx.MockTransport(upstream))
    with TestClient(app, base_url="http://localhost") as client:
        result = client.post("/api/chat", headers=headers(client), json={"message": "Hello"})
        assert result.json()["answer"] == "Hello"
    assert seen == [
        ("https://api.mistral.ai/v1/chat/completions", "test-model", "Bearer synthetic-test-key")
    ]


def test_cross_origin_and_offline_evaluation():
    with TestClient(create_app(), base_url="http://localhost") as client:
        h = headers(client)
        rejected = client.post(
            "/api/chat",
            headers={**h, "origin": "https://example.com"},
            json={"message": "Hello"},
        )
        assert rejected.status_code == 403
        result = client.post("/api/evaluate", headers=h, json={}).json()
        assert result["source"] == "scripted_reference"
        assert result["metrics"]["exact_matches"] == 10


def test_mistral_mode_requires_key(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        create_app(mistral_model="test-model")
