"""Public SciFact retrieval evaluation for the in-process lexical retriever.

Scores BEIR SciFact test queries against the full 5,183-document corpus using
the same HybridRetriever modes as `search_engineering_docs`. Optional local
dense ranking runs only when a sentence encoder can be imported. The pass rule
is frozen in docs/rag-eval.md and is not a numeric quality gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
import urllib.request
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agent_stack.agent.retrieval import HybridRetriever, Passage, RetrieverMode

SCIFACT_URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip"
SCIFACT_SHA256 = "536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165"
DEFAULT_CACHE = Path(".cache/scifact")
DEFAULT_DENSE_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
TOP_K = 10
LEXICAL_MODES: tuple[RetrieverMode, ...] = ("bm25", "tfidf_char_word", "hybrid_rrf")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_scifact(cache_dir: Path, url: str = SCIFACT_URL) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_path = cache_dir / "scifact.zip"
    if not zip_path.is_file():
        urllib.request.urlretrieve(url, zip_path)
    actual = sha256_file(zip_path)
    if actual != SCIFACT_SHA256:
        raise RuntimeError(f"SciFact zip SHA-256 mismatch: {actual} != {SCIFACT_SHA256}")
    corpus_dir = cache_dir / "scifact"
    if not (corpus_dir / "corpus.jsonl").is_file():
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(cache_dir)
    return corpus_dir


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_qrels(path: Path) -> dict[str, set[str]]:
    qrels: dict[str, set[str]] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:
        if not line.strip():
            continue
        qid, doc_id, score = line.split("\t")
        if int(score) > 0:
            qrels.setdefault(qid, set()).add(doc_id)
    return qrels


def load_scifact(
    corpus_dir: Path,
) -> tuple[tuple[Passage, ...], dict[str, str], dict[str, set[str]]]:
    passages = tuple(
        Passage(
            doc_id=str(row["_id"]),
            domain="scifact",
            section=str(row.get("title") or ""),
            text=str(row.get("text") or ""),
        )
        for row in load_jsonl(corpus_dir / "corpus.jsonl")
    )
    query_rows = load_jsonl(corpus_dir / "queries.jsonl")
    queries = {str(row["_id"]): str(row["text"]) for row in query_rows}
    qrels = load_qrels(corpus_dir / "qrels" / "test.tsv")
    missing = [qid for qid in qrels if qid not in queries]
    if missing:
        raise RuntimeError(f"test qrels missing query text: {missing[:5]}")
    return passages, queries, qrels


def recall_at_1(ranked_ids: Sequence[str], relevant: set[str]) -> float:
    return 1.0 if ranked_ids and ranked_ids[0] in relevant else 0.0


def recall_at_k(ranked_ids: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    hits = sum(1 for doc_id in ranked_ids[:k] if doc_id in relevant)
    return hits / len(relevant)


def reciprocal_rank_at_k(ranked_ids: Sequence[str], relevant: set[str], k: int) -> float:
    for rank, doc_id in enumerate(ranked_ids[:k], start=1):
        if doc_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked_ids: Sequence[str], relevant: set[str], k: int) -> float:
    dcg = 0.0
    for rank, doc_id in enumerate(ranked_ids[:k], start=1):
        if doc_id in relevant:
            dcg += 1.0 / math.log2(rank + 1.0)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1.0) for rank in range(1, ideal_hits + 1))
    if idcg <= 0.0:
        return 0.0
    return dcg / idcg


def score_ranking(
    ranked_ids: Sequence[str], relevant: set[str], k: int = TOP_K
) -> dict[str, float]:
    return {
        "recall_at_1": recall_at_1(ranked_ids, relevant),
        "recall_at_10": recall_at_k(ranked_ids, relevant, k),
        "mrr_at_10": reciprocal_rank_at_k(ranked_ids, relevant, k),
        "ndcg_at_10": ndcg_at_k(ranked_ids, relevant, k),
    }


def mean_metrics(rows: Iterable[Mapping[str, float]]) -> dict[str, float]:
    items = list(rows)
    n = len(items)
    if n == 0:
        raise RuntimeError("no scored queries")
    keys = ("recall_at_1", "recall_at_10", "mrr_at_10", "ndcg_at_10")
    return {key: round(sum(row[key] for row in items) / n, 4) for key in keys}


def rank_lexical(
    retriever: HybridRetriever, query: str, mode: RetrieverMode, top_k: int = TOP_K
) -> list[str]:
    result = retriever.search(query, top_k=top_k, mode=mode, allow_abstention=False)
    return [str(hit["doc_id"]) for hit in result["hits"]]


def evaluate_ranker(
    name: str,
    rank_fn: Any,
    queries: Mapping[str, str],
    qrels: Mapping[str, set[str]],
) -> dict[str, Any]:
    per_query: list[dict[str, float]] = []
    latencies_ms: list[float] = []
    for qid in sorted(qrels, key=lambda value: int(value) if value.isdigit() else value):
        t0 = time.perf_counter()
        ranked = rank_fn(queries[qid])
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        per_query.append(score_ranking(ranked, set(qrels[qid])))
    metrics = mean_metrics(per_query)
    ordered = sorted(latencies_ms)
    mid = ordered[len(ordered) // 2]
    return {
        "retriever": name,
        "n_queries": len(per_query),
        **metrics,
        "latency_p50_ms": round(mid, 2),
    }


def try_dense_ranker(
    passages: Sequence[Passage], model_name: str
) -> tuple[Any | None, dict[str, Any]]:
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:  # noqa: BLE001 — optional dense path; report the import failure
        return None, {
            "ran": False,
            "model": model_name,
            "reason": f"sentence_transformers import failed: {type(exc).__name__}: {exc}",
        }

    try:
        model = SentenceTransformer(model_name)
        doc_texts = [f"{passage.section} {passage.text}".strip() for passage in passages]
        doc_ids = [passage.doc_id for passage in passages]
        doc_emb = model.encode(
            doc_texts,
            batch_size=32,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
    except Exception as exc:  # noqa: BLE001 — optional dense path; report the runtime failure
        return None, {
            "ran": False,
            "model": model_name,
            "reason": f"dense encoder failed: {type(exc).__name__}: {exc}",
        }

    def rank(query: str) -> list[str]:
        query_emb = model.encode(
            [query],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]
        scores = doc_emb @ query_emb
        order = sorted(range(len(doc_ids)), key=lambda i: (-float(scores[i]), i))
        return [doc_ids[i] for i in order[:TOP_K]]

    return rank, {"ran": True, "model": model_name, "reason": None}


def run_eval(
    corpus_dir: Path,
    *,
    zip_sha256: str | None,
    dense_model: str,
    skip_dense: bool,
) -> dict[str, Any]:
    passages, queries, qrels = load_scifact(corpus_dir)
    retriever = HybridRetriever(passages)
    lexical_results = [
        evaluate_ranker(
            mode,
            lambda query, mode=mode: rank_lexical(retriever, query, mode),
            queries,
            qrels,
        )
        for mode in LEXICAL_MODES
    ]

    dense_info: dict[str, Any]
    dense_result: dict[str, Any] | None = None
    if skip_dense:
        dense_info = {
            "ran": False,
            "model": dense_model,
            "reason": "skipped by --skip-dense",
        }
    else:
        rank_fn, dense_info = try_dense_ranker(passages, dense_model)
        if rank_fn is not None:
            dense_result = evaluate_ranker("dense_minilm", rank_fn, queries, qrels)

    report: dict[str, Any] = {
        "schema": "agent_gateway_stack.scifact_rag_eval.v1",
        "dataset": "BEIR SciFact",
        "split": "test",
        "corpus_passages": len(passages),
        "n_queries": len(qrels),
        "qrel_pairs": sum(len(docs) for docs in qrels.values()),
        "top_k": TOP_K,
        "allow_abstention": False,
        "zip_sha256": zip_sha256,
        "pass_rule": "docs/rag-eval.md",
        "lexical": lexical_results,
        "dense": dense_info if dense_result is None else {**dense_info, **dense_result},
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--corpus-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=Path("results/scifact-rag-eval.json"))
    parser.add_argument("--dense-model", default=DEFAULT_DENSE_MODEL)
    parser.add_argument("--skip-dense", action="store_true")
    args = parser.parse_args()

    zip_sha256 = None
    if args.corpus_dir is not None:
        corpus_dir = args.corpus_dir
    else:
        if args.download:
            corpus_dir = download_scifact(args.cache_dir)
        else:
            corpus_dir = args.cache_dir / "scifact"
            if not (corpus_dir / "corpus.jsonl").is_file():
                raise SystemExit(
                    f"SciFact corpus not found at {corpus_dir}. Re-run with --download."
                )
        zip_path = args.cache_dir / "scifact.zip"
        if zip_path.is_file():
            zip_sha256 = sha256_file(zip_path)

    report = run_eval(
        corpus_dir,
        zip_sha256=zip_sha256,
        dense_model=args.dense_model,
        skip_dense=args.skip_dense,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
