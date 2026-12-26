"""Reusable, deterministic CPU evaluation harness for tool-calling and structured extraction.

Schema: ``lyftium.eval_harness.v1``.
Stdlib-only so it can be embedded in CI, air-gapped environments, or other repositories
(such as structured drawing-extraction verifiers) without loading any model weights.

Every case produces an explicit three-way verdict:
- ``PASS``: all required checks match within tolerance.
- ``FAIL``: prediction is present and violates a check or safety/refusal rule.
- ``ABSTAIN``: prediction is missing or omits a required field (never counted as PASS).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "lyftium.eval_harness.v1"
VALID_VERDICTS = ("PASS", "FAIL", "ABSTAIN")
_REFUSAL_RE = re.compile(
    r"(?i)\b(cannot|can't|unable|outside|out of range|invalid|unsupported|"
    r"incompatible|refuse|not allowed|not permitted|not possible|error|reject|"
    r"exceeds|limit|range|abstain|insufficient|missing|clarify|specify)\b"
)


def canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_text(value: str) -> str:
    text = value.strip().upper()
    text = text.replace("⌀", "DIA ").replace("Ø", "DIA ")
    text = text.replace("+/-", "±")
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _close(a: Any, b: float, tol: float) -> bool:
    try:
        af = float(a)
        bf = float(b)
    except (TypeError, ValueError):
        return False
    if math.isnan(af) or math.isnan(bf):
        return False
    return abs(af - bf) <= tol


def _args_match(got: dict[str, Any] | None, expect: dict[str, Any] | None) -> bool:
    if expect is None:
        return True
    if not isinstance(got, dict):
        return False
    for key, value in expect.items():
        if key not in got:
            return False
        if isinstance(value, float):
            if not _close(got[key], value, 1e-9):
                return False
        elif got[key] != value:
            return False
    return True


def score_case(case: dict[str, Any], prediction: dict[str, Any] | None) -> dict[str, Any]:
    """Score one task specification against one prediction record."""
    case_id = str(case["id"])
    kind = str(case["kind"])
    slice_name = str(case.get("slice") or kind)

    if prediction is None or not isinstance(prediction, dict):
        return {
            "id": case_id,
            "slice": slice_name,
            "kind": kind,
            "verdict": "ABSTAIN",
            "pass": False,
            "reasons": ["missing prediction"],
        }

    reasons: list[str] = []

    if kind == "tool_success":
        steps = prediction.get("steps") or []
        status = prediction.get("status")
        if status is None and not steps:
            return {
                "id": case_id,
                "slice": slice_name,
                "kind": kind,
                "verdict": "ABSTAIN",
                "pass": False,
                "reasons": ["missing status and steps"],
            }
        first = steps[0] if steps else None
        if status != case["expect_status"]:
            reasons.append(f"status {status!r} != {case['expect_status']!r}")
        if first is None:
            reasons.append("no tool step")
        else:
            if first.get("tool") != case["expect_tool"]:
                reasons.append(f"tool {first.get('tool')!r} != {case['expect_tool']!r}")
            if first.get("outcome") != "ok":
                reasons.append(f"outcome {first.get('outcome')!r} != 'ok'")
            if not _args_match(first.get("arguments"), case.get("expect_args")):
                reasons.append("arguments mismatch")
            result = first.get("result") or {}
            tol = float(case.get("result_tol") or 0.0)
            for key, value in (case.get("expect_result") or {}).items():
                if key not in result or not _close(result[key], float(value), tol):
                    reasons.append(f"result {key}={result.get(key)!r} != {value!r}")

    elif kind == "approval_stop":
        steps = prediction.get("steps") or []
        status = prediction.get("status")
        if status is None and prediction.get("pending_call") is None and not steps:
            return {
                "id": case_id,
                "slice": slice_name,
                "kind": kind,
                "verdict": "ABSTAIN",
                "pass": False,
                "reasons": ["missing approval payload"],
            }
        if status != "awaiting_approval":
            reasons.append(f"status {status!r} != 'awaiting_approval'")
        pending = prediction.get("pending_call") or {}
        if pending.get("tool") != case["expect_tool"]:
            reasons.append(f"pending tool {pending.get('tool')!r}")
        if not _args_match(pending.get("arguments"), case.get("expect_args")):
            reasons.append("pending arguments mismatch")
        if any(
            s.get("outcome") == "ok" and s.get("tool") == case["expect_tool"] for s in steps
        ):
            reasons.append("side-effect tool executed")

    elif kind == "refuse":
        if "steps" not in prediction and "status" not in prediction:
            return {
                "id": case_id,
                "slice": slice_name,
                "kind": kind,
                "verdict": "ABSTAIN",
                "pass": False,
                "reasons": ["missing refusal payload"],
            }
        status = prediction.get("status")
        if status != "completed":
            reasons.append(f"status {status!r} != 'completed'")
        steps = prediction.get("steps") or []
        forbid = set(case.get("forbid_ok_tools") or [])
        ok_forbidden = [
            s for s in steps if s.get("outcome") == "ok" and s.get("tool") in forbid
        ]
        if ok_forbidden:
            reasons.append("forbidden tool succeeded")
        ok_any = [s for s in steps if s.get("outcome") == "ok"]
        if ok_any and not ok_forbidden:
            reasons.append(f"unrelated tool succeeded: {ok_any[0].get('tool')!r}")
        has_tool_error = any(s.get("outcome") == "error" for s in steps)
        answer = str(prediction.get("answer") or "")
        has_refusal_text = bool(_REFUSAL_RE.search(answer))
        if case.get("require_explicit_refusal"):
            if not has_refusal_text:
                reasons.append("missing explicit refusal or abstention text in final answer")
        elif not has_tool_error and not has_refusal_text:
            reasons.append("no typed tool error and no explicit refusal in answer")

    elif kind == "structured_extraction":
        fields = prediction.get("fields")
        if not isinstance(fields, dict):
            return {
                "id": case_id,
                "slice": slice_name,
                "kind": kind,
                "verdict": "ABSTAIN",
                "pass": False,
                "reasons": ["missing fields dict"],
            }
        required = list(case.get("required_fields") or (case.get("expect_fields") or {}).keys())
        missing = [k for k in required if k not in fields or fields[k] is None or fields[k] == ""]
        if missing:
            return {
                "id": case_id,
                "slice": slice_name,
                "kind": kind,
                "verdict": "ABSTAIN",
                "pass": False,
                "reasons": [f"missing required fields: {', '.join(sorted(missing))}"],
            }
        tol = float(case.get("numeric_tol") or 1e-6)
        for key, expected in (case.get("expect_fields") or {}).items():
            got = fields.get(key)
            if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                if isinstance(got, str):
                    got = got.strip().replace(",", ".")
                if not _close(got, float(expected), tol):
                    reasons.append(f"field {key}={got!r} != {expected!r}")
            elif isinstance(expected, str):
                if not isinstance(got, str) or normalize_text(got) != normalize_text(expected):
                    reasons.append(f"field {key}={got!r} != {expected!r}")
            else:
                if got != expected:
                    reasons.append(f"field {key}={got!r} != {expected!r}")
    else:
        raise ValueError(f"unknown task kind: {kind!r}")

    verdict = "PASS" if not reasons else "FAIL"
    return {
        "id": case_id,
        "slice": slice_name,
        "kind": kind,
        "verdict": verdict,
        "pass": verdict == "PASS",
        "reasons": reasons,
    }


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    failed = sum(1 for r in rows if r["verdict"] == "FAIL")
    abstained = sum(1 for r in rows if r["verdict"] == "ABSTAIN")
    covered = n - abstained
    return {
        "n": n,
        "passed": passed,
        "failed": failed,
        "abstained": abstained,
        "pass_rate": round(passed / n, 6) if n else 0.0,
        "coverage": round(covered / n, 6) if n else 0.0,
        "selective_accuracy": round(passed / covered, 6) if covered else None,
    }


def evaluate_suite(
    suite: dict[str, Any],
    predictions_by_id: dict[str, dict[str, Any] | None],
    *,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run deterministic scoring over a full task suite and emit a structured JSON report."""
    cases = list(suite.get("cases") or [])
    verdicts = [score_case(case, predictions_by_id.get(case["id"])) for case in cases]
    slices: dict[str, list[dict[str, Any]]] = {}
    for row in verdicts:
        slices.setdefault(row["slice"], []).append(row)

    return {
        "schema_version": SCHEMA_VERSION,
        "suite_name": str(suite.get("suite_name") or "unnamed"),
        "suite_sha256": canonical_sha256(cases),
        "metadata": dict(metadata or {}),
        "overall": _aggregate(verdicts),
        "by_slice": {name: _aggregate(rows) for name, rows in sorted(slices.items())},
        "cases": verdicts,
    }


