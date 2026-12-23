"""Metric checks for the public SciFact harness. No corpus download."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "public_rag_eval", ROOT / "bench" / "public_rag_eval.py"
)
assert SPEC and SPEC.loader
public_rag_eval = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(public_rag_eval)


def test_frozen_metrics_on_fixture_ranking():
    relevant = {"gold-a", "gold-b"}
    ranked = ["other", "gold-b", "gold-a"]
    scored = public_rag_eval.score_ranking(ranked, relevant, k=10)
    assert scored["recall_at_1"] == 0.0
    assert scored["recall_at_10"] == 1.0
    assert scored["mrr_at_10"] == 0.5
    expected_ndcg = (1.0 / math.log2(3) + 1.0 / math.log2(4)) / (
        1.0 / math.log2(2) + 1.0 / math.log2(3)
    )
    assert abs(scored["ndcg_at_10"] - expected_ndcg) < 1e-12


def test_recall_at_1_requires_first_hit_relevant():
    scored = public_rag_eval.score_ranking(["gold", "other"], {"gold"}, k=10)
    assert scored["recall_at_1"] == 1.0
    assert scored["mrr_at_10"] == 1.0
    assert scored["ndcg_at_10"] == 1.0


def test_qrels_ignore_zero_scores(tmp_path: Path):
    path = tmp_path / "test.tsv"
    path.write_text("query-id\tcorpus-id\tscore\nq1\td1\t1\nq1\td2\t0\n", encoding="utf-8")
    assert public_rag_eval.load_qrels(path) == {"q1": {"d1"}}
