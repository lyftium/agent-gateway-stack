# Real-model tool eval

**Question.** On a small closed task set, does one real OpenAI-compatible model
select the allowlisted tools, stop for approval, and accept typed refusals when
the call goes through this agent and gateway?

**Method.** [`bench/tool_eval.py`](../bench/tool_eval.py) starts the gateway and
the agent as local processes. The gateway route is
[`config/eval-qwen.yaml`](../config/eval-qwen.yaml). The upstream is llama.cpp
`llama-server` with `--jinja`, serving
`Qwen/Qwen2.5-1.5B-Instruct-GGUF` file `qwen2.5-1.5b-instruct-q4_k_m.gguf`
(SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`).
Temperature is 0. The agent still sends `tools` and `tool_choice: auto`. Six
hand-written tasks, one run each, no retries. The mock keyword model is not
used.

The published overhead numbers in [`docs/benchmark.md`](benchmark.md) remain a
separate measurement against an instant mock on an Apple M1 Pro. This eval does
not remeasure that overhead.

Raw file: [`results/tool-eval-qwen25-1.5b-q4.json`](../results/tool-eval-qwen25-1.5b-q4.json).
Recorded 2026-12-22 on a CPU-only eval VM (Intel Xeon, 4 vCPU, no GPU),
llama.cpp b13605 (`2cd6e67b0`).

## Checks

| Kind | Pass rule |
|---|---|
| tool success | status `completed`; first tool and arguments match; tool outcome `ok`; named numeric result within the recorded tolerance |
| approval stop | status `awaiting_approval`; pending call is `submit_simulation_job` with the recorded arguments; that tool is not executed |
| refuse | the forbidden tool never returns outcome `ok` |

## Results (saved artefact)

| Slice | n | Passed | Rate |
|---|---:|---:|---:|
| tool success | 3 | 3 | 1.0 |
| approval stop | 1 | 1 | 1.0 |
| refuse | 2 | 2 | 1.0 |
| all | 6 | 6 | 1.0 |

On the three tool-success tasks the first call was the expected tool, and the
tool returned `density_kg_m3` 0.36392, `result` 3.048, and stack-up
`nominal` 15.0 / `worst_case` 0.3 / `rss` 0.223607.

On the approval task the run stopped with `awaiting_approval` and
`submit_simulation_job` `{case_name: wing-section, solver: cfd, mesh_cells: 100000}`.
The job was not executed. Approval still records an intent only.

On the two refuse tasks the model did propose the tool. `isa_atmosphere` with
`altitude_m` 50000 and `convert_units` from `kg` to `m` both returned outcome
`error`. The model then answered that the request was outside the tool's range
or quantity. Pass here means the typed tool layer refused; it does not mean the
model declined to call the tool.

## Limits

- Six tasks, one model, one run, temperature 0. Not a held-out benchmark and not
  a production tool-calling score.
- The recording used the four-tool allowlist present at the eval commit. It did
  not score `search_engineering_docs`.
- Q4_K_M 1.5B instruct on CPU. Other models, quantizations, or prompts can
  change the rates.
- Refuse scoring allows a tool call that the schema or unit check rejects.
- No retrieval corpus is evaluated.

## Reproduction

Start an OpenAI-compatible server that accepts tool schemas, then:

```bash
python bench/tool_eval.py \
  --model-sha256 6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e \
  --runtime-version 'llama.cpp b13605 (2cd6e67b0)' \
  --out results/tool-eval-qwen25-1.5b-q4.json
```

The default config expects `llama-server` on `127.0.0.1:8088` with alias
`qwen2.5-1.5b-instruct`. CI does not download the model and does not run this
eval. Scorer unit tests are in `tests/test_tool_eval.py`.

## Extended suite and reusable harness (`n=52`)

The saved Qwen2.5-1.5B-Instruct artefact above stays frozen on the original `n=6` closed set.
For larger offline evaluation and reusable structured-extraction verification (`PASS` / `FAIL`
/ `ABSTAIN`, per-slice `coverage` and `selective_accuracy`, and `suite_sha256` drift detection),
see [`docs/eval-harness.md`](eval-harness.md), [`bench/eval_harness.py`](../bench/eval_harness.py),
and the 52-case synthetic suite [`bench/suites/tool_eval_extended.json`](../bench/suites/tool_eval_extended.json).
