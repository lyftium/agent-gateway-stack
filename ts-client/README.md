# `@lyftium/agent-gateway-client` (TypeScript SDK)

Zero-runtime-dependency TypeScript client for `agent-gateway-stack`, compiled with `strict`, `noUncheckedIndexedAccess`, and `exactOptionalPropertyTypes`.

## Features

- **`GatewayClient`**: Bearer auth, `x-request-id` correlation, gateway route metadata (`x-gateway-model`, `x-gateway-upstream`), chunked SSE streaming (`streamChatCompletions`), bounded retries on transient `502`/`503`/`504`, `Retry-After` parsing on `429`, and `AbortSignal`/timeout enforcement.
- **`AgentClient`**: Typed `/v1/agent/runs` and `/v1/agent/approvals` methods with discriminated-union `ApprovalResponse` (`accepted` | `duplicate` | `rejected`) and `runWithApprovalHandler()` for human-in-the-loop automation.
- **`computeApprovalFingerprint`**: Canonical-JSON SHA-256 fingerprint matching Python's `agent_stack.agent.approval.approval_fingerprint()` byte-for-byte.

## Quick start

```bash
cd ts-client
npm install
npm run typecheck
npm test
```

```ts
import { AgentClient, GatewayClient } from "@lyftium/agent-gateway-client";

const agent = new AgentClient({ baseUrl: "http://127.0.0.1:8000" });

const outcome = await agent.runWithApprovalHandler(
  { task: "Queue CFD run wing-01 with 250000 cells" },
  async (pending) => ({ approve: true, approvedBy: "ops-lead" }),
);

if (outcome.approval?.status === "accepted") {
  console.log(outcome.approval.job_id, outcome.approval.idempotency_key);
}
```
