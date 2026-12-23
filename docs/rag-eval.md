# Retrieval evaluation

Two retrieval measurements live in this repository. They answer different
questions. Neither is an end-to-end RAG answer-faithfulness score, and neither
is a neural dense-retrieval leaderboard.

## Tiny lexical check (existing)

**Question.** On the 24-passage engineering and platform corpus used by
`search_engineering_docs`, do the in-process lexical retrievers recover the
labelled passage and abstain on four out-of-scope probes?

**Harness.** [`bench/rag_eval.py`](../bench/rag_eval.py). Raw file:
[`results/rag-eval.json`](../results/rag-eval.json).

This set is lexical and tiny: 24 self-contained passages, 16 answerable queries
written against those passages, and 4 refusal probes. Abstention floors
(`min_bm25_score=5.5`, `min_tfidf_cosine=0.25`) were calibrated on that same
set. The published figures are R@1 / R@3 / MRR@5 / nDCG@5 / refusal accuracy
`1.00` for `bm25`, `tfidf_char_word`, and `hybrid_rrf`. Those numbers describe
that closed lexical check. They are not a public IR benchmark score.

## Public SciFact check (this note)

**Question.** On a public scientific claim-retrieval set that the product
retriever was not written against, what ranking quality does the same lexical
code achieve, and can a local dense retriever run on this machine without a
paid API?

**Corpus.** BEIR SciFact: Wadden et al., scientific abstracts and claims, as
packaged by Thakur et al. Download (no account, no paid API):

`https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip`

The zip is not committed. The harness records the SHA-256 of the downloaded
file. Expected layout after unzip: `scifact/corpus.jsonl`,
`scifact/queries.jsonl`, `scifact/qrels/test.tsv`.

**Split.** Test qrels only. Train and development qrels are not scored.

**Pass rule, frozen before scoring.** This rule was written before any SciFact
query was ranked.

1. A document is relevant to a query when the test qrel score is greater than 0.
2. Ranking uses the top 10 hits. Product abstention floors calibrated on the
   24-passage corpus are not applied (`allow_abstention=False`).
3. For each test query:
   - Recall@1 is 1 if the first hit is relevant, else 0.
   - Recall@10 is `|relevant ∩ top-10| / |relevant|`.
   - Reciprocal rank is `1/rank` of the first relevant hit in the top 10, else 0.
   - nDCG@10 uses binary gain `rel ∈ {0,1}` and discount `1/log2(rank+1)`.
     Ideal DCG is the same formula on the min(`|relevant|`, 10) relevant
     documents. If ideal DCG is 0 the query is skipped; SciFact test queries
     in this harness all have at least one relevant document.
4. Reported figures are macro-averages over the frozen test query set.
5. There is no numeric quality gate. A completed run publishes the measured
   averages, `n` (queries and passages), the command, and the limits. Numbers
   are not rounded up to a claimed pass.
6. Dense retrieval is scored only if a local encoder actually runs. If it
   cannot run, the report says so and no dense score is invented.

**Lexical systems.** The same `HybridRetriever` used by `search_engineering_docs`,
with modes `bm25`, `tfidf_char_word`, and `hybrid_rrf`. Each SciFact document is
one passage: `doc_id` is the corpus `_id`, `section` is the title, `text` is the
abstract.

**Dense system, if it runs.** Cosine ranking of L2-normalized embeddings from a
local sentence encoder. No paid embedding API.

**What this is not.** Not LLM answer generation, not citation faithfulness, not
the 24-passage product corpus, and not a production RAG score. SciFact queries
are scientific claims; the product tool still searches the 24 engineering and
platform notes.

## Results (saved artefact)

Recorded 2026-12-22 on a CPU eval VM (Intel Xeon, 4 vCPU, no GPU), Python
3.12.3. Numbers below are copied from
[`results/scifact-rag-eval.json`](../results/scifact-rag-eval.json). Zip
SHA-256 `536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165`.
Corpus 5,183 passages. Test queries n=300. 339 positive qrel pairs. Ranking
cut-off 10. Abstention off.

| Retriever | R@1 | R@10 | MRR@10 | nDCG@10 | p50 (ms) |
|---|---:|---:|---:|---:|---:|
| `bm25` | 0.5233 | 0.7645 | 0.6090 | 0.6434 | 151.47 |
| `tfidf_char_word` | 0.4933 | 0.8067 | 0.6032 | 0.6464 | 149.68 |
| `hybrid_rrf` | 0.5267 | 0.7838 | 0.6202 | 0.6561 | 152.66 |
| `dense_minilm` (`all-MiniLM-L6-v2`) | 0.5033 | 0.7833 | 0.6047 | 0.6451 | 17.15 |

The dense row is a local CPU encoding of the same corpus and queries. It is
not a paid embedding API score. Lexical p50 is in-process Python ranking over
5,183 passages on this VM. Dense p50 is query encoding plus cosine scan after
the corpus embeddings were already built.

A re-run of the tiny lexical check on this VM reproduced R@1 / R@3 / MRR@5 /
nDCG@5 / refusal accuracy `1.00`. Latency microseconds from that re-run are
not substituted for the published table.

## Limits

- SciFact is a public scientific claim set, not the 24-passage product corpus
  and not an aerospace document store.
- Retrieval metrics only. No generator, no citation check, no answer
  faithfulness.
- One run, one machine. Lexical ranking is deterministic for this code; dense
  encoding can move slightly with library versions.
- Product abstention floors were not used. An unseen corpus still needs its
  own abstention calibration if refusal is required.
- CI does not download SciFact, MiniLM, or PyTorch.

## Reproduction

Tiny lexical check (already published):

```bash
python bench/rag_eval.py --repeats 25 --out results/rag-eval.json
```

Public SciFact check. The lexical modes need only the repository install.
The dense row needs a local `sentence-transformers` install and a MiniLM
download; if that encoder cannot run, the harness records `dense.ran=false`
and writes no dense score.

```bash
python bench/public_rag_eval.py --download --out results/scifact-rag-eval.json
```

CI does not download SciFact and does not run the public eval. Metric unit
tests use a fixture ranking and do not fetch the corpus.
