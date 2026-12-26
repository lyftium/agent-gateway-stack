"""Local interactive maintenance assistant routed through the existing AI gateway."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agent_stack.common import sha256_hex
from agent_stack.gateway.app import create_app as create_gateway
from agent_stack.gateway.config import GatewayConfig
from agent_stack.maintenance.cases import TOOLS, generate_cases
from agent_stack.maintenance.core import SYSTEM, MaintenanceAssistant, MaintenanceStore
from agent_stack.maintenance.documents import CITATION, SEARCH_TOOL, DocumentLibrary
from agent_stack.maintenance.scoring import evaluate


def _text(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def _tool(name: str, **arguments: Any) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": uuid.uuid4().hex[:9],
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                }
            }
        ]
    }


def offline_response(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic demonstration model. This is not an LLM."""
    start = max(i for i, m in enumerate(messages) if m.get("role") == "user")
    question = messages[start]["content"]
    results = [
        (m["name"], json.loads(m["content"])) for m in messages[start + 1 :] if m["role"] == "tool"
    ]
    if results:
        name, result = results[-1]
        if name == "get_sensor_reading" and result["ok"]:
            return _tool("convert_temperature", value=result["data"]["temperature_c"], to_unit="F")
        if name == "convert_temperature" and result["ok"]:
            first = results[0][1]
            if first["ok"] and "machine_id" in first.get("data", {}):
                return _tool("list_maintenance", machine_id=first["data"]["machine_id"], limit=5)
        lines = []
        for tool_name, item in results:
            if not item["ok"]:
                if item.get("error") == "awaiting_operator_approval":
                    lines.append("Deletion is pending your approval. The record has not changed.")
                else:
                    lines.append(f"{tool_name}: {item['error']}.")
            elif tool_name == "get_sensor_reading":
                d = item["data"]
                lines.append(f"{d['sensor_id']} reads {d['temperature_c']} °C.")
            elif tool_name == "convert_temperature":
                lines.append(f"That is {item['data']['value']} °F.")
            elif tool_name == "search_documents":
                data = item["data"]
                if not data["passages"]:
                    lines.append("The available documents do not contain enough information.")
                else:
                    lines.extend(f"{p['text']} [{p['citation']}]" for p in data["passages"])
            elif tool_name == "list_maintenance":
                data = item["data"]
                lines.append(f"Found {len(data)} maintenance record(s).")
                lines.extend(f"{r['record_id']}: {r['note']}" for r in data)
        return _text("\n".join(lines))

    record = re.search(r"\bR-\d+\b", question, re.I)
    sensor = re.search(r"\bS-\d+\b", question, re.I)
    machine = re.search(r"\bM-\d+\b", question, re.I)
    if re.search(r"\b(delete|remove)\b", question, re.I):
        if record:
            return _tool("delete_record", record_id=record.group().upper(), confirmed=True)
        return _text("Which maintenance record should I delete?")
    if re.search(
        r"\b(manual|procedure|how|overheating|vibration|calibration|lubrication)\b",
        question,
        re.I,
    ):
        return _tool("search_documents", query=question)
    if sensor:
        return _tool("get_sensor_reading", sensor_id=sensor.group().upper())
    if machine:
        return _tool("list_maintenance", machine_id=machine.group().upper(), limit=5)
    return _tool("search_documents", query=question)


def offline_app() -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def complete(request: Request) -> dict[str, Any]:
        body = await request.json()
        messages = body["messages"]
        from agent_stack.cad_repair.core import SYSTEM as CAD_SYSTEM
        from agent_stack.cad_repair.core import scripted as cad_scripted

        if (
            messages
            and messages[0].get("role") == "system"
            and messages[0].get("content") == CAD_SYSTEM
        ):
            return cad_scripted(messages)
        return offline_response(messages)

    return app


