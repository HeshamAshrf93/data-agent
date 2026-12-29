"""Deterministic SQL validator — the main safety gate between the LLM and the database.
The DB role is read-only too (defence in depth); this layer gives clear errors the model can fix."""
from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

BLOCKED_FUNCS = {
    "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "lo_import", "lo_export",
    "dblink", "dblink_exec", "set_config", "current_setting", "pg_terminate_backend", "pg_cancel_backend",
    "query_to_xml", "query_to_json", "pg_advisory_lock", "version", "inet_server_addr",
}
WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Merge,
               exp.TruncateTable, exp.Command, exp.Grant, exp.Into, exp.Copy, exp.Set, exp.Transaction,
               exp.Commit, exp.Rollback, exp.Use, exp.Pragma, exp.LoadData)


@dataclass
class Verdict:
    ok: bool
    sql: str = ""
    errors: list[str] = field(default_factory=list)


def _unlinked_joins(tree: exp.Expression, cte_names: set[str]) -> list[str]:
    """A base table joined with no condition linking it to another table multiplies every row: wrong totals."""
    errors = []
    for sel in tree.find_all(exp.Select):
        for j in sel.args.get("joins") or []:
            t = j.this
            if not isinstance(t, exp.Table) or t.name.lower() in cte_names:
                continue                                   # subqueries/CTEs may be one-row totals
            if j.args.get("using") or j.args.get("method") == "NATURAL":
                continue
            cond = j.args.get("on") or sel.args.get("where")   # comma joins put the link in WHERE
            quals = [{c.table.lower() for c in cmp.find_all(exp.Column)} for cmp in cond.find_all(exp.Predicate)] if cond else []
            alias = t.alias_or_name.lower()
            if not any("" in q or (alias in q and len(q) > 1) for q in quals):
                errors.append(f"table '{t.name}' is joined without a condition linking it to the others; "
                              "join it through its key (see JOINS)")
    return errors


def _dictated_constants(tree: exp.Expression) -> list[str]:
    """SELECT 'some text' FROM t reads no data: the value came from the prompt, not from the database."""
    for sel in tree.find_all(exp.Select):
        if sel.find_ancestor(exp.Exists):
            continue
        cols = [e.unalias() for e in sel.expressions]
        if any(isinstance(c, exp.Literal) and c.is_string for c in cols) and not any(
                e.find(exp.Column, exp.Star, exp.AggFunc, exp.Subquery) for e in sel.expressions):
            return ["the query returns fixed text instead of data; select real columns or aggregates"]
    return []


def columns_used(sql: str, names) -> list[str]:
    """Which of `names` the query reads. SELECT * reads them all."""
    if not names:
        return []
    tree = sqlglot.parse_one(sql, read="postgres")
    star = any(not isinstance(s.parent, exp.Count) for s in tree.find_all(exp.Star))
    seen = {c.name.lower() for c in tree.find_all(exp.Column)}
    return [n for n in names if star or n in seen]


def validate(sql: str, *, allowed_tables: set[str], schema: str, sensitive: set[str], max_rows: int) -> Verdict:
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        return Verdict(False, errors=["empty SQL"])
    try:
        stmts = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        return Verdict(False, errors=[f"SQL does not parse: {str(e).splitlines()[0][:200]}"])
    if len(stmts) != 1:
        return Verdict(False, errors=["exactly one statement is allowed"])
    tree = stmts[0]
    errors: list[str] = []

    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        errors.append(f"only SELECT queries are allowed (got {type(tree).__name__})")
    for node in tree.walk():
        if isinstance(node, WRITE_NODES):
            errors.append(f"forbidden operation: {type(node).__name__}")
        if isinstance(node, exp.Lock):
            errors.append("row locking (FOR UPDATE/SHARE) is not allowed")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        db = (t.db or "").lower()
        if db and db != schema:
            errors.append(f"schema '{db}' is not accessible; use the {schema} views only")
        elif not db and name in cte_names:
            continue
        elif not name:
            errors.append("table functions are not allowed in FROM")
        elif name not in allowed_tables:
            errors.append(f"unknown or forbidden table '{name}'")

    for f in tree.find_all(exp.Func):
        fname = (f.sql_name() if not isinstance(f, exp.Anonymous) else f.name).lower()
        if fname in BLOCKED_FUNCS or fname.startswith("pg_") or fname.startswith("lo_"):
            errors.append(f"function '{fname}' is not allowed")

    for c in tree.find_all(exp.Column):
        if c.name.lower() in sensitive:
            errors.append(f"column '{c.name}' is sensitive and cannot be selected")

    errors += _unlinked_joins(tree, cte_names) + _dictated_constants(tree)

    if errors:
        return Verdict(False, errors=sorted(set(errors)))

    # Enforce a row cap on the outermost query.
    limit = tree.args.get("limit")
    lim_val = None
    if limit is not None and isinstance(limit.expression, exp.Literal) and limit.expression.is_int:
        lim_val = int(limit.expression.this)
    if lim_val is None or lim_val > max_rows:
        tree = tree.limit(max_rows) if isinstance(tree, exp.Select) else exp.select("*").from_(
            tree.subquery("q")).limit(max_rows)
    return Verdict(True, sql=tree.sql(dialect="postgres"))
