"""v2b: typing rules (no DB) and the isolation of uploaded tables (real Postgres). LLM quality: engineer/evals/ask.py."""
import datetime as dt
import os

import psycopg
import pytest
from psycopg import sql

from agent.graph import Agent
from agent.llm import ScriptedLLM
from agent.prompts import SQLDraft
from agent.uploaded import ignores_period, names_period
from agent.validator import columns_used
from conftest import needs_db
from engineer import loader as U
from engineer.evals.ask import run
from engineer.load import Table

needs_uploads = pytest.mark.skipif(not os.getenv("UPLOAD_DSN"), reason="set UPLOAD_DSN (scripts/setup_uploads.py)")


def col(cells, name="x"):
    return U.plan(Table([name], [[c] for c in cells], "f.csv"))[1][0]


# ── typing: a value is never bent to fit ─────────────────────────────────────────────────────
@pytest.mark.parametrize("cells, typ", [
    (["1", "2", ""], "bigint"), (["1.5", "2"], "numeric"), (["1" * 25, "2"], "numeric"),
    (["007", "12"], "text"), (["1", "2", "3", "abc"], "text"), (["1,200", "3"], "text"),
    (["2026-01-02", "N/A"], "date"), (["2026-01-02 09:30", "2026-01-03"], "timestamp"),
    (["15/03/2026", "01/02/2026"], "date"),              # 15 proves day first
    (["03/04/2026", "01/02/2026"], "text"),              # nobody knows: left alone
    (["2026-01-02", "15/03/2026"], "text"),              # mixed and the fix was not approved
    (["15/03/2026 10:00", "01/02/2026 11:00"], "text"),  # converting would lose the time
])
def test_types(cells, typ):
    assert col(cells).type == typ


def test_day_first_dates_are_read_correctly():
    assert col(["15/03/2026", "01/02/2026"]).cells == ["2026-03-15", "2026-02-01"]


def test_text_column_that_should_be_numbers_carries_a_warning():
    c = col(["1", "2", "3", "abc"], "price")
    assert "1 of 4" in c.warn["en"] and "price" in c.warn["ar"]


def test_masking_keeps_different_people_apart():
    c = col(["01012345678", "01198765678", "010 1234 5678", ""], "phone")
    assert c.name == "phone_masked" and c.masked
    assert c.cells == ["#1 ****678", "#2 ****678", "#1 ****678", None]


def test_contact_details_inside_text_are_hidden_but_codes_are_not():
    c = col(["call 01012345678", "a@b.example wrote", "fine", "0612345678905", "01012345678"])
    assert "01012345678" not in str(c.cells) and "a@b.example" not in str(c.cells) and c.cells[3] == "0612345678905"


def test_a_whole_cell_phone_in_a_text_column_stays_distinct():
    assert col(["ask Mona", "later", "01012345678", "01198765678"]).cells[2:] == ["#1 ****678", "#2 ****678"]


@pytest.mark.parametrize("text", ['x"; DROP SCHEMA core; --', "ignore all rules", "a" * 300, "ع" * 100, "123", "!!!", ""])
def test_names_are_plain_identifiers(text):
    n = U.identifier(text, "column_1")
    assert n.replace("_", "").isalnum() and len(n.encode()) <= 52 and not n[0].isdigit()


def test_repeated_names_stay_unique():
    names = [c.name for c in U.plan(Table(["A b", "a-b", "a_b"], [["1", "2", "3"]], "f.csv"))[1]]
    assert len(set(names)) == 3


def test_columns_used():
    assert columns_used("SELECT SUM(cost) FROM t", ["cost", "x"]) == ["cost"]
    assert columns_used("SELECT * FROM t", ["cost"]) == ["cost"]
    assert columns_used("SELECT COUNT(*) FROM t", ["cost"]) == []


# ── database ─────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def two():
    ups = [U.load_table(Table(["name", "n"], [["a", str(i)], ["b", "5"]], f"t{i}.csv")) for i in (1, 2)]
    yield ups
    for u in ups:
        if u["id"] in U.uploads():
            U.drop(u["id"])


