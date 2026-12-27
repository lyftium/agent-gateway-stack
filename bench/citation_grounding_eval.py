"""Deterministic citation-grounding and numeric-consistency evaluation harness.

Evaluates ``verify_answer_grounding`` across 24 hand-constructed cases over the
24-passage ``CORPUS``: 6 grounded answers (including abstention), 6 fabricated
citation IDs, 6 altered/hallucinated numeric literals, and 6 unsupported claims
(off-passage statements or missing citations).

This measures deterministic lexical/numeric checks on a synthetic suite, not
neural NLI accuracy or end-to-end LLM faithfulness.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

from agent_stack.agent.citation_verifier import verify_answer_grounding
from agent_stack.agent.retrieval import CORPUS

_CORPUS_BY_ID = {p.doc_id: p for p in CORPUS}


def _passages(*doc_ids: str) -> list[Any]:
    return [_CORPUS_BY_ID[d] for d in doc_ids]


EVAL_CASES: tuple[dict[str, Any], ...] = (
    # --- 6 grounded cases (including 1 clean abstention) ---
    {
        "cid": "g01",
        "answer": (
            "At sea level, ISA defines temperature 288.15 K and pressure 101325.0 Pa [isa-01]."
        ),
        "retrieved": ["isa-01", "isa-02"],
        "expected": "grounded",
        "expect_abstain": False,
    },
    {
        "cid": "g02",
        "answer": (
            "The lower stratosphere is isothermal at 216.65 K between 11000 m and 20000 m [isa-03]."
        ),
        "retrieved": ["isa-03", "isa-04"],
        "expected": "grounded",
        "expect_abstain": False,
    },
    {
        "cid": "g03",
        "answer": (
            "A feature control frame establishes primary, secondary, and tertiary datum precedence "
            "[gdt-01]. Form controls like flatness never reference datums [gdt-04]."
        ),
        "retrieved": ["gdt-01", "gdt-04"],
        "expected": "grounded",
        "expect_abstain": False,
    },
    {
        "cid": "g04",
        "answer": (
            "AS9102 Rev C Form 2 records raw materials, anodizing, heat treat, NDT, and supplier "
            "certifications [fair-02]."
        ),
        "retrieved": ["fair-01", "fair-02"],
        "expected": "grounded",
        "expect_abstain": False,
    },
    {
        "cid": "g05",
        "answer": (
            "Kubernetes Deployments run non-root UID 10001 with readOnlyRootFilesystem and "
            "RuntimeDefault seccomp [k8s-01]."
        ),
        "retrieved": ["k8s-01", "k8s-02"],
        "expected": "grounded",
        "expect_abstain": False,
    },
    {
        "cid": "g06",
        "answer": (
            "I cannot verify FlexNet license ports because that is not in the provided passages."
        ),
        "retrieved": ["gw-01"],
        "expected": "grounded",
        "expect_abstain": True,
    },
    # --- 6 fabricated citation IDs ---
    {
        "cid": "f01",
        "answer": "Standard sea-level air density is 1.2250 kg/m3 [isa-99].",
        "retrieved": ["isa-01"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    {
        "cid": "f02",
        "answer": "Bonus tolerance applies under MMC modifier [gdt-09].",
        "retrieved": ["gdt-02"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    {
        "cid": "f03",
        "answer": "Form 3 tracks every ballooned drawing characteristic [fair-03].",
        "retrieved": ["fair-01", "fair-02"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    {
        "cid": "f04",
        "answer": "Worst-case stackup sums absolute tolerances [tol-99].",
        "retrieved": ["tol-01"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    {
        "cid": "f05",
        "answer": "Gateway identifies tenants by SHA-256 key hashes [gw-42].",
        "retrieved": ["gw-01"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    {
        "cid": "f06",
        "answer": "Argo CD enables automated prune and selfHeal [k8s-02] [gitops-01].",
        "retrieved": ["k8s-02"],
        "expected": "fabricated_citation",
        "expect_abstain": True,
    },
    # --- 6 altered / hallucinated numeric values ---
    {
        "cid": "n01",
        "answer": (
            "At sea level, ISA defines temperature 295.00 K and pressure 101325.0 Pa [isa-01]."
        ),
        "retrieved": ["isa-01"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    {
        "cid": "n02",
        "answer": "ISA troposphere temperature lapse rate is -0.0095 K/m up to 11000 m [isa-02].",
        "retrieved": ["isa-02"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    {
        "cid": "n03",
        "answer": (
            "The lower stratosphere is isothermal at 240.65 K between 11000 m and 20000 m [isa-03]."
        ),
        "retrieved": ["isa-03"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    {
        "cid": "n04",
        "answer": "Speed of sound in dry air at sea level is 355.10 m/s [isa-04].",
        "retrieved": ["isa-04"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    {
        "cid": "n05",
        "answer": (
            "Kubernetes Deployments run under numeric non-root UID 1000 with RuntimeDefault "
            "seccomp [k8s-01]."
        ),
        "retrieved": ["k8s-01"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    {
        "cid": "n06",
        "answer": (
            "RollingUpdate uses maxUnavailable=2 and maxSurge=4 with PodDisruptionBudget [k8s-02]."
        ),
        "retrieved": ["k8s-02"],
        "expected": "numeric_mismatch",
        "expect_abstain": True,
    },
    # --- 6 unsupported claims / missing citations ---
    {
        "cid": "u01",
        "answer": (
            "Turbine blade film cooling improves thermal margin during takeoff climb [isa-01]."
        ),
        "retrieved": ["isa-01"],
        "expected": "ungrounded_claim",
        "expect_abstain": True,
    },
    {
        "cid": "u02",
        "answer": (
            "Titanium forgings require ultrasonic immersion inspection before heat treatment "
            "[gdt-01]."
        ),
        "retrieved": ["gdt-01"],
        "expected": "ungrounded_claim",
        "expect_abstain": True,
    },
    {
        "cid": "u03",
        "answer": "OAuth refresh tokens rotate automatically inside Redis clusters [gw-01].",
        "retrieved": ["gw-01"],
        "expected": "ungrounded_claim",
        "expect_abstain": True,
    },
    {
        "cid": "u04",
        "answer": (
            "Composite autoclave curing ramps pressure steadily across aerospace wing spars "
            "[tol-02]."
        ),
        "retrieved": ["tol-02"],
        "expected": "ungrounded_claim",
        "expect_abstain": True,
    },
    {
        "cid": "u05",
        "answer": "Standard sea-level air density is 1.2250 kg/m3.",
        "retrieved": ["isa-01"],
        "expected": "missing_citations",
        "expect_abstain": True,
    },
    {
        "cid": "u06",
        "answer": "STEP AP242 archives exact B-Rep solid geometry with semantic PMI annotations.",
        "retrieved": ["cad-01"],
        "expected": "missing_citations",
        "expect_abstain": True,
    },
)


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(idx))
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def run_eval(repeats: int = 25) -> dict[str, Any]:
    exact_matches = 0
    false_accepts = 0
    false_rejects = 0
    n_grounded = 0
    n_bad = 0
    per_case: list[dict[str, Any]] = []

    for case in EVAL_CASES:
        report = verify_answer_grounding(case["answer"], _passages(*case["retrieved"]))
        matched = report.status == case["expected"]
        if matched:
            exact_matches += 1
        if case["expected"] == "grounded":
            n_grounded += 1
            if report.status != "grounded":
                false_rejects += 1
        else:
            n_bad += 1
            if report.status == "grounded":
                false_accepts += 1
        per_case.append(
            {
                "cid": case["cid"],
                "expected": case["expected"],
                "actual": report.status,
                "abstain_recommended": report.abstain_recommended,
                "ok": matched,
            }
        )

    latencies_us: list[float] = []
    for _ in range(max(1, repeats)):
        for case in EVAL_CASES:
            passages = _passages(*case["retrieved"])
            t0 = time.perf_counter()
            verify_answer_grounding(case["answer"], passages)
            latencies_us.append((time.perf_counter() - t0) * 1e6)

    return {
        "schema": "agent_gateway_stack.citation_grounding_eval.v1",
        "synthetic": True,
        "corpus_passages": len(CORPUS),
        "total_cases": len(EVAL_CASES),
        "exact_status_accuracy": round(exact_matches / len(EVAL_CASES), 4),
        "false_accept_rate": round(false_accepts / max(1, n_bad), 4),
        "false_reject_rate": round(false_rejects / max(1, n_grounded), 4),
        "latency_p50_us": round(_percentile(latencies_us, 50.0), 1),
        "latency_p95_us": round(_percentile(latencies_us, 95.0), 1),
        "cases": per_case,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=25)
    parser.add_argument("--out", type=Path, default=Path("results/citation-grounding-eval.json"))
    args = parser.parse_args()

    report = run_eval(repeats=args.repeats)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
