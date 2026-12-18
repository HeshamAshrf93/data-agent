-- Masked views: the ONLY objects the agent can read.
-- Sensitive columns are either dropped or masked to the last 4 characters.

CREATE OR REPLACE VIEW agent.branches AS
SELECT branch_id, name, city, country FROM core.branches;

CREATE OR REPLACE VIEW agent.customers AS
SELECT customer_id,
       full_name,
       segment, risk_rating, nationality, branch_id, joined_on
       -- national_id, phone, email: EXCLUDED
FROM core.customers;

CREATE OR REPLACE VIEW agent.accounts AS
SELECT account_id, customer_id,
       '****' || right(iban, 4) AS iban_masked,
       account_type, currency, balance, status, opened_on
FROM core.accounts;

CREATE OR REPLACE VIEW agent.cards AS
SELECT card_id, account_id,
       '****' || right(card_number, 4) AS card_masked,
       card_type, credit_limit, status, issued_on
FROM core.cards;

CREATE OR REPLACE VIEW agent.transactions AS
SELECT txn_id, account_id, txn_at, amount, direction, txn_type, channel,
       counterparty_country, description
FROM core.transactions;

CREATE OR REPLACE VIEW agent.loans AS
SELECT loan_id, customer_id, product, principal, interest_rate, start_date,
       term_months, outstanding, days_past_due, status
FROM core.loans;

-- Roles ---------------------------------------------------------------------
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agent_ro') THEN
        CREATE ROLE agent_ro LOGIN PASSWORD 'change_me_in_env';
    END IF;
END $$;

REVOKE ALL ON SCHEMA core FROM agent_ro;
REVOKE ALL ON ALL TABLES IN SCHEMA core FROM agent_ro;

GRANT USAGE ON SCHEMA agent TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA agent TO agent_ro;

ALTER ROLE agent_ro SET statement_timeout = '5s';
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET search_path = agent;

-- Separate writer used ONLY by the app's audit logger (never by LLM-generated SQL).
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'audit_writer') THEN
        CREATE ROLE audit_writer LOGIN PASSWORD 'change_me_in_env';
    END IF;
END $$;
GRANT USAGE ON SCHEMA audit TO audit_writer;
GRANT INSERT, SELECT ON audit.audit_log TO audit_writer;
GRANT USAGE ON SEQUENCE audit.audit_log_log_id_seq TO audit_writer;