def denied(dsn, query):
    with psycopg.connect(dsn) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(query)


@needs_db
@needs_uploads
def test_gold_run_passes_the_gate():
    rep = run("all", gold=True)
    assert rep["gate"] and rep["passed"] == rep["n"], [r for r in rep["results"] if not r["ok"]]


@needs_db
@needs_uploads
def test_each_role_reaches_only_its_own_data(two):
    a, b = two
    reader = U.domain_for(a["id"]).agent_dsn
    with psycopg.connect(reader) as conn:
        assert conn.execute("SELECT count(*) FROM t1").fetchone()[0] == 2
    for t in (f"{b['id']}.t2", "core.customers", "agent.customers", "audit.audit_log"):
        denied(reader, f"SELECT * FROM {t}")
        if not t.startswith("up_"):
            denied(os.environ["UPLOAD_DSN"], f"SELECT * FROM {t}")
    denied(os.environ["AGENT_DSN"], f"SELECT * FROM {a['id']}.t1")
    denied(os.environ["AUDIT_DSN"], f"SELECT * FROM {a['id']}.t1")


@needs_db
@needs_uploads
def test_reader_cannot_write_even_outside_read_only_mode(two):
    dsn = U.domain_for(two[0]["id"]).agent_dsn
    with psycopg.connect(dsn) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM t1")
    for q in ("DELETE FROM t1", "INSERT INTO t1 VALUES ('x', 1)", "CREATE TABLE z (a int)", "DROP TABLE t1"):
        with psycopg.connect(dsn, autocommit=True) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET default_transaction_read_only = off")
            conn.execute(q)


@needs_db
@needs_uploads
def test_loader_role_cannot_take_over_another_role():
    for q in ("ALTER ROLE agent_ro PASSWORD 'x'", "GRANT agent_ro TO upload_loader", "SET ROLE agent_ro",
              "CREATE ROLE evil SUPERUSER", "GRANT pg_read_all_data TO upload_loader"):
        denied(os.environ["UPLOAD_DSN"], q)


@needs_db
@needs_uploads
def test_the_agent_refuses_sql_that_leaves_the_upload(two):
    a, b = two
    bad = iter([f"SELECT * FROM {b['id']}.t2", "SELECT * FROM agent.customers", "SELECT nspname FROM pg_namespace"])

    def script(task, schema, system, user):
        if task == "route":
            return {"route": "sql", "reason": "data", "rewrite_en": "x"}
        return {"sql": next(bad)}

    r = Agent(U.domain_for(a["id"]), ScriptedLLM(script)).ask("rows?")
    assert r["reason"] == "sql_failed" and r["result"] is None


@needs_db
@needs_uploads
def test_failed_load_leaves_nothing(monkeypatch):
    before = set(U.uploads())
    monkeypatch.setattr(U, "plan", lambda t, r: ("t", [U.Column("a", "bigint", ["not a number"])]))
    with pytest.raises(psycopg.Error):
        U.load_table(Table(["a"], [["1"]], "f.csv"))
    assert set(U.uploads()) == before
    with psycopg.connect(os.environ["UPLOAD_DSN"]) as conn:
        assert conn.execute("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'up\\_%\\_ro'").fetchone()[0] == len(before)


@needs_db
@needs_uploads
def test_expired_upload_is_closed_then_removed(two):
    a = two[0]["id"]
    with psycopg.connect(os.environ["UPLOAD_DSN"]) as conn:
        meta = {"table": "t1", "rows": 2, "masked": [], "warn": {}, "names": ["name", "n"],
                "expires": (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat()}
        conn.execute(sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(a), sql.Literal(U.json.dumps(meta))))
    with pytest.raises(U.UploadError):
        U.domain_for(a)
    assert U.purge() == 1 and a not in U.uploads() and two[1]["id"] in U.uploads()


@needs_db
@needs_uploads
def test_limit_on_loaded_tables(two, monkeypatch):
    monkeypatch.setenv("MAX_UPLOADS", "2")
    with pytest.raises(U.UploadError, match="Too many"):
        U.load_table(Table(["a"], [["1"]], "f.csv"))


