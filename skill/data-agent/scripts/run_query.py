#!/usr/bin/env python3
"""Run one guarded, read-only query and write an audit record.

Usage:
  python run_query.py --question "..." --sql "SELECT ..." [--format md|csv|json] [--out FILE] [--chart FILE.png]
  python run_query.py --question "..." --refuse "reason"      # log a refusal without running SQL
  python run_query.py --schema                                 # print the readable schema

Env (or .env next to the project): AGENT_DSN (read-only role), AUDIT_DSN (optional, append-only writer),
DATA_AGENT_DOMAIN (path to domain.yaml), DATA_AGENT_USER (who is asking; default "cli").
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guard import Refused, check  # noqa: E402

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def load_domain() -> dict:
    path = os.environ.get("DATA_AGENT_DOMAIN")
    if not path:
        sys.exit("Set DATA_AGENT_DOMAIN to the path of your domain.yaml")
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg.setdefault("readable_schema", "agent")
    cfg.setdefault("sensitive_columns", [])
    cfg.setdefault("max_rows", 1000)
    return cfg


def connect(dsn_env: str):
    import psycopg
    dsn = os.environ.get(dsn_env)
    if not dsn:
        return None
    return psycopg.connect(dsn, connect_timeout=5)


def audit(question: str, route: str, sql: str | None, rows: int | None, refused: bool, reason: str | None) -> None:
    conn = connect("AUDIT_DSN")
    if conn is None:
        print("[audit] AUDIT_DSN not set — request not logged", file=sys.stderr)
        return
    with conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO audit.audit_log (user_id, question, route, sql_text, row_count, refused, refuse_reason)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (os.environ.get("DATA_AGENT_USER", "cli"), question, route, sql, rows, refused, reason),
        )


def print_schema(cfg: dict) -> None:
    conn = connect("AGENT_DSN")
    if conn is None:
        sys.exit("Set AGENT_DSN (read-only role)")
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = %s ORDER BY table_name, ordinal_position",
            (cfg["readable_schema"],),
        )
        current = None
        for table, col, dtype in cur.fetchall():
            if table != current:
                print(f"\n{cfg['readable_schema']}.{table}")
                current = table
            print(f"  - {col} ({dtype})")
    print(f"\nas_of_date: {cfg.get('as_of_date', 'today')}   currency: {cfg.get('currency', '-')}")


def render(cols: list[str], rows: list[tuple], fmt: str) -> str:
    if fmt == "json":
        return json.dumps([dict(zip(cols, r)) for r in rows], default=str, ensure_ascii=False, indent=2)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        w.writerows(rows)
        return buf.getvalue()
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows[:50]:
        lines.append("| " + " | ".join("" if v is None else str(v) for v in r) + " |")
    if len(rows) > 50:
        lines.append(f"\n… {len(rows) - 50} more rows (use --format csv --out file.csv for all)")
    return "\n".join(lines)


def chart(cols: list[str], rows: list[tuple], path: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if len(cols) < 2 or not rows:
        print("[chart] need at least 2 columns and 1 row", file=sys.stderr)
        return
    labels = [str(r[0]) for r in rows[:30]]
    values = [float(r[1] or 0) for r in rows[:30]]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.bar(labels, values, color="#3b6fb6")
    ax.set_xlabel(cols[0])
    ax.set_ylabel(cols[1])
    ax.spines[["top", "right"]].set_visible(False)
    plt.xticks(rotation=45, ha="right")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    print(f"[chart] saved {path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--question")
    ap.add_argument("--sql")
    ap.add_argument("--refuse")
    ap.add_argument("--schema", action="store_true")
    ap.add_argument("--format", choices=["md", "csv", "json"], default="md")
    ap.add_argument("--out")
    ap.add_argument("--chart")
    a = ap.parse_args()
    cfg = load_domain()

    if a.schema:
        print_schema(cfg)
        return
    if not a.question:
        sys.exit("--question is required")
    if a.refuse:
        audit(a.question, "refuse", None, None, True, a.refuse)
        print(f"REFUSED: {a.refuse}")
        return
    if not a.sql:
        sys.exit("--sql or --refuse is required")

    try:
        safe_sql = check(a.sql, cfg["readable_schema"], cfg["sensitive_columns"], cfg["max_rows"])
    except Refused as e:
        audit(a.question, "refuse", a.sql, None, True, str(e))
        print(f"REFUSED: {e}")
        sys.exit(2)

    conn = connect("AGENT_DSN")
    if conn is None:
        sys.exit("Set AGENT_DSN (read-only role)")
    with conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute(safe_sql)
        cols = [d.name for d in cur.description]
        rows = cur.fetchall()

    audit(a.question, "sql", safe_sql, len(rows), False, None)
    out = render(cols, rows, a.format)
    if a.out:
        Path(a.out).write_text(out, encoding="utf-8")
        print(f"[export] {len(rows)} rows → {a.out}")
    else:
        print(out)
    if a.chart:
        chart(cols, rows, a.chart)
    print(f"\nSQL:\n{safe_sql}")


if __name__ == "__main__":
    main()
