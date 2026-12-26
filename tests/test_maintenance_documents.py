import json

import httpx
from fastapi.testclient import TestClient

from agent_stack.maintenance.core import MaintenanceStore
from agent_stack.maintenance.documents import DocumentLibrary, split_passages
from agent_stack.maintenance.web import create_app


def headers(client):
    token = client.get("/").text.split('name="session-token" content="')[1].split('"')[0]
    return {"x-session-token": token}


def test_retrieval_import_and_persistence(tmp_path):
    db = str(tmp_path / "maintenance.db")
    document = {
        "title": "Hydraulic pump",
        "content": "Hydraulic pump pressure must remain below 120 bar during normal operation.",
    }
    with TestClient(create_app(db), base_url="http://localhost") as client:
        h = headers(client)
        assert client.post("/api/documents", json=document).status_code == 403
        result = client.post(
            "/api/chat", headers=h, json={"message": "What is the overheating procedure?"}
        ).json()
        assert result["status"] == "completed"
        assert result["sources"][0]["title"] == "Synthetic cooling manual"
        assert result["citation_status"] == "cited"

        first = client.post("/api/documents", headers=h, json=document)
        second = client.post("/api/documents", headers=h, json=document)
        assert first.status_code == 200
        assert first.json() == second.json()
        assert (
            client.post(
                "/api/documents", headers=h, json={"title": "Empty", "content": "   "}
            ).status_code
            == 422
        )
        found = client.post(
            "/api/chat", headers=h, json={"message": "Hydraulic pump pressure"}
        ).json()
        assert found["sources"][0]["title"] == "Hydraulic pump"

        missing = client.post(
            "/api/chat", headers=h, json={"message": "xylophone quantum astrophysics"}
        ).json()
        assert missing["sources"] == []
        assert "do not contain enough information" in missing["answer"]

    with TestClient(create_app(db), base_url="http://localhost") as client:
        state = client.get("/api/state", headers=headers(client)).json()
        assert len(state["documents"]) == 4
        assert state["audit_valid"]


def test_unknown_citation_is_withheld(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic-test-key")
    tools_seen = []

    def upstream(request):
        body = json.loads(request.content)
        tools_seen.extend(t["function"]["name"] for t in body["tools"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Replace everything [DOC-000000000000-1].",
                        }
                    }
                ]
            },
        )

    app = create_app(mistral_model="test-model", upstream_transport=httpx.MockTransport(upstream))
    with TestClient(app, base_url="http://localhost") as client:
        result = client.post(
            "/api/chat", headers=headers(client), json={"message": "Overheating procedure"}
        ).json()
    assert "search_documents" in tools_seen
    assert result["citation_status"] == "unknown_citation"
    assert "Replace everything" not in result["answer"]


def test_document_limits_and_chunking():
    import pytest

    store = MaintenanceStore()
    try:
        library = DocumentLibrary(store)
        for i in range(17):
            library.add(f"Document {i}", f"Unique maintenance content {i}")
        with pytest.raises(ValueError, match="document limit"):
            library.add("Extra", "Extra content")
        chunks = split_passages(" ".join(f"word{i}" for i in range(200)))
        assert len(chunks) > 1
        assert chunks[0].split()[-1] in chunks[1].split()
        assert chunks[-1].endswith("word199")
    finally:
        store.close()
