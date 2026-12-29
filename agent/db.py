"""Database access. Two separate connections with two separate roles:
  * agent_ro    — runs LLM-generated SQL: read-only transaction, statement timeout, masked views only.
  * audit_writer — used ONLY by audit() below, never with LLM-generated SQL.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

import psycopg
from psycopg import sql as pgsql

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def _norm(v):
    if isinstance(v, Decimal):
        return round(float(v), 2)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def introspect(dsn: str, schema: str, skip_value_cols: set[str], max_value_len: int | None = None) -> dict[str, list[dict]]:
    """{table: [{name, type, values?}]} for every relation in `schema` the role can see.
    Low-cardinality text columns get their distinct values (helps the model write WHERE status='dormant')."""
    if not _IDENT.match(schema):
        raise ValueError("bad schema name")
    out: dict[str, list[dict]] = {}
    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.read_only = True
        rows = conn.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = %s ORDER BY table_name, ordinal_position", (schema,)).fetchall()
        for t, c, typ in rows:
            out.setdefault(t, []).append({"name": c, "type": typ})
        for t, cols in out.items():
            for col in cols:
                if col["type"] not in ("text", "character", "character varying") or col["name"] in skip_value_cols:
                    continue
                q = pgsql.SQL("SELECT DISTINCT {c} FROM {s}.{t} WHERE {c} IS NOT NULL LIMIT 13").format(
                    c=pgsql.Identifier(col["name"]), s=pgsql.Identifier(schema), t=pgsql.Identifier(t))
                vals = [r[0] for r in conn.execute(q).fetchall()]
                if len(vals) <= 12 and not (max_value_len and any(len(str(v)) > max_value_len for v in vals)):
                    col["values"] = sorted(map(str, vals))
    return out


def execute(dsn: str, sql: str, max_rows: int, timeout_ms: int = 5000) -> dict:
    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.read_only = True                      # BEGIN READ ONLY — writes fail at the DB
        with conn.cursor() as cur:
            cur.execute(pgsql.SQL("SET LOCAL statement_timeout = {}").format(pgsql.Literal(timeout_ms)))
            cur.execute(sql)
            cols = [d.name for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows + 1)
        conn.rollback()
    truncated = len(rows) > max_rows
    rows = [[_norm(v) for v in r] for r in rows[:max_rows]]
    return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}


def audit(dsn: str, *, user_id: str, question: str, route: str, sql_text: str | None,
          row_count: int | None, refused: bool, refuse_reason: str | None, sources: list[str] | None) -> int:
    with psycopg.connect(dsn, autocommit=True) as conn:
        return conn.execute(
            "INSERT INTO audit.audit_log (user_id, question, route, sql_text, row_count, refused, refuse_reason, sources) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING log_id",
            (user_id, question, route, sql_text, row_count, refused, refuse_reason, sources or None),
        ).fetchone()[0]
