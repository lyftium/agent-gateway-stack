# Interactive maintenance assistant

The maintenance assistant combines the gateway's authenticated model routing and quotas with a
multi-turn tool-using assistant. The browser shows sensor readings, maintenance records, tool
calls, pending approvals, and the audit log.

```bash
pip install -e .
maintenance-web
```

Open http://127.0.0.1:8080. The default mode works offline with synthetic data and a scripted
model, which is clearly labeled in the interface.

To connect a real model, set `MISTRAL_API_KEY` and run:

```bash
maintenance-web --mistral-model mistral-small-latest --db maintenance.db
```

Online mode sends conversations and tool results to Mistral. The evaluation button in online mode
also sends ten synthetic evaluation cases to the model.

## Architecture

```mermaid
flowchart LR
    B[Browser] --> A[Maintenance assistant]
    A --> G[AI gateway: authentication and quotas]
    G --> M[Mistral or offline demo model]
    A --> D[(SQLite records and audit log)]
    B -->|Approve or reject deletion| A
```

A model can only request a deletion. The operator approves or rejects each request in the browser,
and each approval can be used once. Deletion and its audit event are stored in one transaction.

The web interface is a single-user local application and binds only to `127.0.0.1`. Pending
approvals and conversation history are held in memory and are lost when the process stops.
Use `--db` to persist records and audit entries. The audit hash chain detects partial changes but
not a complete rewrite of the database.

The maintenance package incorporates the assistant, synthetic cases, and scoring code from
`llm-tool-call-eval` (commit `bfc45dc6`).
