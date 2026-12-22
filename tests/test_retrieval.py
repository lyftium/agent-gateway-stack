from __future__ import annotations

import json
from pathlib import Path

from agent_stack.agent.retrieval import DEFAULT_RETRIEVER
from agent_stack.agent.tools import TOOLS, SearchDocsArgs, search_engineering_docs


def test_hybrid_retriever_returns_expected_passage_and_abstains_on_oos():
    ok = DEFAULT_RETRIEVER.search("AS9102 Form 2 raw materials and NDT", top_k=3, mode="hybrid_rrf")
    assert ok["status"] == "ok"
    assert ok["hits"][0]["doc_id"] == "fair-02"

    oos = DEFAULT_RETRIEVER.search(
        "PostgreSQL autovacuum freeze cost limit", top_k=3, mode="hybrid_rrf"
    )
    assert oos["status"] == "insufficient_evidence"
    assert oos["hits"] == []


def test_search_engineering_docs_tool_contract():
    assert "search_engineering_docs" in TOOLS
    assert not TOOLS["search_engineering_docs"].requires_approval
    out = search_engineering_docs(SearchDocsArgs(query="CATIA SmarTeam BOM Component", top_k=2))
    assert out["status"] == "ok"
    assert out["hits"][0]["doc_id"] == "cad-02"


def test_committed_rag_eval_receipt_if_present():
    receipt = Path("results/rag-eval.json")
    if not receipt.is_file():
        return
    data = json.loads(receipt.read_text(encoding="utf-8"))
    assert data["schema"] == "agent_gateway_stack.rag_eval.v1"
    by_mode = {row["mode"]: row for row in data["results"]}
    assert by_mode["hybrid_rrf"]["recall_at_3"] >= 0.9
    assert by_mode["hybrid_rrf"]["refusal_accuracy"] == 1.0
