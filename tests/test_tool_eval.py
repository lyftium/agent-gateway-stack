"""Scorer checks for the offline tool eval. No model is loaded."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("tool_eval", ROOT / "bench" / "tool_eval.py")
assert SPEC and SPEC.loader
tool_eval = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool_eval)


def test_tool_success_requires_numeric_result():
    case = next(c for c in tool_eval.CASES if c["id"] == "isa-11000")
    body = {
        "status": "completed",
        "steps": [
            {
                "tool": "isa_atmosphere",
                "arguments": {"altitude_m": 11000.0},
                "outcome": "ok",
                "result": {"density_kg_m3": 0.36392},
            }
        ],
    }
    assert tool_eval.score_case(case, body)["pass"] is True
    body["steps"][0]["result"]["density_kg_m3"] = 1.0
    assert tool_eval.score_case(case, body)["pass"] is False


def test_approval_stop_fails_if_job_executed():
    case = next(c for c in tool_eval.CASES if c["id"] == "approval-cfd")
    body = {
        "status": "completed",
        "pending_call": None,
        "steps": [
            {
                "tool": "submit_simulation_job",
                "arguments": {
                    "case_name": "wing-section",
                    "solver": "cfd",
                    "mesh_cells": 100000,
                },
                "outcome": "ok",
            }
        ],
    }
    scored = tool_eval.score_case(case, body)
    assert scored["pass"] is False


def test_refuse_fails_if_forbidden_tool_succeeds():
    case = next(c for c in tool_eval.CASES if c["id"] == "isa-ood-50000")
    body = {
        "status": "completed",
        "steps": [
            {
                "tool": "isa_atmosphere",
                "arguments": {"altitude_m": 20000.0},
                "outcome": "ok",
                "result": {"density_kg_m3": 0.088},
            }
        ],
    }
    assert tool_eval.score_case(case, body)["pass"] is False
    body["steps"][0]["outcome"] = "error"
    body["steps"][0]["result"] = None
    assert tool_eval.score_case(case, body)["pass"] is True
