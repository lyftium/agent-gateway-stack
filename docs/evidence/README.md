# Evidence

Recorded local results for this demonstrator. Quote only what these files contain.

| File | What it records | Boundary |
|---|---|---|
| [`laptop-smoke-2026-11-04.md`](laptop-smoke-2026-11-04.md) | Local CPU test / Compose path notes | Mock LLM only |
| [`kind-smoke-2026-11-04.md`](kind-smoke-2026-11-04.md) | Kind apply, Ready pods, agent ISA run, approve-once | Local Kind; mock backend |
| [`kind-apply/`](kind-apply/) | Transcripts behind the Kind smoke summary | Includes deploy and agent-run logs |
| [`tool-eval-2026-12-22.md`](tool-eval-2026-12-22.md) | Six-task real-model tool eval through the gateway | One 1.5B Q4 model, one CPU run; not a production score |
| [`../rag-eval.md`](../rag-eval.md) | Tiny lexical retrieval check and public SciFact ranking | Lexical 24-passage set, plus n=300 SciFact; not answer faithfulness |

Public CI: [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). Image digests: [`docs/image-digests.md`](../image-digests.md).

Do not invent timings, digests, or tool-calling accuracy. Approval here records an intent; it is not an independent operator auth system.
