# An OpenAI-compatible gateway and a bounded tool-calling loop

![CI](https://github.com/lyftium/agent-gateway-stack/actions/workflows/ci.yml/badge.svg)

**Abstract.** Clients often rebuild API keys, quotas, and failover beside every model service, and a tool-calling loop needs a boundary before a side effect. This repository is two small FastAPI services: an OpenAI-compatible gateway and an agent limited to typed, allowlisted tools. The agent stops on an approval-required call. The approvals endpoint records an accepted intent in an in-memory accept-once ledger. It does not execute a real job, does not resume the run, and has no operator authentication beyond the supplied operator string and the demo deployment boundary. Latency was measured on one Apple M1 Pro against an instant mock, one uvicorn worker per service, 1,500 requests per repetition, median of three repetitions. At concurrency 1 the gateway added 1.65 ms (non-stream; direct p50 1.03 ms, gateway p50 2.67 ms) and 1.54 ms (stream; direct p50 1.55 ms, gateway p50 3.09 ms). These figures are overhead over an instant backend. They are not inference latency or cluster capacity. A separate six-task check on one CPU VM sent the same agent through the gateway to Qwen2.5-1.5B-Instruct Q4_K_M. All 6 recorded checks passed: 3/3 typed tool successes, 1/1 approval stop, and 2/2 refuses after the tool layer rejected an out-of-range altitude and a mass-to-length conversion. That set is small, one run, temperature 0. It is not a production tool-calling score. The recorded cluster check is local Kind with the mock.

**Keywords:** LLM gateway, tool calling, allowlist, quota, failover, approval boundary, latency overhead, tool eval

[Demo](docs/DEMO.md) · [Evidence](docs/evidence/README.md) · [Benchmark method](docs/benchmark.md) · [Tool eval](docs/tool-eval.md) · [Verification boundary](docs/vnv.md)

## Method

The gateway identifies tenants by SHA-256 hashes of API keys, enforces per-model allowlists and request token caps, and fails over an ordered upstream list on connection errors and HTTP 5xx. Streaming forwards upstream bytes and parses only the lines needed for first-token timing and the usage block. Token use is charged after the upstream response, so concurrent requests can overdraw a budget. Quotas and the approval ledger are in-memory and per replica. Implemented request paths do not log prompt content. Request ids, metrics, and usage accounting are part of the service.

The agent keeps a closed tool registry, validates typed arguments, applies timeouts, and bounds the model-call loop. Read-only tools cover an ISA atmosphere calculation, unit conversion, and tolerance stack-ups. The only side-effect-shaped tool returns `awaiting_approval`. A later approvals call records one accepted fingerprint; a repeat is a duplicate. Selected tests cover unknown or disallowed calls and this side-effect gate. Those tests are not a security assessment.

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

A later check used a real OpenAI-compatible model. [`bench/tool_eval.py`](bench/tool_eval.py) ran agent → gateway → llama.cpp `llama-server` with Qwen2.5-1.5B-Instruct Q4_K_M, temperature 0, six hand-written tasks, one run each. Numbers below are copied from [`results/tool-eval-qwen25-1.5b-q4.json`](results/tool-eval-qwen25-1.5b-q4.json). Method: [docs/tool-eval.md](docs/tool-eval.md).

| Slice | n | Passed | Rate |
|---|---:|---:|---:|
| tool success | 3 | 3 | 1.0 |
| approval stop | 1 | 1 | 1.0 |
| refuse | 2 | 2 | 1.0 |
| all | 6 | 6 | 1.0 |

The three tool-success tasks returned `density_kg_m3` 0.36392, `3.048` m from 10 ft, and stack-up nominal 15.0 / worst case 0.3 / RSS 0.223607. The approval task stopped with `awaiting_approval` for `submit_simulation_job` (`wing-section`, `cfd`, 100000 cells) and did not execute the job. On the two refuse tasks the model proposed the tool; `isa_atmosphere(50000)` and `convert_units(10 kg → m)` returned typed errors, and the model then reported the refusal.

## Limits

- Quotas and the approval ledger are per replica and in memory. There is no shared durable store. Concurrent calls can overdraw a token budget because usage is charged after the upstream response.
- Approval records an intent. It is not operator authentication, not execution of a real side effect, and not an automatic resume.
- Overhead is an instant mock on one laptop, with client, gateway, and mock sharing the CPU. Absolute latency and throughput do not transfer to a cluster or a real model. Long generations would make this hop a smaller share of end-to-end time; that case was not measured here.
- The real-model tool eval is six tasks, one 1.5B Q4_K_M model, one CPU run, temperature 0. It is not a held-out benchmark and not a production tool-calling score. Refuse passes are typed tool errors after the model proposed the call. Selected injection tests do not establish a security property beyond the cases they run.
- Local Kind transcripts and manifest schema checks are not a production deployment. GPU-backed overlays in the tree have not been applied.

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
curl -s localhost:8000/v1/agent/runs -H 'content-type: application/json' \
  -d '{"task": "Air density at 11000 m in the ISA model?"}'
docker compose down
```

The published overhead file was not re-run for this note. The command that matches the recorded method:

```bash
python bench/gateway_overhead.py --requests 1500 --concurrency 1,8,32 --repeats 3 \
  --out results/gateway-overhead.json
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

### Helm chart & Argo CD GitOps (`deploy/charts/` · `deploy/gitops/`)

A hardened Helm v2 chart (`deploy/charts/agent-gateway-stack/`, with zero-downtime `maxUnavailable: 0` rolling updates, `PodDisruptionBudget`, `HorizontalPodAutoscaler`, default-deny `NetworkPolicy`, non-root + read-only rootfs + `RuntimeDefault` seccomp) and a declarative Argo CD `Application` manifest (`deploy/gitops/argocd-application.yaml`) are linted and schema-checked with `kubeconform` in CI:

```bash
helm lint deploy/charts/agent-gateway-stack
helm template agent-gateway-stack deploy/charts/agent-gateway-stack
```

[Demo](docs/DEMO.md) · [Evidence](docs/evidence/README.md) · [Benchmark method](docs/benchmark.md) · [Tool eval](docs/tool-eval.md) · [Verification boundary](docs/vnv.md) · [MIT license](LICENSE)
