"""Persistent document library with hybrid retrieval and stable passage citations."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from agent_stack.agent.retrieval import HybridRetriever, Passage

from .cases import tool
from .core import MaintenanceStore

SEARCH_TOOL = tool(
    "search_documents",
    "Search maintenance manuals and imported documents. Cite returned passage IDs in square "
    "brackets, for example [DOC-123456789abc-1]. If no evidence is found, say so.",
    {"query": {"type": "string"}},
    ["query"],
)

SEED_DOCUMENTS = [
    (
        "Synthetic cooling manual",
        "Overheating procedure: if a machine temperature exceeds 85 °C, stop the machine and "
        "isolate its power supply. Allow the machine to cool, then inspect the cooling fan and "
        "replace a blocked cooling filter.\n\n"
        "Cooling filter maintenance: inspect cooling filters every 200 operating hours. "
        "Record the replacement date in the maintenance log.",
    ),
    (
        "Synthetic bearing manual",
        "Bearing inspection: vibration or unusual noise can indicate bearing wear. "
        "Stop the machine, isolate power, and check lubrication and bearing play.\n\n"
        "Bearing lubrication: apply the specified lubricant every 500 operating hours. "
        "Do not mix different lubricant types.",
    ),
    (
        "Synthetic sensor manual",
        "Temperature sensor calibration: compare the sensor with a reference thermometer "
        "at two temperatures. Replace the sensor if the difference exceeds 2 °C.\n\n"
        "Missing sensor readings: check the connector and cable before replacing the sensor. "
        "A missing reading must not be interpreted as zero.",
    ),
]

CITATION = re.compile(r"\[(DOC-[^\[\]\s]+)\]")


def split_passages(content: str) -> list[str]:
    passages = []
    for paragraph in re.split(r"\n\s*\n", content.strip()):
        words: list[str] = []
        for word in paragraph.split():
            words.extend(word[i : i + 200] for i in range(0, len(word), 200))
        for start in range(0, len(words), 60):
            passages.append(" ".join(words[start : start + 80]))
            if start + 80 >= len(words):
                break
    return passages


class DocumentLibrary:
    def __init__(self, store: MaintenanceStore):
        self.store = store
        self.db = store.db
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS passages (
                passage_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                text TEXT NOT NULL
            );
            """
        )
        initialized = self.db.execute(
            "SELECT 1 FROM audit WHERE payload LIKE '%documents_initialized%' LIMIT 1"
        ).fetchone()
        if not initialized:
            with self.db:
                for title, content in SEED_DOCUMENTS:
                    self._insert(title, content, "synthetic")
                store._append_audit({"event": "documents_initialized"})

    def _insert(self, title: str, content: str, source: str) -> str:
        digest = hashlib.sha256(
            json.dumps([title, content], ensure_ascii=True).encode()
        ).hexdigest()
        document_id = "DOC-" + digest[:12]
        if self.db.execute(
            "SELECT 1 FROM documents WHERE document_id = ?", (document_id,)
        ).fetchone():
            return document_id
        self.db.execute("INSERT INTO documents VALUES (?, ?, ?)", (document_id, title, source))
        self.db.executemany(
            "INSERT INTO passages VALUES (?, ?, ?)",
            [
                (f"{document_id}-{i}", document_id, text)
                for i, text in enumerate(split_passages(content), 1)
            ],
        )
        return document_id

    def add(self, title: str, content: str) -> str:
        title, content = title.strip(), content.strip()
        if not title or not content:
            raise ValueError("title and content must not be blank")
        if len(title) > 120 or len(content) > 20000:
            raise ValueError("document exceeds the size limit")
        if "\x00" in title or "\x00" in content:
            raise ValueError("document must be plain text")
        try:
            (title + content).encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("document must be valid Unicode text") from None
        digest = hashlib.sha256(
            json.dumps([title, content], ensure_ascii=True).encode()
        ).hexdigest()
        existing = self.db.execute(
            "SELECT document_id FROM documents WHERE document_id = ?",
            ("DOC-" + digest[:12],),
        ).fetchone()
        if existing:
            return str(existing["document_id"])
        count = self.db.execute("SELECT count(*) FROM documents").fetchone()[0]
        if count >= 20:
            raise ValueError("document limit reached (20)")
        with self.db:
            document_id = self._insert(title, content, "imported")
            self.store._append_audit(
                {"event": "document_imported", "document_id": document_id, "title": title}
            )
        return document_id

    def list(self) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.db.execute(
                """
                SELECT d.document_id, d.title, d.source, count(p.passage_id) AS passages
                FROM documents d JOIN passages p ON p.document_id = d.document_id
                GROUP BY d.document_id ORDER BY d.rowid
                """
            )
        ]

    def search(self, query: str) -> dict[str, Any]:
        if not query.strip() or len(query) > 2000:
            return {"ok": False, "error": "invalid_search_query"}
        rows = self.db.execute(
            """
            SELECT p.passage_id, p.document_id, p.text, d.title, d.source
            FROM passages p JOIN documents d ON d.document_id = p.document_id
            ORDER BY p.rowid
            """
        ).fetchall()
        passages = tuple(
            Passage(r["passage_id"], "maintenance", r["title"], r["text"]) for r in rows
        )
        result = HybridRetriever(passages).search(query, top_k=3)
        by_id = {r["passage_id"]: r for r in rows}
        hits = []
        for hit in result["hits"]:
            row = by_id[hit["doc_id"]]
            hits.append(
                {
                    "citation": row["passage_id"],
                    "title": row["title"],
                    "source": row["source"],
                    "text": row["text"],
                }
            )
        return {
            "ok": True,
            "data": {
                "status": "ok" if hits else "insufficient_evidence",
                "passages": hits,
            },
        }
