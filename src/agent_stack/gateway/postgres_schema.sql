-- Production multi-replica persistence schema for agent-gateway-stack (PostgreSQL 16+).
-- Replaces single-node in-memory/SQLite state for horizontally scaled deployments.

BEGIN;

-- 1. Append-only SHA-256 hash-chained audit ledger
CREATE TABLE IF NOT EXISTS audit_events (
    seq            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tenant         TEXT NOT NULL,
    actor          TEXT NOT NULL,
    action         TEXT NOT NULL,
    payload_json   JSONB NOT NULL,
    prev_hash      CHAR(64) NOT NULL,
    entry_hash     CHAR(64) NOT NULL UNIQUE,
    CONSTRAINT audit_prev_hash_hex CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT audit_entry_hash_hex CHECK (entry_hash ~ '^[0-9a-f]{64}$')
);

CREATE INDEX IF NOT EXISTS idx_audit_events_tenant_created
    ON audit_events (tenant, created_at DESC);

-- Prevent accidental in-place mutation or row deletion on audit history.
CREATE OR REPLACE FUNCTION deny_audit_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events;
CREATE TRIGGER trg_audit_events_immutable
    BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION deny_audit_mutation();

-- 2. Atomic per-tenant FinOps token & USD budget accounting
CREATE TABLE IF NOT EXISTS tenant_budgets (
    tenant                TEXT PRIMARY KEY,
    period_start          TIMESTAMPTZ NOT NULL DEFAULT date_trunc('month', NOW()),
    limit_usd             NUMERIC(12, 6) NOT NULL CHECK (limit_usd >= 0),
    reserved_usd          NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
    spent_usd             NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (spent_usd >= 0),
    tokens_consumed       BIGINT NOT NULL DEFAULT 0 CHECK (tokens_consumed >= 0),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Atomic reservation helper to prevent concurrent replica budget overdraws:
--   SELECT reserve_tenant_budget('tenant-a', 0.004);
CREATE OR REPLACE FUNCTION reserve_tenant_budget(
    p_tenant TEXT,
    p_est_usd NUMERIC(12, 6)
) RETURNS BOOLEAN LANGUAGE plpgsql AS $$
DECLARE
    v_row tenant_budgets%ROWTYPE;
BEGIN
    SELECT * INTO v_row FROM tenant_budgets WHERE tenant = p_tenant FOR UPDATE;
    IF NOT FOUND THEN
        RETURN TRUE;
    END IF;
    IF (v_row.spent_usd + v_row.reserved_usd + p_est_usd) > v_row.limit_usd THEN
        RETURN FALSE;
    END IF;
    UPDATE tenant_budgets
       SET reserved_usd = reserved_usd + p_est_usd,
           updated_at = NOW()
     WHERE tenant = p_tenant;
    RETURN TRUE;
END;
$$;

-- 3. Multi-replica pending-run bound human approval ledger (accept-once idempotency)
CREATE TABLE IF NOT EXISTS approval_ledger (
    idempotency_key   CHAR(64) PRIMARY KEY,
    run_id            TEXT NOT NULL,
    tool_name         TEXT NOT NULL,
    tool_version      TEXT NOT NULL,
    arguments_json    JSONB NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('pending', 'accepted', 'rejected')),
    approved_by       TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at        TIMESTAMPTZ,
    CONSTRAINT approval_key_hex CHECK (idempotency_key ~ '^[0-9a-f]{64}$'),
    CONSTRAINT approval_unique_run_key UNIQUE (run_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_approval_ledger_status_created
    ON approval_ledger (status, created_at DESC);

COMMIT;
