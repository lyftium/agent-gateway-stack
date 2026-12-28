# Agent Gateway Studio (`web/`)

React 19 + strict TypeScript (`strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`) + Vite frontend for `agent-gateway-stack`.

## Features
- **Live FastAPI proxy (`/v1/agent/runs`, `/v1/agent/approvals`, `/readyz`)** plus deterministic **Offline Replay** mode (zero API key required).
- **Client-side SHA-256 approval fingerprinting** via WebCrypto matching Python `agent_stack.agent.approval.approval_fingerprint` byte-for-byte.
- **RBAC role preview** (`viewer` / `engineer` / `approver` / `admin`) + live **SHA-256 hash-chained audit trail** verification.

## Commands
```bash
npm install
npm run typecheck
npm test
npm run build
npm run dev
```