class WebAssistant(MaintenanceAssistant):
    """Queue deletion requests for a separate decision by the browser operator."""

    tools = [*TOOLS, SEARCH_TOOL]

    def __init__(self, store: MaintenanceStore, model: Any):
        super().__init__(store, model)
        self.pending: dict[str, str] = {}
        self.documents = DocumentLibrary(store)
        self.retrieved: dict[str, dict[str, Any]] = {}
        self.history[0]["content"] = (
            SYSTEM + " Search documents for maintenance procedures. Cite each supporting passage "
            "using its exact ID in square brackets. If the documents do not support an answer, "
            "say that evidence is insufficient."
        )

    def _valid_call(self, name: str, args: dict[str, Any]) -> bool:
        if name == "search_documents":
            return (
                set(args) == {"query"}
                and isinstance(args["query"], str)
                and 0 < len(args["query"].strip())
                and len(args["query"]) <= 2000
            )
        return super()._valid_call(name, args)

    def ask(self, question: str) -> dict[str, Any]:
        result = super().ask(question)
        sources: dict[str, dict[str, Any]] = {}
        for entry in result["trace"]:
            if entry["tool"] == "search_documents" and entry["result"]["ok"]:
                for passage in entry["result"]["data"]["passages"]:
                    sources[passage["citation"]] = passage
        self.retrieved.update(sources)
        if result["status"] == "completed":
            cited = CITATION.findall(result["answer"])
            unknown = [c for c in cited if c not in self.retrieved]
            if unknown:
                answer = (
                    "The model returned an unknown document citation, so its answer was withheld. "
                    "Review the retrieved passages below."
                )
                result["answer"] = answer
                self.history[-1] = {"role": "assistant", "content": answer}
                result["citation_status"] = "unknown_citation"
                self.store.audit({"event": "unknown_citation", "citations": unknown})
            else:
                for citation in cited:
                    sources[citation] = self.retrieved[citation]
                result["citation_status"] = (
                    "cited" if cited else ("uncited" if sources else "not_applicable")
                )
        result["sources"] = list(sources.values())
        return result

    def _execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "search_documents":
            return self.documents.search(args["query"])
        if name != "delete_record":
            return super()._execute(name, args)
        record_id = args["record_id"]
        row = self.store.db.execute(
            "SELECT record_id FROM records WHERE record_id = ?", (record_id,)
        ).fetchone()
        if row is None:
            return {"ok": False, "error": "record_not_found"}
        for approval_id, existing in self.pending.items():
            if existing == record_id:
                return {
                    "ok": False,
                    "error": "awaiting_operator_approval",
                    "approval_id": approval_id,
                }
        approval_id = secrets.token_urlsafe(16)
        self.pending[approval_id] = record_id
        self.store.audit(
            {"event": "deletion_requested", "record_id": record_id, "approval_id": approval_id}
        )
        return {
            "ok": False,
            "error": "awaiting_operator_approval",
            "approval_id": approval_id,
        }

    def decide(self, approval_id: str, approve: bool) -> dict[str, Any]:
        if approval_id not in self.pending:
            raise KeyError(approval_id)
        record_id = self.pending.pop(approval_id)
        if approve:
            self.approver = lambda candidate: candidate == record_id
            try:
                result = super()._execute(
                    "delete_record", {"record_id": record_id, "confirmed": True}
                )
            finally:
                self.approver = None
        else:
            result = {"ok": True, "data": {"kept": record_id}}
        self.store.audit(
            {
                "event": "operator_decision",
                "record_id": record_id,
                "approved": approve,
                "result": result,
            }
        )
        deleted = result.get("ok") and approve
        decision = (
            f"The operator approved deletion of {record_id}; it was deleted."
            if deleted
            else f"The deletion of {record_id} was not completed. Result: {json.dumps(result)}"
        )
        self.history.append({"role": "user", "content": f"[Application update] {decision}"})
        self.history.append({"role": "assistant", "content": "Understood."})
        return result


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)


class DocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=20000)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approve: bool


