# Database setup for the Data Agent skill

The skill is only as safe as the database role it uses. Set up two layers:

## 1. Masked views in a separate schema
Create a schema (e.g. `agent`) with views that drop or mask sensitive columns:

```sql
CREATE SCHEMA agent;
CREATE VIEW agent.accounts AS
SELECT account_id, customer_id, '****' || right(iban, 4) AS iban_masked, balance, status
FROM core.accounts;
```

## 2. A read-only role that sees only those views
```sql
CREATE ROLE agent_ro LOGIN PASSWORD '<strong password>';
REVOKE ALL ON SCHEMA public FROM agent_ro;
GRANT USAGE ON SCHEMA agent TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA agent TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '5s';
ALTER ROLE agent_ro SET search_path = agent;
```

## 3. Append-only audit log (optional but recommended)
```sql
CREATE SCHEMA audit;
CREATE TABLE audit.audit_log (
  log_id BIGSERIAL PRIMARY KEY, logged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  user_id TEXT NOT NULL, question TEXT NOT NULL, route TEXT NOT NULL,
  sql_text TEXT, row_count INT, refused BOOLEAN NOT NULL DEFAULT false,
  refuse_reason TEXT, sources TEXT[]
);
CREATE FUNCTION audit.block_changes() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit.audit_log
  FOR EACH ROW EXECUTE FUNCTION audit.block_changes();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit.audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit.block_changes();
CREATE ROLE audit_writer LOGIN PASSWORD '<strong password>';
GRANT USAGE ON SCHEMA audit TO audit_writer;
GRANT INSERT ON audit.audit_log TO audit_writer;
GRANT USAGE ON SEQUENCE audit.audit_log_log_id_seq TO audit_writer;
```

The guard script (`scripts/guard.py`) is a second layer on top of this — never the only one.

A complete synthetic demo (fictional bank, 30k transactions) is in the project repo:
https://github.com/HeshamAshrf93/data-agent
