# Tool-using AI assistant with human approval, behind an AI gateway

A working LLM assistant for maintenance and CAD engineers. It answers from documents with
citations, calls typed tools, and stops for a human before any change takes effect. Every model
request goes through a FastAPI gateway that enforces tenant keys, quotas and failover.

**Try it without installing anything:** open the [CAD repair demo](demos/cad-repair/index.html) or
the [maintenance assistant demo](demos/maintenance-assistant/index.html) in a browser. Both
standalone demos run a scripted agent in JavaScript, not an LLM.

| Part | What it does |
|---|---|
| CAD repair agent | Edits a synthetic mounting plate through tools. An independent geometric verifier checks the result again, and the designer approves it before export (OpenSCAD, DXF, JSON). A rejected tool call returns the reason, so the agent can correct the call. [Guide](docs/cad-repair.md) |
| Maintenance assistant | Hybrid document search with cited passages (`0.6561` nDCG@10 on 300 SciFact queries; `24/24` citation grounding), sensor and record tools, operator-approved deletions, and a hash-chained SQLite audit log. [Guide](docs/maintenance-assistant.md) |
| AI gateway & governance | Tenant keys, model allowlists, token quotas, upstream failover, RBAC tool ACL (`10/10`), SHA-256 hash-chained SQLite audit (`496 µs` p50, tamper detection), FinOps budget gate, and PSI + p95 latency drift monitor. Measured overhead and controls are reported under [Four decisions you can inspect](#four-decisions-you-can-inspect). |
| TypeScript SDK, React UI & GitOps | Zero-dependency strict TypeScript client ([`ts-client/`](ts-client/README.md), Node 22 CI, SSE streaming, SHA-256 approval parity), React 19 + strict TypeScript + Vite approval & governance studio ([`web/`](web/README.md), Vitest + Vite build in CI), plus hardened Helm v2 chart (`PDB`, `HPA`, default-deny `NetworkPolicy`, non-root read-only rootfs) and declarative Argo CD `Application` validated with `kubeconform` in CI ([`deploy/`](deploy)). |

Run the complete application locally:

```bash
pip install -e .
maintenance-web
```

Open http://127.0.0.1:8080 for the maintenance assistant and http://127.0.0.1:8080/cad for CAD
repair. No API key is needed: the offline mode uses a scripted agent. To use a Mistral model, see
the [maintenance assistant guide](docs/maintenance-assistant.md).

## Design question

**What should happen when an AI assistant asks to perform an action?** I built two services to separate model access from tool execution. The gateway handles routing, failover and quotas. The agent validates arguments, bounds the number of calls and stops when an operator must approve a request.

[Run the demo](docs/DEMO.md) · [Inspect the services](src/agent_stack) · [React/TS Studio](web) · [TypeScript client](ts-client) · [Deployment](deploy)

## Four decisions you can inspect

| Decision | What I measured | Where the evidence stops |
|---|---|---|
| Require explicit approval before side effects | [Six recorded Qwen tool cases](docs/evidence/tool-eval-2026-12-22.md) passed, including three successful calls, one approval stop and two rejected arguments. | One CPU run. The tool layer rejected the invalid calls. Approval records an intent in memory. It cannot execute a job. |
| Choose a retriever by the downstream task | [On 300 SciFact queries](results/scifact-rag-eval.json), hybrid fusion had the best nDCG@10 (0.6561). Character and word TF-IDF retrieved more relevant passages at ten (recall 0.8067 versus 0.7838). | Ranking and recall measure retrieval. Generated answers need a separate evaluation. |
| Isolate gateway overhead | [Non-streaming median overhead](docs/benchmark.md) was 1.65 ms at concurrency one on an M1 Pro. | Instant mock, one worker per service, three repetitions of 1,500 requests. Model inference time is excluded. |
| Enforce RBAC, tamper-evident audit, FinOps & drift | [Governance receipt](results/governance_drift_receipt.json): RBAC `10/10`, SHA-256 SQLite audit `496.0 µs` p50 (row-100 tamper caught), `$0.01` FinOps cap enforced, PSI drift `0.049` normal vs `6.479` shifted, plus Helm v2 + Argo CD GitOps `kubeconform` CI. | Single-node SQLite fsync and synthetic Gaussian latency samples (`seed=42`). Multi-replica deployments require PostgreSQL/Redis and live Prometheus series. |

Before deploying across replicas I would move quota and approval state to shared storage, authenticate operators and test concurrent reservations.

[Demo](docs/DEMO.md) · [Evidence](docs/evidence/README.md) · [Benchmark method](docs/benchmark.md) · [Tool eval](docs/tool-eval.md) · [Retrieval eval](docs/rag-eval.md) · [Verification boundary](docs/vnv.md)

## Method

The gateway identifies tenants by SHA-256 hashes of API keys, enforces per-model allowlists and request token caps, and fails over an ordered upstream list on connection errors and HTTP 5xx. Streaming forwards upstream bytes and parses only the lines needed for first-token timing and the usage block. Token use is charged after the upstream response, so concurrent requests can overdraw a budget. Quotas and the approval ledger are in-memory and per replica. Implemented request paths do not log prompt content. Request ids, metrics, and usage accounting are part of the service.

The agent keeps a closed tool registry, validates typed arguments, applies timeouts, and bounds the model-call loop. Read-only tools cover an ISA atmosphere calculation, unit conversion, tolerance stack-ups, and grounded reference lookup (`search_engineering_docs`, a pure-Python hybrid Okapi BM25 + word/character 3–5-gram TF-IDF retriever fused with Reciprocal Rank Fusion over 24 public engineering and platform passages, with calibrated `insufficient_evidence` abstention). The only side-effect-shaped tool returns `awaiting_approval`. A later approvals call records one accepted fingerprint; a repeat is a duplicate. Selected tests cover unknown or disallowed calls and this side-effect gate. Those tests are not a security assessment.

Local packaging is Compose (`agent → gateway → mock-llm`) and a Kind overlay with a mock model and a development secret. Container settings in the manifests include a non-root user, a read-only root filesystem, dropped capabilities, and `RuntimeDefault` seccomp. Development keys in the Compose and Kind files are public demo fixtures. Further cluster overlays are in the tree and have not been applied to a GPU-backed cluster. The recorded Kind deploy and approval transcript is [`docs/evidence/kind-apply/`](docs/evidence/kind-apply/). Design notes: [docs/design.md](docs/design.md), [docs/agent.md](docs/agent.md), [docs/security-tests.md](docs/security-tests.md).

Overhead is measured by [`bench/gateway_overhead.py`](bench/gateway_overhead.py). The mock answers immediately, so the gap between a direct call and a gateway call is gateway cost (authentication, quota, usage accounting, and one extra local HTTP hop), not generation. Gateway and mock are separate single-worker uvicorn processes, without uvloop or httptools. At each concurrency the script sends 1,500 direct requests and 1,500 gateway requests, repeats that pair three times, and reports medians. Client is httpx with keep-alive, on the same machine: Apple M1 Pro (10 cores), Python 3.11.3. Method and raw files: [docs/benchmark.md](docs/benchmark.md), [`results/gateway-overhead.json`](results/gateway-overhead.json), and the previous relay in [`results/gateway-overhead-before-relay-fix.json`](results/gateway-overhead-before-relay-fix.json).

## Results

Numbers below are copied from the published benchmark tables. They were not remeasured for this note.

| Mode | Concurrency | Direct p50 | Gateway p50 | Added p50 | Gateway req/s | Errors |
|---|---:|---:|---:|---:|---:|---:|
| non-stream | 1 | 1.03 ms | 2.67 ms | +1.65 ms | 333 | 0 |
| non-stream | 8 | 7.40 ms | 13.32 ms | +5.92 ms | 500 | 0 |
| non-stream | 32 | 59.4 ms | 117.1 ms | +57.7 ms | 201 | 0 |
| stream | 1 | 1.55 ms | 3.09 ms | +1.54 ms | 299 | 0 |
| stream | 8 | 7.50 ms | 15.28 ms | +7.78 ms | 401 | 0 |
| stream | 32 | 72.8 ms | 115.9 ms | +43.1 ms | 157 | 0 |

An earlier streaming relay parsed each SSE event as JSON and re-serialized it. The current relay forwards upstream bytes. Recorded added p50 and gateway throughput:

| Concurrency | Added p50, before | Added p50, after | Gateway req/s, before | after |
|---:|---:|---:|---:|---:|
| 1 | +1.70 ms | +1.54 ms | 253 | 299 |
| 8 | +16.1 ms | +7.78 ms | 206 | 401 |
| 32 | +35.2 ms | +43.1 ms | 176 | 157 |

At concurrency 32 the single worker is saturated. The benchmark note records gateway p50 per repeat of 105–127 ms after the relay change and 81–113 ms before, and treats that row as saturation rather than a precise delta. A cProfile at concurrency 1, recorded in the same note, attributes about 0.4 ms to gateway Python. An aiohttp client on the same machine completed the same upstream call in 1.1 ms versus 2.3 ms for httpx. Neither client change nor `uvicorn[standard]` was applied.

A Compose check against the keyword mock, task “Air density at 11000 m in the ISA model?”, completes with tool `isa_atmosphere` and `density_kg_m3` 0.36392 (temperature 216.65 K, pressure 22632.0 Pa, speed of sound 295.07 m/s). The mock returns that computed object verbatim. It is a test double, not a model score. Run ids and timings vary. Kind evidence is summarized in [docs/evidence/README.md](docs/evidence/README.md).

A later check used a real OpenAI-compatible model. [`bench/tool_eval.py`](bench/tool_eval.py) ran agent → gateway → llama.cpp `llama-server` with Qwen2.5-1.5B-Instruct Q4_K_M, temperature 0, six hand-written tasks, one run each. Numbers below are copied from [`results/tool-eval-qwen25-1.5b-q4.json`](results/tool-eval-qwen25-1.5b-q4.json). Method: [docs/tool-eval.md](docs/tool-eval.md). That recording used the four-tool allowlist present at the eval commit; it did not score `search_engineering_docs`.

| Slice | n | Passed | Rate |
|---|---:|---:|---:|
| tool success | 3 | 3 | 1.0 |
| approval stop | 1 | 1 | 1.0 |
| refuse | 2 | 2 | 1.0 |
| all | 6 | 6 | 1.0 |

The three tool-success tasks returned `density_kg_m3` 0.36392, `3.048` m from 10 ft, and stack-up nominal 15.0 / worst case 0.3 / RSS 0.223607. The approval task stopped with `awaiting_approval` for `submit_simulation_job` (`wing-section`, `cfd`, 100000 cells) and did not execute the job. On the two refuse tasks the model proposed the tool; `isa_atmosphere(50000)` and `convert_units(10 kg → m)` returned typed errors, and the model then reported the refusal.

Lexical retrieval check for `search_engineering_docs` ([`bench/rag_eval.py`](bench/rag_eval.py), [`results/rag-eval.json`](results/rag-eval.json)) across 24 passages and 20 labeled queries (16 answerable, 4 out-of-scope refusal probes, 25 latency repeats per mode, calibrated floors `min_bm25_score=5.5`, `min_tfidf_cosine=0.25`). This set is lexical and tiny. A re-run on the SciFact recording VM reproduced the ranking and refusal figures below. Method: [docs/rag-eval.md](docs/rag-eval.md).

| Retriever | R@1 | R@3 | MRR@5 | nDCG@5 | Refusal acc. | False cite | p50 (µs) | p95 (µs) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `bm25` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.00 | 203.6 | 388.5 |
| `tfidf_char_word` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.00 | 219.8 | 1021.5 |
| `hybrid_rrf` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.00 | 215.0 | 523.8 |

A separate public retrieval check used BEIR SciFact test queries against 5,183 scientific abstracts ([`bench/public_rag_eval.py`](bench/public_rag_eval.py), [`results/scifact-rag-eval.json`](results/scifact-rag-eval.json)). Pass rule frozen before scoring: [docs/rag-eval.md](docs/rag-eval.md). n=300 queries, 339 positive qrels, top 10, abstention off. Same lexical `HybridRetriever` modes as the product tool, plus a local `all-MiniLM-L6-v2` dense ranker. Recorded 2026-12-22 on a CPU eval VM (Intel Xeon, 4 vCPU, no GPU). Command: `python bench/public_rag_eval.py --download --out results/scifact-rag-eval.json`.

| Retriever | n | R@1 | R@10 | MRR@10 | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| `bm25` | 300 | 0.5233 | 0.7645 | 0.6090 | 0.6434 |
| `tfidf_char_word` | 300 | 0.4933 | 0.8067 | 0.6032 | 0.6464 |
| `hybrid_rrf` | 300 | 0.5267 | 0.7838 | 0.6202 | 0.6561 |
| `dense_minilm` | 300 | 0.5033 | 0.7833 | 0.6047 | 0.6451 |

These SciFact figures are ranking metrics on a public claim-retrieval set. They are not the 24-passage product corpus, not LLM answer faithfulness, and not a production RAG score.

Deterministic citation-grounding check ([`src/agent_stack/agent/citation_verifier.py`](src/agent_stack/agent/citation_verifier.py), [`bench/citation_grounding_eval.py`](bench/citation_grounding_eval.py), [`results/citation-grounding-eval.json`](results/citation-grounding-eval.json)) across 24 hand-constructed cases on the 24-passage corpus (6 grounded including explicit abstention, 6 fabricated citation IDs, 6 altered numeric values, 6 unsupported claims or missing citations; 25 latency repeats):

| Cases | Exact status acc. | False-accept rate | False-reject rate | p50 (µs) | p95 (µs) |
|---:|---:|---:|---:|---:|---:|
| 24 | 1.0 | 0.0 | 0.0 | 38.0 | 75.0 |

## Limits

- Quotas and the approval ledger are per replica and in memory. There is no shared durable store. Concurrent calls can overdraw a token budget because usage is charged after the upstream response.
- Approval records an intent. It is not operator authentication, not execution of a real side effect, and not an automatic resume.
- Overhead is an instant mock on one laptop, with client, gateway, and mock sharing the CPU. Absolute latency and throughput do not transfer to a cluster or a real model. Long generations would make this hop a smaller share of end-to-end time; that case was not measured here.
- The real-model tool eval is six tasks, one 1.5B Q4_K_M model, one CPU run, temperature 0. It is not a held-out benchmark and not a production tool-calling score. That recording used the four-tool allowlist present at the eval commit and did not score `search_engineering_docs`. Refuse passes are typed tool errors after the model proposed the call. Selected injection tests do not establish a security property beyond the cases they run.
- Local Kind transcripts and manifest schema checks are not a production deployment. GPU-backed overlays in the tree have not been applied.
- The 24-passage retrieval check is lexical and tiny: 24 self-contained public reference passages and 20 queries using BM25 + char/word TF-IDF. It reports retrieval and abstention metrics, not end-to-end LLM answer faithfulness. Abstention thresholds (`min_bm25_score=5.5`, `min_tfidf_cosine=0.25`) were calibrated on the observed score gap after initial defaults (`2.0` / `0.14`) failed to refuse incidental single-word overlaps, so an unseen corpus requires recalibration.
- The SciFact check is n=300 public test queries over 5,183 abstracts. It measures ranking, including one local MiniLM dense run. It does not score generated answers, and it does not replace the 24-passage product corpus.
- The citation-grounding check is a deterministic lexical/numeric check over 24 hand-constructed cases on the 24-passage corpus. It catches unknown `[doc-id]` tags, altered numeric literals, missing citations, and low-overlap claims, but it is not a semantic NLI model and does not establish end-to-end LLM faithfulness.

## Reproduction

Python 3.11+, `make`, and a CPU are enough for the unit and integration tests. No model download.

```bash
python -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[dev]'
pytest -q
```

Do not quote a static test count; inspect the run at the current commit. Optional `make validate` needs `kubectl`, `kubeconform`, `kustomize`, `jsonschema`, and network access for small CRD schema downloads, as listed in [`docs/DEMO.md`](docs/DEMO.md). It does not apply to a cluster.

Compose, with development-only keys:

```bash
docker compose up --build
```

Open `http://localhost:8000/` to review a run in the browser, or use curl:

```bash
curl -s localhost:8000/v1/agent/runs -H 'content-type: application/json' \
  -d '{"task": "Air density at 11000 m in the ISA model?"}'
docker compose down
```

The published overhead file was not re-run for this note. The command that matches the recorded method:

```bash
python bench/gateway_overhead.py --requests 1500 --concurrency 1,8,32 --repeats 3 \
  --out results/gateway-overhead.json
python bench/rag_eval.py --repeats 25 --out results/rag-eval.json
python bench/citation_grounding_eval.py --repeats 25 --out results/citation-grounding-eval.json
python bench/public_rag_eval.py --download --out results/scifact-rag-eval.json
```

The published tool-eval file was recorded against llama.cpp on CPU. CI does not download that model. The command that matches the recorded method, after an OpenAI-compatible server is listening with the alias in [`config/eval-qwen.yaml`](config/eval-qwen.yaml):

```bash
python bench/tool_eval.py --out results/tool-eval-qwen25-1.5b-q4.json
```

### TypeScript client (`ts-client/`)

A zero-runtime-dependency TypeScript SDK (`GatewayClient`, `AgentClient`, chunked SSE streaming, bounded 5xx retries, and `runWithApprovalHandler` with Python-parity SHA-256 approval fingerprinting) lives in [`ts-client/`](ts-client/README.md) and runs in CI under Node 22 with `strict`, `noUncheckedIndexedAccess`, and `exactOptionalPropertyTypes`:

```bash
cd ts-client && npm install && npm run typecheck && npm test
```

### RBAC, Hash-Chained SQLite Audit Ledger, FinOps Gate & Drift Monitor (`results/governance_drift_receipt.json`)

[`src/agent_stack/gateway/governance.py`](src/agent_stack/gateway/governance.py) adds pure-stdlib governance primitives for regulated enterprise deployments:

| Control | Measured result (CPU, local SQLite fsync, seed 42) |
|---|---|
| **RBAC tool ACL** (`viewer`/`engineer`/`approver`/`admin`) | **10 / 10 (100%)** allow/deny decisions |
| **SHA-256 hash-chained SQLite audit log** (`200` rows) | **496.0 µs** p50 / `1,097.3 µs` p95 write · tamper at row `100` detected (`entry_hash_mismatch`) |
| **FinOps per-tenant budget gate** (`$0.01` cap) | Admitted `[2000, 2000, 1000]` tokens, rejected `500` (`finops_budget_exceeded`) |
| **PSI + p95 latency drift monitor** | Normal: `status=ok`, `PSI=0.049`, `p95_ratio=1.006` · Shifted: `status=alert`, `PSI=6.479`, `p95_ratio=1.676` |

Single-node SQLite ledger and synthetic Gaussian latency samples; multi-replica production deployments require PostgreSQL/Redis (or Kuadrant/Limitador) and live Prometheus scrape series.

### Helm chart & Argo CD GitOps (`deploy/charts/` · `deploy/gitops/`)

A hardened Helm v2 chart (`deploy/charts/agent-gateway-stack/`, with zero-downtime `maxUnavailable: 0` rolling updates, `PodDisruptionBudget`, `HorizontalPodAutoscaler`, default-deny `NetworkPolicy`, non-root + read-only rootfs + `RuntimeDefault` seccomp) and a declarative Argo CD `Application` manifest (`deploy/gitops/argocd-application.yaml`) are linted and schema-checked with `kubeconform` in CI:

```bash
helm lint deploy/charts/agent-gateway-stack
helm template agent-gateway-stack deploy/charts/agent-gateway-stack
```

### Production HA Compose, PostgreSQL DDL & Prometheus/Grafana Observability

For multi-replica deployments beyond the single-node SQLite/in-memory defaults, the repository includes:
- **PostgreSQL 16 schema ([`src/agent_stack/gateway/postgres_schema.sql`](src/agent_stack/gateway/postgres_schema.sql)):** immutable SHA-256 hash-chained `audit_events` (enforced via `BEFORE UPDATE OR DELETE` trigger), atomic row-locked `reserve_tenant_budget()` FinOps accounting (`SELECT ... FOR UPDATE`), and `(run_id, idempotency_key)`-constrained `approval_ledger`.
- **Prometheus & Grafana ([`deploy/monitoring/`](deploy/monitoring)):** scrape configs, 5 SLO alert rules matching exported metrics (`gateway_requests_total`, `gateway_request_seconds_bucket`, `gateway_quota_rejections_total`, `gateway_upstream_failures_total`, `agent_approvals_total`), and a 7-panel Grafana dashboard.
- **Full local HA stack ([`docker-compose.prod.yaml`](docker-compose.prod.yaml)):** `postgres:16-alpine` + `redis:7-alpine` + `gateway` + `agent` + `mockllm` + `prometheus` + `grafana` with healthchecks and hardened read-only rootfs defaults. *Note:* runtime adapters inside `gateway` and `agent` currently default to in-memory/SQLite state; the SQL schema and Compose profile provide the target multi-replica deployment blueprint.

[Demo](docs/DEMO.md) · [Evidence](docs/evidence/README.md) · [Benchmark method](docs/benchmark.md) · [Tool eval](docs/tool-eval.md) · [Retrieval eval](docs/rag-eval.md) · [Verification boundary](docs/vnv.md) · [MIT license](LICENSE)
