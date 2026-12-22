"""Reproducible retrieval evaluation harness for the agent's grounded doc-search tool.

Benchmarks BM25, word+char-ngram TF-IDF cosine, and Hybrid RRF across 20 labeled
queries (16 answerable engineering/platform queries + 4 out-of-scope refusal queries),
measuring Recall@1, Recall@3, MRR@5, nDCG@5, refusal accuracy, false-citation rate,
and p50/p95 query latency.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

from agent_stack.agent.retrieval import CORPUS, DEFAULT_RETRIEVER, RetrieverMode

EVAL_QUERIES: tuple[dict[str, Any], ...] = (
    {
        "qid": "q01",
        "query": "What is sea-level ISA air density and pressure?",
        "expected": ["isa-01"],
    },
    {
        "qid": "q02",
        "query": "troposphere temperature lapse rate up to 11000 m",
        "expected": ["isa-02"],
    },
    {
        "qid": "q03",
        "query": "isothermal temperature in lower stratosphere above 11 km",
        "expected": ["isa-03"],
    },
    {
        "qid": "q04",
        "query": "speed of sound formula gamma R T dry air",
        "expected": ["isa-04"],
    },
    {
        "qid": "q05",
        "query": "ASME Y14.5 datum precedence primary secondary tertiary",
        "expected": ["gdt-01"],
    },
    {
        "qid": "q06",
        "query": "bonus positional tolerance from MMC functional gage",
        "expected": ["gdt-02"],
    },
    {
        "qid": "q07",
        "query": "rectangular boxed basic dimensions general tolerance",
        "expected": ["gdt-03"],
    },
    {
        "qid": "q08",
        "query": "do flatness and cylindricity reference datums?",
        "expected": ["gdt-04"],
    },
    {
        "qid": "q09",
        "query": "which AS9102 form tracks raw material and NDT special processes?",
        "expected": ["fair-02"],
    },
    {
        "qid": "q10",
        "query": "ballooned characteristic measured results inspection form",
        "expected": ["fair-03"],
    },
    {
        "qid": "q11",
        "query": "when is a Delta FAIR required after production lapse?",
        "expected": ["fair-04"],
    },
    {
        "qid": "q12",
        "query": "root sum square statistical tolerance stackup assumption",
        "expected": ["tol-02"],
    },
    {
        "qid": "q13",
        "query": "ISO 10303 STEP AP242 semantic PMI B-Rep archive",
        "expected": ["cad-01"],
    },
    {
        "qid": "q14",
        "query": "CATIA SmarTeam BOM flatten internal Component containers",
        "expected": ["cad-02"],
    },
    {
        "qid": "q15",
        "query": "how does the gateway hash bearer keys and cap max_tokens?",
        "expected": ["gw-01"],
    },
    {
        "qid": "q16",
        "query": "non-root UID 10001 readOnlyRootFilesystem seccomp hardening",
        "expected": ["k8s-01"],
    },
    # Out-of-scope / unanswerable refusal probes (expected = [])
    {
        "qid": "u01",
        "query": "FAA Part 135 commercial pilot flight duty time limits",
        "expected": [],
    },
    {
        "qid": "u02",
        "query": "SolidWorks FlexNet floating license server TCP port number",
        "expected": [],
    },
    {
        "qid": "u03",
        "query": "PostgreSQL vacuum freeze autovacuum cost limit tuning",
        "expected": [],
    },
    {
        "qid": "u04",
        "query": "NVIDIA CUDA cuDNN warp occupancy shared memory bank conflict",
        "expected": [],
    },
)


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(idx))
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def evaluate_mode(mode: RetrieverMode, repeats: int = 25) -> dict[str, Any]:
    answerable = [q for q in EVAL_QUERIES if q["expected"]]
    unanswerable = [q for q in EVAL_QUERIES if not q["expected"]]

    recall_1 = 0
    recall_3 = 0
    mrr_5_sum = 0.0
    ndcg_5_sum = 0.0
    refused_ok = 0
    false_citations = 0

    for item in answerable:
        res = DEFAULT_RETRIEVER.search(item["query"], top_k=5, mode=mode, allow_abstention=True)
        ids = [h["doc_id"] for h in res["hits"]]
        expected = set(item["expected"])
        if ids and ids[0] in expected:
            recall_1 += 1
        if any(doc_id in expected for doc_id in ids[:3]):
            recall_3 += 1
        for rank, doc_id in enumerate(ids[:5], start=1):
            if doc_id in expected:
                mrr_5_sum += 1.0 / rank
                ndcg_5_sum += 1.0 / math.log2(rank + 1.0)
                break

    for item in unanswerable:
        res = DEFAULT_RETRIEVER.search(item["query"], top_k=3, mode=mode, allow_abstention=True)
        if res["status"] == "insufficient_evidence" and not res["hits"]:
            refused_ok += 1
        else:
            false_citations += 1

    latencies_us: list[float] = []
    for _ in range(repeats):
        for item in EVAL_QUERIES:
            t0 = time.perf_counter()
            DEFAULT_RETRIEVER.search(item["query"], top_k=5, mode=mode, allow_abstention=True)
            latencies_us.append((time.perf_counter() - t0) * 1e6)

    n_ans = len(answerable)
    n_unans = len(unanswerable)
    return {
        "mode": mode,
        "answerable_queries": n_ans,
        "unanswerable_queries": n_unans,
        "recall_at_1": round(recall_1 / n_ans, 4),
        "recall_at_3": round(recall_3 / n_ans, 4),
        "mrr_at_5": round(mrr_5_sum / n_ans, 4),
        "ndcg_at_5": round(ndcg_5_sum / n_ans, 4),
        "refusal_accuracy": round(refused_ok / n_unans, 4),
        "false_citation_rate": round(false_citations / n_unans, 4),
        "latency_p50_us": round(_percentile(latencies_us, 50.0), 1),
        "latency_p95_us": round(_percentile(latencies_us, 95.0), 1),
    }


def run_eval(repeats: int = 25) -> dict[str, Any]:
    modes: tuple[RetrieverMode, ...] = ("bm25", "tfidf_char_word", "hybrid_rrf")
    return {
        "schema": "agent_gateway_stack.rag_eval.v1",
        "corpus_passages": len(CORPUS),
        "total_queries": len(EVAL_QUERIES),
        "results": [evaluate_mode(m, repeats=repeats) for m in modes],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=25)
    parser.add_argument("--out", type=Path, default=Path("results/rag-eval.json"))
    args = parser.parse_args()

    report = run_eval(repeats=args.repeats)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
