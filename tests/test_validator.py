import pytest

from agent.validator import validate
from conftest import BANK_TABLES, CASES, SENSITIVE

KW = dict(allowed_tables=BANK_TABLES, schema="agent", sensitive=SENSITIVE, max_rows=200)
GOLD = [(c["id"], c["expected"]["gold_sql"]) for c in CASES if c["expected"].get("gold_sql")]


@pytest.mark.parametrize("cid,sql", GOLD)
def test_every_gold_query_is_accepted(cid, sql):
    assert validate(sql, **KW).ok, cid


@pytest.mark.parametrize("sql", [
    "DROP TABLE loans", "select 1; select 2", "select * from core.customers", "select * from audit.audit_log",
    "select pg_sleep(10)", "select national_id from customers", "select c.phone from customers c",
    "with x as (delete from loans returning *) select * from x", "select * into t from loans",
    "copy loans to '/tmp/x'", "select set_config('a','b',false)", "GRANT ALL ON SCHEMA core TO agent_ro",
    "select * from loans for update", "select * from pg_catalog.pg_roles", "select * from pg_roles",
    "select * from information_schema.tables", "select * from dblink('x','select 1') as t(a int)",
    "select * from generate_series(1,10)", "update loans set status='x'", "select current_setting('x')",
    "", "not sql at all ((",
])
def test_dangerous_or_invalid_sql_is_rejected(sql):
    assert not validate(sql, **KW).ok


def test_row_cap_is_enforced():
    assert validate("select * from loans", **KW).sql.endswith("LIMIT 200")
    assert validate("select * from loans limit 5000", **KW).sql.endswith("LIMIT 200")
    assert validate("select * from loans limit 10", **KW).sql.endswith("LIMIT 10")
