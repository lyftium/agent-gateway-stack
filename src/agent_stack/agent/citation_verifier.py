"""Deterministic citation-grounding and numeric-consistency verifier.

Pure-Python (stdlib only) post-generation check that compares an answer's inline
bracket citations (``[doc-id]``) and numeric literals against the retrieved
passages before presenting the answer to a user.

This is a lexical/numeric check, not a neural NLI model or semantic entailment
benchmark.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

GroundingStatus = Literal[
    "grounded",
    "fabricated_citation",
    "numeric_mismatch",
    "ungrounded_claim",
    "missing_citations",
]

_CITATION_RE = re.compile(r"\[([a-zA-Z0-9][a-zA-Z0-9._-]*)\]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[])")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9_])")
_WORD_RE = re.compile(r"[a-z][a-z0-9_-]*")

_ABSTENTION_PHRASES: tuple[str, ...] = (
    "insufficient_evidence",
    "insufficient evidence",
    "cannot verify",
    "not in the provided passages",
    "not supported by the provided passages",
    "do not have enough evidence",
    "no supporting passage",
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "can",
        "will",
        "its",
        "into",
        "over",
        "under",
        "when",
        "where",
        "which",
        "while",
        "about",
        "such",
        "each",
        "only",
        "also",
        "than",
        "then",
        "they",
        "them",
        "their",
        "there",
        "what",
        "who",
        "how",
        "why",
        "all",
        "any",
        "per",
        "via",
        "both",
        "does",
        "did",
        "been",
        "being",
        "should",
        "would",
        "could",
        "may",
        "might",
        "must",
    }
)


@dataclass(frozen=True)
class SentenceCheck:
    sentence: str
    cited_doc_ids: list[str]
    unknown_doc_ids: list[str]
    overlap_ratio: float
    unsupported_numbers: list[str]
    is_abstention: bool
    status: GroundingStatus


@dataclass(frozen=True)
class GroundingReport:
    status: GroundingStatus
    cited_doc_ids: list[str]
    unknown_doc_ids: list[str]
    unsupported_numbers: list[str]
    claim_results: list[SentenceCheck]
    abstain_recommended: bool
    grounded_sentence_ratio: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_doc_map(
    retrieved_passages: Sequence[Mapping[str, Any] | Any],
) -> dict[str, str]:
    doc_map: dict[str, str] = {}
    for item in retrieved_passages:
        if isinstance(item, Mapping):
            doc_id = str(item.get("doc_id", "")).strip()
            section = str(item.get("section", "")).strip()
            text = str(item.get("text") or item.get("snippet") or "").strip()
        else:
            doc_id = str(getattr(item, "doc_id", "")).strip()
            section = str(getattr(item, "section", "")).strip()
            text = str(getattr(item, "text", "") or getattr(item, "snippet", "")).strip()
        if doc_id:
            doc_map[doc_id] = f"{section} {text}".strip()
    return doc_map


def _content_tokens(text: str) -> set[str]:
    stripped = _CITATION_RE.sub(" ", text).lower()
    tokens: set[str] = set()
    for w in _WORD_RE.findall(stripped):
        if len(w) <= 2 or w in _STOPWORDS:
            continue
        # Light normalization for simple plural/verb alignment without external NLP deps
        tokens.add(w)
        if len(w) > 4 and w.endswith("s"):
            tokens.add(w[:-1])
    return tokens


def _extract_numbers(text: str) -> list[str]:
    without_cites = _CITATION_RE.sub(" ", text)
    # Strip trailing unit glue like "11000m" or "m3" by keeping standalone numeric tokens
    cleaned = re.sub(r"\b[a-zA-Z]+\d+\b", " ", without_cites)
    return _NUMBER_RE.findall(cleaned)


def _number_supported(raw_num: str, passage_numbers: list[tuple[str, float]], tol: float) -> bool:
    try:
        val = float(raw_num)
    except ValueError:
        return False
    for p_raw, p_val in passage_numbers:
        if raw_num == p_raw:
            return True
        if math.isclose(val, p_val, abs_tol=tol, rel_tol=0.0):
            return True
    return False


def _is_abstention(text: str) -> bool:
    low = text.lower()
    return any(phrase in low for phrase in _ABSTENTION_PHRASES)


def verify_answer_grounding(
    answer: str,
    retrieved_passages: Sequence[Mapping[str, Any] | Any],
    *,
    min_overlap: float = 0.25,
    numeric_tol: float = 1e-4,
) -> GroundingReport:
    """Verify inline ``[doc-id]`` citations, numbers, and lexical support for ``answer``."""
    text = (answer or "").strip()
    if not text:
        return GroundingReport(
            status="missing_citations",
            cited_doc_ids=[],
            unknown_doc_ids=[],
            unsupported_numbers=[],
            claim_results=[],
            abstain_recommended=True,
            grounded_sentence_ratio=0.0,
        )

    doc_map = _extract_doc_map(retrieved_passages)
    raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    if not raw_sentences:
        raw_sentences = [text]

    all_cited: list[str] = []
    all_unknown: list[str] = []
    all_unsupported_nums: list[str] = []
    claim_results: list[SentenceCheck] = []

    saw_fabricated = False
    saw_numeric_mismatch = False
    saw_ungrounded = False
    saw_missing = False
    saw_abstention = False
    grounded_count = 0

    for sent in raw_sentences:
        cited = list(dict.fromkeys(_CITATION_RE.findall(sent)))
        unknown = [cid for cid in cited if cid not in doc_map]
        known = [cid for cid in cited if cid in doc_map]
        abstaining = _is_abstention(sent)

        for cid in cited:
            if cid not in all_cited:
                all_cited.append(cid)
        for cid in unknown:
            if cid not in all_unknown:
                all_unknown.append(cid)

        if unknown:
            saw_fabricated = True
            claim_results.append(
                SentenceCheck(
                    sentence=sent,
                    cited_doc_ids=cited,
                    unknown_doc_ids=unknown,
                    overlap_ratio=0.0,
                    unsupported_numbers=[],
                    is_abstention=abstaining,
                    status="fabricated_citation",
                )
            )
            continue

        if abstaining and not known:
            saw_abstention = True
            grounded_count += 1
            claim_results.append(
                SentenceCheck(
                    sentence=sent,
                    cited_doc_ids=[],
                    unknown_doc_ids=[],
                    overlap_ratio=1.0,
                    unsupported_numbers=[],
                    is_abstention=True,
                    status="grounded",
                )
            )
            continue

        if not known:
            saw_missing = True
            claim_results.append(
                SentenceCheck(
                    sentence=sent,
                    cited_doc_ids=[],
                    unknown_doc_ids=[],
                    overlap_ratio=0.0,
                    unsupported_numbers=[],
                    is_abstention=False,
                    status="missing_citations",
                )
            )
            continue

        combined_text = " ".join(doc_map[cid] for cid in known)
        passage_tokens = _content_tokens(combined_text)
        sent_tokens = _content_tokens(sent)
        if sent_tokens:
            overlap = len(sent_tokens & passage_tokens) / len(sent_tokens)
        else:
            overlap = 1.0

        passage_nums: list[tuple[str, float]] = []
        for raw_p in _extract_numbers(combined_text):
            try:
                passage_nums.append((raw_p, float(raw_p)))
            except ValueError:
                continue

        sent_nums = _extract_numbers(sent)
        unsupported_nums = [
            rn for rn in sent_nums if not _number_supported(rn, passage_nums, numeric_tol)
        ]
        for rn in unsupported_nums:
            if rn not in all_unsupported_nums:
                all_unsupported_nums.append(rn)

        if unsupported_nums:
            saw_numeric_mismatch = True
            status: GroundingStatus = "numeric_mismatch"
        elif overlap < min_overlap:
            saw_ungrounded = True
            status = "ungrounded_claim"
        else:
            grounded_count += 1
            status = "grounded"

        if abstaining:
            saw_abstention = True

        claim_results.append(
            SentenceCheck(
                sentence=sent,
                cited_doc_ids=cited,
                unknown_doc_ids=[],
                overlap_ratio=round(overlap, 4),
                unsupported_numbers=unsupported_nums,
                is_abstention=abstaining,
                status=status,
            )
        )

    if saw_fabricated:
        overall: GroundingStatus = "fabricated_citation"
        abstain = True
    elif saw_numeric_mismatch:
        overall = "numeric_mismatch"
        abstain = True
    elif saw_ungrounded:
        overall = "ungrounded_claim"
        abstain = True
    elif saw_missing:
        overall = "missing_citations"
        abstain = True
    else:
        overall = "grounded"
        abstain = saw_abstention

    ratio = grounded_count / len(claim_results) if claim_results else 0.0
    return GroundingReport(
        status=overall,
        cited_doc_ids=all_cited,
        unknown_doc_ids=all_unknown,
        unsupported_numbers=all_unsupported_nums,
        claim_results=claim_results,
        abstain_recommended=abstain,
        grounded_sentence_ratio=round(ratio, 4),
    )
