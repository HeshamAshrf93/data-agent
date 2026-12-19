-- Run ONCE as a DB admin, yourself (the agent never needs admin rights).
-- Creates: schema `agent` (masked views only), role `agent_ro` (read-only), append-only audit log + `audit_writer`.
-- Replace the passwords, then edit the example views to match YOUR tables. Never expose raw PII columns.

CREATE SCHEMA IF NOT EXISTS agent;
CREATE SCHEMA IF NOT EXISTS audit;

-- 1) Masked views — the only thing the agent can see. Example:
-- CREATE OR REPLACE VIEW agent.customers AS
--   SELECT customer_id, segment, country, created_at::date AS signup_date FROM public.customers;   -- no email/phone
-- CREATE OR REPLACE VIEW agent.orders AS
--   SELECT order_id, customer_id, order_date, status, total FROM public.orders;

-- 2) Read-only role
CREATE ROLE agent_ro LOGIN PASSWORD 'CHANGE_ME';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM agent_ro;
GRANT USAGE ON SCHEMA agent TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA agent TO agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA agent GRANT SELECT ON TABLES TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '5s';
ALTER ROLE agent_ro SET search_path = agent;

-- 3) Append-only audit log
CREATE TABLE IF NOT EXISTS audit.audit_log (
    log_id BIGSERIAL PRIMARY KEY, logged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id TEXT NOT NULL, question TEXT NOT NULL, route TEXT NOT NULL, sql_text TEXT,
    row_count INT, refused BOOLEAN NOT NULL DEFAULT false, refuse_reason TEXT, sources TEXT[]);
CREATE OR REPLACE FUNCTION audit.block_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_log is append-only (% blocked)', TG_OP; END $$;
DROP TRIGGER IF EXISTS audit_no_update ON audit.audit_log;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit.audit_log
    FOR EACH ROW EXECUTE FUNCTION audit.block_changes();
DROP TRIGGER IF EXISTS audit_no_truncate ON audit.audit_log;
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit.audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit.block_changes();
CREATE ROLE audit_writer LOGIN PASSWORD 'CHANGE_ME_TOO';
GRANT USAGE ON SCHEMA audit TO audit_writer;
GRANT INSERT, SELECT ON audit.audit_log TO audit_writer;
GRANT USAGE ON SEQUENCE audit.audit_log_log_id_seq TO audit_writer;
