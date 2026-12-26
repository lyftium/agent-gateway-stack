"""CAD repair routes sharing the maintenance application's model gateway."""

from __future__ import annotations

import copy
import secrets
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, ConfigDict

from .core import TARGET, parse_plate, run_repair, scenarios, verify

STATIC = Path(__file__).parent / "static"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RepairRequest(Strict):
    model: dict[str, Any]


class Decision(Strict):
    approve: bool


def register(
    app: FastAPI, model: Any, browser_key: str, online: bool, store: Any, lock: threading.RLock
) -> None:
    state: dict[str, Any] = {"pending": None}

    @app.get("/cad", response_class=HTMLResponse)
    def page():
        return (
            (STATIC / "index.html")
            .read_text()
            .replace("__MODE__", "mistral" if online else "offline")
            .replace("__SESSION_TOKEN__", browser_key)
            .replace("__STYLES__", '<link rel="stylesheet" href="/cad/style.css">')
            .replace("__SCRIPTS__", '<script src="/cad/app.js" defer></script>')
        )

    @app.get("/cad/style.css")
    def css():
        return FileResponse(STATIC / "style.css", media_type="text/css")

    @app.get("/cad/app.js")
    def js():
        content = (STATIC / "app.js").read_text().replace("__STATIC_DATA__", "null")
        return Response(content, media_type="text/javascript")

    @app.get("/api/cad/scenarios")
    def get_scenarios():
        return {"scenarios": scenarios(), "specification": TARGET}

    @app.post("/api/cad/verify")
    def check(body: RepairRequest):
        try:
            plate = parse_plate(body.model)
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(422, "Invalid plate model") from None
        return verify(plate)

    @app.post("/api/cad/repair")
    def repair(body: RepairRequest):
        try:
            plate = parse_plate(body.model)
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(422, "Invalid plate model") from None
        with lock:
            state["pending"] = None
            result = run_repair(plate, model)
            proposal_id = secrets.token_urlsafe(16)
            state["pending"] = {"id": proposal_id, "result": copy.deepcopy(result)}
            store.audit(
                {
                    "event": "cad_repair_proposed",
                    "proposal_id": proposal_id,
                    "outcome": result["outcome"],
                    "verification": result["verification"]["status"],
                }
            )
            return {**result, "proposal_id": proposal_id}

    @app.post("/api/cad/proposals/{proposal_id}")
    def decide(proposal_id: str, body: Decision):
        with lock:
            pending = state["pending"]
            if pending is None or pending["id"] != proposal_id:
                raise HTTPException(404, "Proposal not found or already resolved")
            result = pending["result"]
            if body.approve:
                verification = verify(result["proposed"])
                if not result["can_approve"] or verification["status"] != "Compliant":
                    raise HTTPException(
                        409, "Only a completed, verified correction can be approved"
                    )
            store.audit(
                {
                    "event": "cad_designer_decision",
                    "proposal_id": proposal_id,
                    "approved": body.approve,
                }
            )
            state["pending"] = None
            return {
                "approved": body.approve,
                "model": result["proposed"] if body.approve else result["original"],
            }
