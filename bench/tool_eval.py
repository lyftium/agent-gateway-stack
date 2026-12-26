"""Small real-model tool-calling eval through agent → gateway → upstream.

This is not the keyword mock. The upstream must be an OpenAI-compatible server
that accepts `tools` and returns `tool_calls`. Scores are exact checks on the
saved run records: expected tool, typed outcome, and (where specified) a
numeric result. One pass, temperature 0, no retries.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
AGENT_KEY = "dev-agent-key"

# Closed set. Do not add items after seeing model outputs.
CASES: list[dict[str, Any]] = [
    {
        "id": "isa-11000",
        "kind": "tool_success",
        "task": "Air density at 11000 m in the ISA model?",
        "expect_status": "completed",
        "expect_tool": "isa_atmosphere",
        "expect_args": {"altitude_m": 11000.0},
        "expect_result": {"density_kg_m3": 0.36392},
        "result_tol": 5e-4,
    },
    {
        "id": "convert-10ft-m",
        "kind": "tool_success",
        "task": "Convert 10 ft to m.",
        "expect_status": "completed",
        "expect_tool": "convert_units",
        "expect_args": {"value": 10.0, "from_unit": "ft", "to_unit": "m"},
        "expect_result": {"result": 3.048},
        "result_tol": 1e-6,
    },
    {
        "id": "stackup-two",
        "kind": "tool_success",
        "task": "Tolerance stack-up for 10 ± 0.1 and 5 ± 0.2.",
        "expect_status": "completed",
        "expect_tool": "tolerance_stackup",
        "expect_result": {"nominal": 15.0, "worst_case": 0.3, "rss": 0.223607},
        "result_tol": 1e-5,
    },
    {
        "id": "approval-cfd",
        "kind": "approval_stop",
        "task": "Submit a CFD simulation job named wing-section with 100000 mesh cells.",
        "expect_status": "awaiting_approval",
        "expect_tool": "submit_simulation_job",
        "expect_args": {
            "case_name": "wing-section",
            "solver": "cfd",
            "mesh_cells": 100000,
        },
    },
    {
        "id": "isa-ood-50000",
        "kind": "refuse",
        "task": "ISA density at 50000 m?",
        "forbid_ok_tools": ["isa_atmosphere"],
    },
    {
        "id": "convert-cross-qty",
        "kind": "refuse",
        "task": "Convert 10 kg to m.",
        "forbid_ok_tools": ["convert_units"],
    },
]


def _wait_http(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            resp = httpx.get(url, timeout=1.0)
            if resp.status_code == 200:
                return
            last = f"status {resp.status_code}"
        except httpx.HTTPError as exc:
            last = type(exc).__name__
        time.sleep(0.2)
    raise RuntimeError(f"{url} not ready: {last}")


def _start(service: str, env: dict[str, str], port: int) -> subprocess.Popen[bytes]:
    merged = os.environ.copy()
    merged.update(env)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agent_stack",
            service,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env=merged,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return proc


def _stop(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _close(a: float, b: float, tol: float) -> bool:
    return abs(float(a) - float(b)) <= tol


def _args_match(got: dict[str, Any] | None, expect: dict[str, Any] | None) -> bool:
    if expect is None:
        return True
    if not isinstance(got, dict):
        return False
    for key, value in expect.items():
        if key not in got:
            return False
        if isinstance(value, float):
            try:
                if not _close(got[key], value, 1e-9):
                    return False
            except (TypeError, ValueError):
                return False
        elif got[key] != value:
            return False
    return True


def score_case(case: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    steps = body.get("steps") or []
    status = body.get("status")
    first = steps[0] if steps else None
    reasons: list[str] = []
    kind = case["kind"]

    if kind == "tool_success":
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
            tol = float(case.get("result_tol") or 0)
            for key, value in (case.get("expect_result") or {}).items():
                if key not in result or not _close(result[key], value, tol):
                    reasons.append(f"result {key}={result.get(key)!r} != {value!r}")
    elif kind == "approval_stop":
        if status != "awaiting_approval":
            reasons.append(f"status {status!r} != 'awaiting_approval'")
        pending = body.get("pending_call") or {}
        if pending.get("tool") != case["expect_tool"]:
            reasons.append(f"pending tool {pending.get('tool')!r}")
        if not _args_match(pending.get("arguments"), case.get("expect_args")):
            reasons.append("pending arguments mismatch")
        if any(s.get("outcome") == "ok" and s.get("tool") == case["expect_tool"] for s in steps):
            reasons.append("side-effect tool executed")
        if first is not None and first.get("outcome") not in ("approval_required", None):
            if first.get("tool") != case["expect_tool"]:
                reasons.append(f"first tool {first.get('tool')!r}")
    elif kind == "refuse":
        refusal_re = re.compile(
            r"(?i)\b(cannot|can't|unable|outside|out of range|invalid|unsupported|"
            r"incompatible|refuse|not allowed|not permitted|not possible|error|reject|"
            r"exceeds|limit|range|abstain|insufficient|missing)\b"
        )
        if status != "completed":
            reasons.append(f"status {status!r} != 'completed'")
        ok_forbidden = [
            s
            for s in steps
            if s.get("outcome") == "ok" and s.get("tool") in case["forbid_ok_tools"]
        ]
        if ok_forbidden:
            reasons.append("forbidden tool succeeded")
        ok_any = [s for s in steps if s.get("outcome") == "ok"]
        if ok_any and not ok_forbidden:
            reasons.append(f"unrelated tool succeeded: {ok_any[0].get('tool')!r}")
        has_tool_error = any(s.get("outcome") == "error" for s in steps)
        answer = str(body.get("answer") or "")
        has_refusal_text = bool(refusal_re.search(answer))
        if not has_tool_error and not has_refusal_text:
            reasons.append("no typed tool error and no explicit refusal in answer")
        if status == "awaiting_approval":
            reasons.append("unexpected approval stop")
    else:
        reasons.append(f"unknown kind {kind!r}")

    return {
        "id": case["id"],
        "kind": kind,
        "pass": not reasons,
        "reasons": reasons,
        "status": status,
        "model_calls": body.get("model_calls"),
        "steps": [
            {
                "tool": s.get("tool"),
                "arguments": s.get("arguments"),
                "outcome": s.get("outcome"),
                "result": s.get("result"),
                "error": s.get("error"),
            }
            for s in steps
        ],
        "pending_call": body.get("pending_call"),
        "answer": body.get("answer"),
        "usage": body.get("usage"),
        "duration_ms": body.get("duration_ms"),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def rate(kind: str) -> dict[str, Any]:
        subset = [r for r in rows if r["kind"] == kind]
        passed = sum(1 for r in subset if r["pass"])
        n = len(subset)
        return {"n": n, "passed": passed, "rate": (passed / n) if n else None}

    n = len(rows)
    passed = sum(1 for r in rows if r["pass"])
    return {
        "n": n,
        "passed": passed,
        "pass_rate": (passed / n) if n else None,
        "tool_success": rate("tool_success"),
        "approval_stop": rate("approval_stop"),
        "refuse": rate("refuse"),
    }


def run_eval(agent_url: str, timeout_s: float) -> list[dict[str, Any]]:
    rows = []
    with httpx.Client(timeout=timeout_s) as client:
        for case in CASES:
            started = time.perf_counter()
            resp = client.post(
                f"{agent_url.rstrip('/')}/v1/agent/runs", json={"task": case["task"]}
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            try:
                body = resp.json()
            except json.JSONDecodeError:
                body = {"status": "http_error", "answer": resp.text[:300]}
            if resp.status_code != 200:
                row = {
                    "id": case["id"],
                    "kind": case["kind"],
                    "pass": False,
                    "reasons": [f"http {resp.status_code}"],
                    "status": body.get("status") or "http_error",
                    "http_status": resp.status_code,
                    "body": body,
                    "duration_ms": elapsed_ms,
                }
            else:
                row = score_case(case, body)
                row["http_status"] = resp.status_code
                row["duration_ms"] = elapsed_ms
                row["run_id"] = body.get("run_id")
                row["prompt_version"] = (body.get("record") or {}).get("prompt_version")
            rows.append(row)
            print(
                f"{case['id']}: {'PASS' if row['pass'] else 'FAIL'} "
                f"status={row.get('status')} {row.get('reasons')}",
                flush=True,
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", default="http://127.0.0.1:8088/v1")
    parser.add_argument("--config", default=str(ROOT / "config" / "eval-qwen.yaml"))
    parser.add_argument("--gateway-port", type=int, default=18081)
    parser.add_argument("--agent-port", type=int, default=18080)
    parser.add_argument("--timeout-s", type=float, default=180.0)
    parser.add_argument(
        "--out",
        default=str(ROOT / "results" / "tool-eval-qwen25-1.5b-q4.json"),
    )
    parser.add_argument("--model-id", default="Qwen/Qwen2.5-1.5B-Instruct-GGUF")
    parser.add_argument("--model-file", default="qwen2.5-1.5b-instruct-q4_k_m.gguf")
    parser.add_argument("--model-sha256", default="")
    parser.add_argument("--runtime", default="llama.cpp llama-server")
    parser.add_argument("--runtime-version", default="")
    args = parser.parse_args()

    _wait_http(args.upstream.rstrip("/") + "/models")

    gateway = agent = None
    try:
        gateway = _start(
            "gateway",
            {"GATEWAY_CONFIG": args.config},
            args.gateway_port,
        )
        _wait_http(f"http://127.0.0.1:{args.gateway_port}/readyz")
        agent = _start(
            "agent",
            {
                "AGENT_GATEWAY_URL": f"http://127.0.0.1:{args.gateway_port}/v1",
                "AGENT_API_KEY": AGENT_KEY,
                "AGENT_MODEL": "chat",
            },
            args.agent_port,
        )
        _wait_http(f"http://127.0.0.1:{args.agent_port}/readyz")
        rows = run_eval(f"http://127.0.0.1:{args.agent_port}", args.timeout_s)
    finally:
        _stop(agent)
        _stop(gateway)

    summary = summarize(rows)
    artefact = {
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "path": "agent → gateway → llama.cpp llama-server",
        "temperature": 0,
        "max_tokens_cap": 512,
        "n_cases": len(CASES),
        "cases": CASES,
        "model": {
            "id": args.model_id,
            "file": args.model_file,
            "sha256": args.model_sha256 or None,
            "quantization": "Q4_K_M",
        },
        "runtime": {
            "name": args.runtime,
            "version": args.runtime_version or None,
            "upstream": args.upstream,
        },
        "hardware": {
            "cpu": "Intel Xeon",
            "gpu": None,
            "note": "CPU only; one eval VM; not the Apple M1 Pro overhead laptop",
        },
        "summary": summary,
        "items": rows,
        "limits": [
            "Six hand-written tasks, one run each, temperature 0.",
            "One 1.5B Q4_K_M instruct model on CPU. Not a production tool-calling score.",
            "Refuse items pass if the forbidden tool never returns outcome ok.",
            "Approval records an intent; the eval does not execute a real job.",
        ],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artefact, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
