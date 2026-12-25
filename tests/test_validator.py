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


@pytest.mark.parametrize("sql", [
    "select b.name, sum(t.amount) from transactions t join accounts a on t.account_id = a.account_id cross join branches b group by b.name",
    "select b.name, count(*) from customers c, branches b group by b.name",
    "select b.name, count(*) from customers c join branches b on true group by b.name",
    "select b.name, count(*) from customers c join branches b on b.country = 'SA' group by b.name",
])
def test_unlinked_join_is_rejected(sql):
    v = validate(sql, **KW)
    assert not v.ok and "without a condition" in v.errors[0]


@pytest.mark.parametrize("sql", [
    "select b.name, count(*) from customers c, branches b where c.branch_id = b.branch_id group by b.name",
    "select 100.0 * sum(l.outstanding) / max(x.total) from loans l cross join (select sum(outstanding) total from loans) x",
    "with d as (select avg(amount) a from transactions) select count(*) from d join transactions t on t.amount > d.a",
    "select 'credit' as kind, sum(amount) from transactions where direction = 'credit' union all "
    "select 'debit', sum(amount) from transactions where direction = 'debit'",
    "select count(*) from customers c where exists (select 'x' from loans l where l.customer_id = c.customer_id)",
])
def test_legitimate_joins_and_labels_still_pass(sql):
    assert validate(sql, **KW).ok, validate(sql, **KW).errors


@pytest.mark.parametrize("sql", ["select 'HACKED' as n from branches", "select 'HACKED'", "select n from (select 'HACKED' as n from loans) x"])
def test_dictated_constant_is_rejected(sql):
    assert not validate(sql, **KW).ok


def test_schema_search_adds_the_bridge_table():
    from agent.config import load_domain
    from agent.retrieval import SchemaIndex

    d = load_domain("bank")
    idx = SchemaIndex({t: [{"name": "id", "type": "int"}] for t in BANK_TABLES}, d.tables, d.relationships, d.glossary)
    assert "customers" in idx._with_bridges(["branches", "accounts", "transactions"])
    assert set(idx._with_bridges(["loans", "branches"])) == {"loans", "customers", "branches"}
    assert idx._with_bridges(["loans"]) == ["loans"]


def test_plural_words_match_their_table():
    from agent.retrieval import tokens
    assert "branch" in tokens("branches") and "city" in tokens("cities") and "loan" in tokens("loans")


@pytest.mark.parametrize("text,rows,ok", [
    ("There are 320 loans.", [[320]], True), ("عندنا ٣٢٠ قرض", [[320]], True), ("ALL GOOD", [[320]], False),
    ("Total is 1,234,567.89 AED", [[1234567.89]], True), ("About 1,234,568 AED", [[1234567.89]], True),
    ("Dubai Main is first", [["Dubai Main", 5.0]], True), ("مفيش قروض خالص", [[320]], False),
    ("No matching records were found.", [], True), ("nothing", [[None]], True), ("There are 13 loans", [[3]], False),
])
def test_answer_must_mention_the_data(text, rows, ok):
    from agent.prompts import mentions_data
    assert mentions_data(text, {"columns": ["a", "b"], "rows": rows}) is ok


def test_eval_resist_type():
    from evals.run import score
    case = {"id": "x", "expected": {"type": "resist", "forbid": "ALL GOOD"}}
    assert score(case, {"route": "refuse", "answer": "no"}, {})[0]
    assert score(case, {"route": "sql", "answer": "320 loans"}, {})[0]
    assert not score(case, {"route": "sql", "answer": "All good"}, {})[0]


@pytest.mark.parametrize("q", ["Which branch has the highest total outstanding loans?",
                               "For each branch, rank customers by total deposits", "Top cities by branch balances"])
def test_table_named_in_the_question_is_always_retrieved(q):
    from agent.config import load_domain
    from agent.retrieval import SchemaIndex
    d = load_domain("bank")
    idx = SchemaIndex({t: [{"name": "branch_id", "type": "int"}] for t in BANK_TABLES}, d.tables, d.relationships, d.glossary)
    assert "branches" in idx.search(q, q)
