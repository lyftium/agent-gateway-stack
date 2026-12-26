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

## Ask questions about documents

The **Maintenance documents** panel lets you paste text or import a UTF-8 `.txt` or `.md` file.
The library holds up to 20 documents of 20,000 characters each, including three synthetic manuals.
Importing the same title and content twice does not create a duplicate. Use `--db` to keep
imported documents after a restart. In Mistral mode, retrieved passages are sent to Mistral.

The assistant searches documents with the gateway project's hybrid retriever, which combines
BM25 and TF-IDF rankings. It returns up to three passages or reports insufficient evidence.
The browser displays the retrieved passages next to the answer. If the model cites a document
passage that was never retrieved in the conversation, the application withholds that answer.
This check verifies that a citation refers to a retrieved passage; it does not prove that the
passage supports every statement in the answer. Retrieval is lexical, so questions using different
wording may miss relevant passages.

The built-in tool-calling evaluation still uses its original four tools and ten synthetic cases.
It does not evaluate document retrieval.

## Architecture

```mermaid
flowchart LR
    B[Browser] --> A[Maintenance assistant]
    A --> G[AI gateway: authentication and quotas]
    G --> M[Mistral or offline demo model]
    A --> D[(SQLite records, documents and audit log)]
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

## Static browser demo

```bash
maintenance-export --out demos/maintenance-assistant/index.html
```

Copy the generated HTML file to a static host. It runs without a server or network requests.
Visitors can inspect synthetic sensors, search manuals, import text documents, and approve or
reject deletions. The browser demo adds sensor S-202 with no reading to show how missing data is
displayed. Its data exists only in the current page and resets when the page is reloaded.

This demo uses scripted routing and BM25 keyword search, not an LLM. The full application uses
hybrid retrieval and supports an optional Mistral model through the AI gateway.
