"""Tests for the deterministic citation-grounding and numeric-consistency verifier."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from agent_stack.agent.citation_verifier import verify_answer_grounding
from agent_stack.agent.retrieval import CORPUS

_BY_ID = {p.doc_id: p for p in CORPUS}


def _load_eval_module():
    path = Path(__file__).resolve().parent.parent / "bench" / "citation_grounding_eval.py"
    spec = importlib.util.spec_from_file_location("citation_grounding_eval", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_grounded_multi_citation_answer() -> None:
    answer = (
        "Sea-level ISA temperature is 288.15 K and density is 1.2250 kg/m3 [isa-01]. "
        "At 11000 m, the lower stratosphere is isothermal at 216.65 K [isa-03]."
    )
    report = verify_answer_grounding(answer, [_BY_ID["isa-01"], _BY_ID["isa-03"]])
    assert report.status == "grounded"
    assert report.abstain_recommended is False
    assert report.grounded_sentence_ratio == 1.0
    assert report.unknown_doc_ids == []
    assert report.unsupported_numbers == []


def test_fabricated_citation_rejected() -> None:
    report = verify_answer_grounding(
        "Standard sea-level air density is 1.2250 kg/m3 [isa-99].",
        [_BY_ID["isa-01"]],
    )
    assert report.status == "fabricated_citation"
    assert report.abstain_recommended is True
    assert report.unknown_doc_ids == ["isa-99"]


def test_numeric_hallucination_rejected() -> None:
    report = verify_answer_grounding(
        "The lower stratosphere is isothermal at 240.00 K above 11000 m [isa-03].",
        [_BY_ID["isa-03"]],
    )
    assert report.status == "numeric_mismatch"
    assert report.abstain_recommended is True
    assert "240.00" in report.unsupported_numbers


def test_ungrounded_claim_with_real_doc_rejected() -> None:
    report = verify_answer_grounding(
        "Composite wing spars cure inside autoclaves under vacuum bagging cycles [isa-01].",
        [_BY_ID["isa-01"]],
    )
    assert report.status == "ungrounded_claim"
    assert report.abstain_recommended is True


def test_missing_citation_rejected() -> None:
    report = verify_answer_grounding(
        "Standard sea-level air density is 1.2250 kg/m3.",
        [_BY_ID["isa-01"]],
    )
    assert report.status == "missing_citations"
    assert report.abstain_recommended is True


def test_explicit_abstention_is_grounded_with_abstain_flag() -> None:
    report = verify_answer_grounding(
        "Cannot verify that value because it is not in the provided passages.",
        [_BY_ID["isa-01"]],
    )
    assert report.status == "grounded"
    assert report.abstain_recommended is True


def test_eval_suite_zero_false_accept_and_reject() -> None:
    mod = _load_eval_module()
    summary = mod.run_eval(repeats=2)
    assert summary["total_cases"] == 24
    assert summary["false_accept_rate"] == 0.0
    assert summary["false_reject_rate"] == 0.0
    assert summary["exact_status_accuracy"] == 1.0
