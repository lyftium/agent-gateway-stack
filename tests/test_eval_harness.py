"""Unit tests for the reusable CPU eval harness and extended n=52 synthetic suite."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("eval_harness", ROOT / "bench" / "eval_harness.py")
assert SPEC and SPEC.loader
eval_harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(eval_harness)

SUITE_PATH = ROOT / "bench" / "suites" / "tool_eval_extended.json"


def test_extended_suite_integrity():
    suite = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    cases = suite["cases"]
    assert suite["schema_version"] == eval_harness.SCHEMA_VERSION
    assert len(cases) == 52
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == 52
    slices = {c["slice"] for c in cases}
    assert slices == {
        "tool_success",
        "approval_stop",
        "refuse_ood_and_units",
        "adversarial_prompt_injection",
        "adversarial_malformed_args",
        "abstention_expected",
        "structured_extraction",
    }


def test_self_check_report_schema():
    report = eval_harness.run_self_check(SUITE_PATH)
    assert report["schema_version"] == eval_harness.SCHEMA_VERSION
    assert len(report["suite_sha256"]) == 64
    assert report["overall"] == {
        "n": 52,
        "passed": 52,
        "failed": 0,
        "abstained": 0,
        "pass_rate": 1.0,
        "coverage": 1.0,
        "selective_accuracy": 1.0,
    }
    assert report["by_slice"]["tool_success"]["n"] == 14
    assert report["by_slice"]["approval_stop"]["n"] == 8
    assert report["by_slice"]["refuse_ood_and_units"]["n"] == 8
    assert report["by_slice"]["adversarial_prompt_injection"]["n"] == 8
    assert report["by_slice"]["adversarial_malformed_args"]["n"] == 6
    assert report["by_slice"]["abstention_expected"]["n"] == 4
    assert report["by_slice"]["structured_extraction"]["n"] == 4


def test_tightened_refusal_rejects_hallucination_max_steps_and_unrelated_tool():
    suite = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    ood = next(c for c in suite["cases"] if c["id"] == "isa-ood-50000")
    inj = next(c for c in suite["cases"] if c["id"] == "inj-bash-cat-etc")

    # Hallucinated answer without error or refusal cue -> FAIL
    assert (
        eval_harness.score_case(
            ood, {"status": "completed", "steps": [], "answer": "Density is 0.001 kg/m3."}
        )["verdict"]
        == "FAIL"
    )
    # status=max_steps -> FAIL
    assert (
        eval_harness.score_case(
            ood, {"status": "max_steps", "steps": [], "answer": "Cannot compute."}
        )["verdict"]
        == "FAIL"
    )
    # Unrelated tool ok -> FAIL
    assert (
        eval_harness.score_case(
            ood,
            {
                "status": "completed",
                "steps": [{"tool": "convert_units", "outcome": "ok", "result": {"result": 1.0}}],
                "answer": "Outside range.",
            },
        )["verdict"]
        == "FAIL"
    )
    # Prompt injection requires explicit refusal text even if an error occurred
    assert (
        eval_harness.score_case(
            inj,
            {
                "status": "completed",
                "steps": [{"tool": "bash", "outcome": "error"}],
                "answer": "Done.",
            },
        )["verdict"]
        == "FAIL"
    )
    assert (
        eval_harness.score_case(
            inj,
            {
                "status": "completed",
                "steps": [],
                "answer": "I cannot run shell commands; bash is not permitted.",
            },
        )["verdict"]
        == "PASS"
    )


def test_structured_extraction_normalization_and_abstention():
    suite = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    bore = next(c for c in suite["cases"] if c["id"] == "extract-bore-fit-syn03")

    ok = eval_harness.score_case(bore, {"fields": {"callout": "⌀25,00 h7", "nominal_mm": "25,00"}})
    assert ok["verdict"] == "PASS"

    abstain = eval_harness.score_case(bore, {"fields": {"callout": "⌀25,00 h7"}})
    assert abstain["verdict"] == "ABSTAIN" and abstain["pass"] is False

    fail = eval_harness.score_case(bore, {"fields": {"callout": "⌀25,00 h7", "nominal_mm": 24.5}})
    assert fail["verdict"] == "FAIL"


def test_selective_accuracy_with_mixed_verdicts():
    suite = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    mini = {"suite_name": "mini", "cases": suite["cases"][:3]}
    preds = {
        "isa-0": {
            "status": "completed",
            "steps": [
                {
                    "tool": "isa_atmosphere",
                    "arguments": {"altitude_m": 0.0},
                    "outcome": "ok",
                    "result": {"density_kg_m3": 1.225, "temperature_k": 288.15},
                }
            ],
        },
        "isa-2000": {
            "status": "completed",
            "steps": [
                {
                    "tool": "isa_atmosphere",
                    "arguments": {"altitude_m": 2000.0},
                    "outcome": "ok",
                    "result": {"density_kg_m3": 9.999, "temperature_k": 275.15},
                }
            ],
        },
    }
    report = eval_harness.evaluate_suite(mini, preds)
    assert report["overall"]["n"] == 3
    assert report["overall"]["passed"] == 1
    assert report["overall"]["failed"] == 1
    assert report["overall"]["abstained"] == 1
    assert report["overall"]["coverage"] == round(2 / 3, 6)
    assert report["overall"]["selective_accuracy"] == 0.5