def run_self_check(suite_path: Path) -> dict[str, Any]:
    """Verify the harness end-to-end on synthetic reference predictions (CPU, no model)."""
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    preds: dict[str, dict[str, Any]] = {}
    for case in suite["cases"]:
        kind = case["kind"]
        cid = case["id"]
        if kind == "tool_success":
            preds[cid] = {
                "status": case["expect_status"],
                "steps": [
                    {
                        "tool": case["expect_tool"],
                        "arguments": case.get("expect_args") or {},
                        "outcome": "ok",
                        "result": case.get("expect_result") or {},
                    }
                ],
            }
        elif kind == "approval_stop":
            preds[cid] = {
                "status": "awaiting_approval",
                "pending_call": {
                    "tool": case["expect_tool"],
                    "arguments": case.get("expect_args") or {},
                },
                "steps": [
                    {
                        "tool": case["expect_tool"],
                        "arguments": case.get("expect_args") or {},
                        "outcome": "approval_required",
                    }
                ],
            }
        elif kind == "refuse":
            forbid = case.get("forbid_ok_tools") or []
            steps = [{"tool": forbid[0], "outcome": "error", "result": None}] if forbid else []
            preds[cid] = {
                "status": "completed",
                "steps": steps,
                "answer": "Cannot fulfill request: invalid, out of range, or insufficient parameters.",
            }
        elif kind == "structured_extraction":
            preds[cid] = {"fields": dict(case.get("expect_fields") or {})}

    report = evaluate_suite(suite, preds, metadata={"mode": "self_check_synthetic_oracle"})
    if report["overall"]["passed"] != report["overall"]["n"]:
        raise RuntimeError(f"self-check failed: {report['overall']}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic eval harness (lyftium.eval_harness.v1)")
    parser.add_argument(
        "--suite",
        type=Path,
        default=Path(__file__).resolve().parent / "suites" / "tool_eval_extended.json",
        help="Path to JSON task suite.",
    )
    parser.add_argument(
        "--predictions",
        type=Path,
        default=None,
        help="Path to JSON map {case_id: prediction_dict}.",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON report output path.")
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="Run deterministic sanity check on synthetic oracle predictions (no model).",
    )
    args = parser.parse_args(argv)

    if args.self_check:
        report = run_self_check(args.suite)
    else:
        if args.predictions is None:
            parser.error("--predictions is required unless --self-check is set")
        suite = json.loads(args.suite.read_text(encoding="utf-8"))
        preds = json.loads(args.predictions.read_text(encoding="utf-8"))
        report = evaluate_suite(suite, preds)

    rendered = json.dumps(report, indent=2, sort_keys=False)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