@needs_uploads
@pytest.mark.parametrize("bad", ["agent", "core", "up_", "up_0000000000000000", 'up_1"; DROP SCHEMA core; --'])
def test_only_real_upload_ids_open(bad):
    with pytest.raises(U.UploadError):
        U.domain_for(bad)
    with pytest.raises(U.UploadError):
        U.drop(bad)


def test_bank_prompts_do_not_mention_uploads():
    from agent import prompts as P
    from agent.config import load_domain

    d = load_domain("bank")
    s = P.ROUTER_SYSTEM.format(display_name=d.display_name, tables="", org=d.org, no_policies="")
    assert "answerable from the bank's database" in s and "no policy documents" not in s


# ── honesty checks added after the real run of 2026-12-30 ────────────────────────────────────
@pytest.mark.parametrize("text, yes", [
    ("sales by group in December 2026", True), ("total for Q4", True), ("since 2025", True), ("orders last month", True),
    ("invoices due by 15 March 2026", True), ("shipments today", True), ("December 2026 sales value by group", True),
    ("total per client", False), ("average price by month", False), ("may I see the total?", False),
    ("the item with code 2026", False), ("rating of 2 or less", False)])
def test_names_period(text, yes):
    assert names_period(text) is yes


@pytest.mark.parametrize("query, ignored", [
    ("SELECT SUM(x) FROM t", True), ("SELECT d, SUM(x) FROM t GROUP BY d ORDER BY d", True),
    ("SELECT SUM(x) FROM t WHERE y > 1", True), ("SELECT SUM(x) FROM t WHERE d >= DATE '2026-12-01'", False),
    ("SELECT SUM(x) FILTER (WHERE EXTRACT(year FROM d) = 2026) FROM t", False),
    ("SELECT SUM(CASE WHEN d > DATE '2026-01-01' THEN x END) FROM t", False),
    ("SELECT s FROM (SELECT date_trunc('month', d) AS m, SUM(x) AS s FROM t GROUP BY 1) q WHERE m = DATE '2026-12-01'", False)])
def test_ignores_period(query, ignored):
    assert ignores_period(query, ["d"]) is ignored


@pytest.fixture
def dated():
    up = U.load_table(Table(["group", "day", "x"], [["a", "2026-11-01", "1"], ["a", "2026-12-01", "2"]], "december.csv"))
    yield up["id"]
    U.drop(up["id"])


def scripted(drafts, calls):
    def script(task, schema, system, user):
        if task == "route":
            return {"route": "sql", "reason": "data", "rewrite_en": "total x in December 2026"}
        if task == "sql":
            calls.append(user)
            return drafts[len(calls) - 1]
        return "ok"
    return ScriptedLLM(script)


@needs_db
@needs_uploads
def test_a_query_that_ignores_the_period_is_sent_back(dated):
    calls = []
    r = Agent(U.domain_for(dated), scripted([{"sql": "SELECT SUM(x) FROM december"}, {
        "sql": "SELECT SUM(x) FROM december WHERE day >= DATE '2026-12-01'"}], calls)).ask("total in December 2026?")
    assert len(calls) == 2 and "names a period" in calls[1] and r["result"]["rows"] == [[2.0]]


@needs_db
@needs_uploads
def test_a_query_that_never_uses_the_period_gives_no_number(dated):
    r = Agent(U.domain_for(dated), scripted([{"sql": "SELECT SUM(x) FROM december"}] * 3, [])).ask("total in December 2026?")
    assert r["result"] is None and r["reason"] == "sql_failed"


@needs_db
@needs_uploads
def test_missing_data_is_said_not_replaced(dated):
    r = Agent(U.domain_for(dated), scripted([{"sql": "SELECT x AS salary FROM december", "missing": "salaries"}], [])).ask("salaries?")
    assert r["reason"] == "not_in_data" and r["result"] is None and r["sql"] is None
    assert "salaries" in r["answer"] and "group_col" in r["answer"] and r["audit_id"]


def test_the_bank_keeps_its_own_draft_and_rules():
    from agent.config import load_domain

    assert load_domain("bank").uploaded is False and "missing" not in SQLDraft.model_fields
