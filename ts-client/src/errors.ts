/**
 * Typed error hierarchy for gateway and agent HTTP calls.
 */

export class AgentStackError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = new.target.name;
  }
}

export interface HttpStatusErrorDetails {
  readonly status: number;
  readonly errorType: string | null;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;
  readonly body: unknown;
}

export class HttpStatusError extends AgentStackError {
  readonly status: number;
  readonly errorType: string | null;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;
  readonly body: unknown;

  constructor(message: string, details: HttpStatusErrorDetails) {
    super(message);
    this.status = details.status;
    this.errorType = details.errorType;
    this.requestId = details.requestId;
    this.retryAfterSeconds = details.retryAfterSeconds;
    this.body = details.body;
  }
}

export class RequestTimeoutError extends AgentStackError {
  readonly timeoutMs: number;

  constructor(url: string, timeoutMs: number, cause?: unknown) {
    super(`Request to ${url} timed out after ${timeoutMs} ms`, { cause });
    this.timeoutMs = timeoutMs;
  }
}

export class FingerprintMismatchError extends AgentStackError {
  readonly expected: string;
  readonly actual: string;

  constructor(expected: string, actual: string) {
    super(
      `Approval idempotency key mismatch: expected ${expected}, server returned ${actual}`,
    );
    this.expected = expected;
    this.actual = actual;
  }
}
