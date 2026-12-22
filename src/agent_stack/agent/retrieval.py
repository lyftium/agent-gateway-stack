"""Hybrid BM25 + word/char-ngram TF-IDF retriever with RRF fusion and abstention gate.

Pure-Python read-only retrieval over a bounded 24-passage public aerospace and
gateway reference corpus. Exposes deterministic cited passages and refuses
out-of-scope queries (`status="insufficient_evidence"`) below calibrated lexical
and vector floors rather than forcing low-confidence matches.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

RetrieverMode = Literal["bm25", "tfidf_char_word", "hybrid_rrf"]

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")


@dataclass(frozen=True)
class Passage:
    doc_id: str
    domain: str
    section: str
    text: str


CORPUS: tuple[Passage, ...] = (
    Passage(
        "isa-01",
        "aerospace_physics",
        "ICAO Doc 7488 Sea-Level Reference",
        "Standard sea-level atmosphere (0 m geopotential altitude) defines temperature 288.15 K, "
        "pressure 101325.0 Pa, air density 1.2250 kg/m3, and specific gas constant "
        "R = 287.05287 J/(kg*K).",
    ),
    Passage(
        "isa-02",
        "aerospace_physics",
        "Troposphere Temperature Lapse Rate",
        "From 0 m up to the tropopause at 11000 m, ISA temperature decreases linearly at a lapse "
        "rate of -0.0065 K/m with gravitational acceleration g0 = 9.80665 m/s2.",
    ),
    Passage(
        "isa-03",
        "aerospace_physics",
        "Tropopause and Lower Stratosphere",
        "Between 11000 m and 20000 m geopotential altitude, the ISA lower stratosphere is "
        "isothermal at 216.65 K (22632.0 Pa and density 0.36392 kg/m3 at 11000 m) with "
        "exponential pressure decay.",
    ),
    Passage(
        "isa-04",
        "aerospace_physics",
        "Acoustic Speed of Sound",
        "Speed of sound in dry air follows a = sqrt(gamma * R * T) with heat-capacity ratio "
        "gamma = 1.4, yielding 340.29 m/s at sea level and 295.07 m/s at 11000 m.",
    ),
    Passage(
        "gdt-01",
        "drafting_gdt",
        "ASME Y14.5 Datum Reference Frame",
        "A feature control frame establishes primary, secondary, and tertiary datum precedence "
        "(A|B|C) constraining six degrees of freedom (3 translations, 3 rotations) during "
        "inspection setup.",
    ),
    Passage(
        "gdt-02",
        "drafting_gdt",
        "Maximum Material Condition Bonus Tolerance",
        "Applying the MMC modifier (M) to a feature of size allows bonus positional tolerance "
        "equal to the departure of actual produced size from Maximum Material Condition, checked "
        "via functional gage.",
    ),
    Passage(
        "gdt-03",
        "drafting_gdt",
        "True Position and Basic Dimensions",
        "Position tolerance controls axis or centerplane location relative to theoretically exact "
        "basic dimensions enclosed in rectangular boxes; general title-block tolerances do not "
        "apply to basic dimensions.",
    ),
    Passage(
        "gdt-04",
        "drafting_gdt",
        "Form vs Orientation Controls",
        "Form controls such as flatness, straightness, circularity, and cylindricity never "
        "reference datums, whereas orientation controls (perpendicularity, parallelism, "
        "angularity) require at least one datum.",
    ),
    Passage(
        "fair-01",
        "quality_as9102",
        "AS9102 Rev C Form 1 Accountability",
        "AS9102 Rev C Form 1 (Part Number Accountability) identifies the assembly or detail part "
        "number, drawing revision level, organization, and index of sub-tier assemblies and "
        "detail parts.",
    ),
    Passage(
        "fair-02",
        "quality_as9102",
        "AS9102 Rev C Form 2 Materials and Processes",
        "AS9102 Rev C Form 2 (Product Accountability) records raw materials, special processes "
        "(anodizing, heat treat, NDT), functional tests, and supplier certifications referenced "
        "on the drawing.",
    ),
    Passage(
        "fair-03",
        "quality_as9102",
        "AS9102 Rev C Form 3 Characteristic Accountability",
        "AS9102 Rev C Form 3 lists every ballooned drawing characteristic, nominal requirement, "
        "tolerance, actual measured result, inspection gage, and nonconformance reference.",
    ),
    Passage(
        "fair-04",
        "quality_as9102",
        "Delta First Article Inspection Triggers",
        "A partial or Delta FAIR is required after drawing revision changes affecting fit, form, "
        "or function, manufacturing process or location changes, CNC program updates, or "
        "production lapses exceeding two years.",
    ),
    Passage(
        "tol-01",
        "mechanical_design",
        "Worst-Case 1D Tolerance Stackup",
        "Worst-case 1D stack-up sums the absolute tolerances of all contributing features along "
        "the loop (sum of |t_i|), guaranteeing 100% assembly interchangeability at the cost of "
        "tighter individual tolerances.",
    ),
    Passage(
        "tol-02",
        "mechanical_design",
        "Root-Sum-Square Statistical Stackup",
        "RSS statistical stack-up computes sqrt(sum(t_i^2)) assuming independent centered normal "
        "distributions with equal capability (Cp), allowing wider component tolerances than "
        "worst-case bounds.",
    ),
    Passage(
        "cad-01",
        "cad_exchange",
        "STEP AP242 Model-Based Definition",
        "ISO 10303 STEP AP242 combines exact B-Rep solid geometry with semantic Product and "
        "Manufacturing Information (PMI), GD&T annotations, and assembly structure for long-term "
        "aerospace archiving.",
    ),
    Passage(
        "cad-02",
        "cad_exchange",
        "PLM BOM Part-Number Reconciliation",
        "When reconciling CATIA V5 assemblies against ENOVIA SmarTeam BOMs, internal "
        "organizational Component containers without part files should be flattened so only real "
        "Part Numbers are flagged for mismatch.",
    ),
    Passage(
        "gw-01",
        "gateway_security",
        "Tenant Key Hashing and Model Allowlist",
        "The AI gateway identifies tenants exclusively by SHA-256 hashes of Bearer API keys and "
        "enforces per-tenant model allowlists and max_tokens caps before forwarding upstream.",
    ),
    Passage(
        "gw-02",
        "gateway_security",
        "Upstream Failover and SSE Byte Relay",
        "Connection errors and upstream HTTP 5xx trigger ordered failover across route upstreams "
        "while 4xx errors pass through unchanged; streaming forwards raw SSE bytes without "
        "re-serializing every chunk.",
    ),
    Passage(
        "gw-03",
        "gateway_security",
        "Per-Replica Quotas and Token Charging",
        "Request rate (RPM) and token rate (TPM) quotas are enforced in memory per gateway "
        "replica, and token usage is charged after the upstream response completes, so concurrent "
        "calls can briefly overdraw.",
    ),
    Passage(
        "ag-01",
        "agent_safety",
        "Closed Tool Registry and Schema Validation",
        "The bounded tool-calling loop only invokes tools present in ALLOWED_TOOL_NAMES, "
        "validates JSON arguments against Pydantic schemas before execution, and enforces "
        "per-call timeouts and max_steps.",
    ),
    Passage(
        "ag-02",
        "agent_safety",
        "Human Approval Boundary and Idempotency",
        "Side-effecting tools marked requires_approval=True halt the loop with status "
        "awaiting_approval; POST /v1/agent/approvals computes a canonical-JSON SHA-256 "
        "fingerprint and accepts each intent once.",
    ),
    Passage(
        "ag-03",
        "agent_safety",
        "Privacy-Preserving Structured Logging",
        "Gateway and agent structured JSON logs emit tenant, model, request_id, tool outcomes, "
        "latency, and token counts while omitting prompt text, task text, and model completion "
        "payloads.",
    ),
    Passage(
        "k8s-01",
        "platform_k8s",
        "Container Security Hardening",
        "Kubernetes Deployments and the Helm chart run under numeric non-root UID 10001 with "
        "readOnlyRootFilesystem=true, allowPrivilegeEscalation=false, dropped ALL capabilities, "
        "and RuntimeDefault seccomp.",
    ),
    Passage(
        "k8s-02",
        "platform_k8s",
        "Zero-Downtime Rollout and GitOps Sync",
        "The Helm chart configures RollingUpdate with maxUnavailable=0 and maxSurge=1, "
        "PodDisruptionBudget minAvailable=1, default-deny NetworkPolicy, and an Argo CD "
        "Application with automated prune and selfHeal.",
    ),
)


def _tokenize_words(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _char_ngrams(text: str, n_min: int = 3, n_max: int = 5) -> list[str]:
    compact = re.sub(r"\s+", " ", text.lower()).strip()
    grams: list[str] = []
    for n in range(n_min, n_max + 1):
        if len(compact) < n:
            continue
        for i in range(len(compact) - n + 1):
            g = compact[i : i + n]
            if " " not in g:
                grams.append(f"c{n}:{g}")
    return grams


class HybridRetriever:
    """In-memory Okapi BM25 + word/char-ngram TF-IDF cosine + RRF hybrid retriever."""

    def __init__(
        self,
        passages: tuple[Passage, ...] = CORPUS,
        *,
        k1: float = 1.5,
        b: float = 0.75,
        rrf_k: int = 60,
        min_bm25_score: float = 5.5,
        min_tfidf_cosine: float = 0.25,
    ) -> None:
        self.passages = passages
        self.k1 = k1
        self.b = b
        self.rrf_k = rrf_k
        self.min_bm25_score = min_bm25_score
        self.min_tfidf_cosine = min_tfidf_cosine

        self._n = len(passages)
        self._doc_tokens: list[list[str]] = []
        self._doc_tf: list[Counter[str]] = []
        self._df: Counter[str] = Counter()

        self._vec_df: Counter[str] = Counter()
        self._raw_vec_tf: list[Counter[str]] = []

        for p in passages:
            full = f"{p.section} {p.text}"
            toks = _tokenize_words(full)
            self._doc_tokens.append(toks)
            tf = Counter(toks)
            self._doc_tf.append(tf)
            for term in tf:
                self._df[term] += 1

            v_terms = Counter([f"w:{t}" for t in toks] + _char_ngrams(full))
            self._raw_vec_tf.append(v_terms)
            for term in v_terms:
                self._vec_df[term] += 1

        self._avgdl = sum(len(t) for t in self._doc_tokens) / max(1, self._n)
        self._bm25_idf: dict[str, float] = {
            t: math.log(1.0 + (self._n - df + 0.5) / (df + 0.5)) for t, df in self._df.items()
        }
        self._vec_idf: dict[str, float] = {
            t: math.log((self._n + 1.0) / (df + 1.0)) + 1.0 for t, df in self._vec_df.items()
        }
        self._doc_vecs: list[dict[str, float]] = [
            self._build_norm_vec(tf) for tf in self._raw_vec_tf
        ]

    def _build_norm_vec(self, tf: Counter[str]) -> dict[str, float]:
        weights: dict[str, float] = {}
        norm_sq = 0.0
        for term, cnt in tf.items():
            idf = self._vec_idf.get(term)
            if idf is None:
                continue
            w = (1.0 + math.log(cnt)) * idf
            weights[term] = w
            norm_sq += w * w
        if norm_sq <= 0.0:
            return {}
        inv_norm = 1.0 / math.sqrt(norm_sq)
        return {t: w * inv_norm for t, w in weights.items()}

    def _score_bm25(self, query: str) -> list[float]:
        q_tokens = _tokenize_words(query)
        scores = [0.0] * self._n
        for idx in range(self._n):
            dl = len(self._doc_tokens[idx])
            tf_map = self._doc_tf[idx]
            acc = 0.0
            for qt in q_tokens:
                freq = tf_map.get(qt, 0)
                if freq <= 0:
                    continue
                idf = self._bm25_idf.get(qt, 0.0)
                denom = freq + self.k1 * (1.0 - self.b + self.b * dl / max(1e-6, self._avgdl))
                acc += idf * (freq * (self.k1 + 1.0)) / denom
            scores[idx] = acc
        return scores

    def _score_tfidf(self, query: str) -> list[float]:
        q_terms = Counter([f"w:{t}" for t in _tokenize_words(query)] + _char_ngrams(query))
        q_vec = self._build_norm_vec(q_terms)
        if not q_vec:
            return [0.0] * self._n
        scores = [0.0] * self._n
        for idx, d_vec in enumerate(self._doc_vecs):
            acc = 0.0
            for term, qw in q_vec.items():
                dw = d_vec.get(term)
                if dw is not None:
                    acc += qw * dw
            scores[idx] = acc
        return scores

    def search(
        self,
        query: str,
        *,
        top_k: int = 3,
        mode: RetrieverMode = "hybrid_rrf",
        allow_abstention: bool = True,
    ) -> dict[str, Any]:
        """Rank passages for `query`, abstaining when top evidence falls below floor."""
        bm25 = self._score_bm25(query)
        tfidf = self._score_tfidf(query)

        bm25_order = sorted(range(self._n), key=lambda i: (-bm25[i], i))
        tfidf_order = sorted(range(self._n), key=lambda i: (-tfidf[i], i))

        if mode == "bm25":
            final_scores = bm25
            order = bm25_order
            top_confident = bm25[order[0]] >= self.min_bm25_score
        elif mode == "tfidf_char_word":
            final_scores = tfidf
            order = tfidf_order
            top_confident = tfidf[order[0]] >= self.min_tfidf_cosine
        else:
            bm25_rank = {doc_i: rank + 1 for rank, doc_i in enumerate(bm25_order)}
            tfidf_rank = {doc_i: rank + 1 for rank, doc_i in enumerate(tfidf_order)}
            final_scores = [
                (1.0 / (self.rrf_k + bm25_rank[i])) + (1.0 / (self.rrf_k + tfidf_rank[i]))
                if (bm25[i] > 0.0 or tfidf[i] > 0.0)
                else 0.0
                for i in range(self._n)
            ]
            order = sorted(range(self._n), key=lambda i: (-final_scores[i], -bm25[i], i))
            top_idx = order[0]
            top_confident = (
                bm25[top_idx] >= self.min_bm25_score or tfidf[top_idx] >= self.min_tfidf_cosine
            )

        if allow_abstention and not top_confident:
            return {
                "status": "insufficient_evidence",
                "mode": mode,
                "query": query,
                "hits": [],
                "max_bm25": round(max(bm25, default=0.0), 4),
                "max_tfidf": round(max(tfidf, default=0.0), 4),
            }

        hits: list[dict[str, Any]] = []
        for idx in order[: max(1, top_k)]:
            if final_scores[idx] <= 0.0:
                continue
            p = self.passages[idx]
            hits.append(
                {
                    "doc_id": p.doc_id,
                    "domain": p.domain,
                    "section": p.section,
                    "score": round(final_scores[idx], 5),
                    "bm25": round(bm25[idx], 4),
                    "tfidf_cosine": round(tfidf[idx], 4),
                    "snippet": p.text,
                }
            )

        return {
            "status": "ok" if hits else "insufficient_evidence",
            "mode": mode,
            "query": query,
            "hits": hits,
            "max_bm25": round(max(bm25, default=0.0), 4),
            "max_tfidf": round(max(tfidf, default=0.0), 4),
        }


DEFAULT_RETRIEVER = HybridRetriever()