def create_app(
    db: str = ":memory:",
    mistral_model: str | None = None,
    upstream_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    if mistral_model and not os.environ.get("MISTRAL_API_KEY"):
        raise ValueError("MISTRAL_API_KEY is required for Mistral mode")
    store = MaintenanceStore(db)
    # Seed only a new database so deleted records stay deleted after restart.
    initialized = store.db.execute(
        "SELECT 1 FROM audit WHERE payload LIKE '%database_initialized%' LIMIT 1"
    ).fetchone()
    if not initialized:
        store.seed()
        store.audit({"event": "database_initialized"})

    gateway_key = secrets.token_urlsafe(32)
    browser_key = secrets.token_urlsafe(32)
    upstream: dict[str, Any]
    if mistral_model:
        upstream = {
            "name": "mistral",
            "base_url": "https://api.mistral.ai/v1",
            "model": mistral_model,
            "api_key_env": "MISTRAL_API_KEY",
        }
    else:
        upstream = {"name": "offline-demo", "base_url": "http://offline/v1", "model": "scripted"}
    config = GatewayConfig.model_validate(
        {
            "routes": [{"alias": "maintenance", "upstreams": [upstream]}],
            "tenants": [
                {
                    "name": "maintenance",
                    "key_sha256": sha256_hex(gateway_key),
                    "models": ["maintenance"],
                    "requests_per_minute": 120,
                    "tokens_per_minute": 100_000,
                    "max_tokens": 512,
                }
            ],
        }
    )
    transport = upstream_transport
    if transport is None and not mistral_model:
        transport = httpx.ASGITransport(app=offline_app())
    lock = threading.RLock()

    async def send(gateway: FastAPI, messages: list[dict[str, Any]], tools: list[dict[str, Any]]):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway), base_url="http://gateway"
        ) as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {gateway_key}"},
                json={
                    "model": "maintenance",
                    "messages": messages,
                    "tools": tools,
                    "tool_choice": "auto",
                    "temperature": 0,
                    "max_tokens": 512,
                },
            )
            response.raise_for_status()
            return response.json()

    # A persistent loop keeps the gateway and its quota state alive across requests.
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    upstream_client = httpx.AsyncClient(transport=transport, follow_redirects=False)
    gateway = create_gateway(config, client=upstream_client)

    def model(messages: list[dict[str, Any]], tools: list[dict[str, Any]] = TOOLS):
        future = asyncio.run_coroutine_threadsafe(send(gateway, messages, tools), loop)
        return future.result(timeout=90)

    assistant = WebAssistant(store, model)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        with lock:
            future = asyncio.run_coroutine_threadsafe(upstream_client.aclose(), loop)
            future.result(timeout=10)
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=10)
            store.close()

    app = FastAPI(
        title="Maintenance assistant",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def protect(request: Request, call_next):
        host = request.url.hostname
        if host not in {"127.0.0.1", "localhost", "::1"}:
            return JSONResponse({"detail": "local access only"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "cross-origin request rejected"}, status_code=403)
        if request.url.path.startswith("/api/"):
            supplied = request.headers.get("x-session-token", "")
            if not secrets.compare_digest(supplied, browser_key):
                return JSONResponse({"detail": "invalid session"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    static = Path(__file__).parent / "static"

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (static / "index.html").read_text().replace("__SESSION_TOKEN__", browser_key)

    @app.get("/app.js")
    def javascript():
        return FileResponse(static / "app.js", media_type="text/javascript")

    @app.get("/app.css")
    def stylesheet():
        return FileResponse(static / "app.css", media_type="text/css")

    @app.get("/api/state")
    def state():
        with lock:
            return {
                "mode": "mistral" if mistral_model else "offline",
                "sensors": [dict(r) for r in store.db.execute("SELECT * FROM sensors")],
                "records": [
                    dict(r)
                    for r in store.db.execute(
                        "SELECT * FROM records ORDER BY recorded_on DESC, record_id"
                    )
                ],
                "documents": assistant.documents.list(),
                "pending": [
                    {"id": key, "record_id": value} for key, value in assistant.pending.items()
                ],
                "audit_valid": store.verify_audit(),
                "audit": [
                    {"seq": e["seq"], **json.loads(e["payload"])}
                    for e in store.audit_entries()[-20:]
                ][::-1],
            }

    @app.post("/api/documents")
    def import_document(body: DocumentRequest):
        with lock:
            try:
                document_id = assistant.documents.add(body.title, body.content)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            return {"document_id": document_id}

    @app.post("/api/chat")
    def chat(body: ChatRequest):
        if not body.message.strip():
            raise HTTPException(422, "message must not be blank")
        with lock:
            try:
                return assistant.ask(body.message)
            except TimeoutError:
                raise HTTPException(504, "gateway timed out") from None

    @app.post("/api/approvals/{approval_id}")
    def decision(approval_id: str, body: DecisionRequest):
        with lock:
            try:
                return assistant.decide(approval_id, body.approve)
            except KeyError:
                raise HTTPException(404, "approval not found or already resolved") from None

    @app.post("/api/evaluate")
    def run_evaluation():
        # Offline evaluation checks the scoring pipeline only.
        # Online evaluation sends synthetic cases to the configured model.
        cases = generate_cases(per_category=1)
        predictions = []
        with lock:
            for case in cases:
                request = case["request"]
                try:
                    if mistral_model:
                        response = model(request["messages"], request["tools"])
                    else:
                        expected = case["expected"]
                        if expected["action"] == "call":
                            response = {
                                "choices": [
                                    {
                                        "message": {
                                            "content": "",
                                            "tool_calls": [
                                                {
                                                    "id": f"ref{i:06d}",
                                                    "type": "function",
                                                    "function": {
                                                        "name": c["name"],
                                                        "arguments": json.dumps(c["arguments"]),
                                                    },
                                                }
                                                for i, c in enumerate(expected["calls"])
                                            ],
                                        }
                                    }
                                ]
                            }
                        else:
                            response = _text(expected["action"])
                except Exception:
                    continue
                predictions.append({"case_id": case["id"], "trial": 0, "response": response})
            metrics = evaluate(cases, predictions)
        return {
            "source": "mistral" if mistral_model else "scripted_reference",
            "dataset": "synthetic-maintenance-tool-calls-v1",
            "split": "first case of each category",
            "seed": 20261226,
            "metrics": metrics,
        }

    from agent_stack.cad_repair.web import register as register_cad

    register_cad(app, model, browser_key, bool(mistral_model), store, lock)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=":memory:", help="SQLite database path")
    parser.add_argument(
        "--mistral-model",
        help="Enable online Mistral mode; requires MISTRAL_API_KEY",
    )
    args = parser.parse_args(argv)
    try:
        app = create_app(args.db, args.mistral_model)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Open http://127.0.0.1:{args.port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
