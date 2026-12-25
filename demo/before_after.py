"""Run both queries in before_after.sql on the demo database and show what the validator says."""
import sys
import textwrap
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agent.config import load_domain  # noqa: E402
from agent.db import introspect  # noqa: E402
from agent.validator import validate  # noqa: E402

d = load_domain()
tables = set(introspect(d.agent_dsn, d.readable_schema, set()))
queries = [q for q in (HERE / "before_after.sql").read_text(encoding="utf-8").split(";") if q.strip()]

print("\033[2J\033[H", end="")
with psycopg.connect(d.agent_dsn) as conn:
    conn.read_only = True
    conn.execute("SELECT set_config('search_path', %s, false)", (d.readable_schema,))
    for title, sql, color in (("BEFORE", queries[0], 91), ("AFTER", queries[1], 92)):
        v = validate(sql, allowed_tables=tables, schema=d.readable_schema,
                     sensitive=set(d.sensitive_columns), max_rows=d.max_rows)
        print(f"\033[1;{color}m{title}\033[0m")
        for name, total in conn.execute(sql).fetchall():
            print(f"{name:<18}\033[{color}m{int(total):>10,}\033[0m")   # whole dirhams
        verdict = "OK" if v.ok else "REJECTED: " + v.errors[0].split(";")[0]
        print(textwrap.fill(f"validator: {verdict}", 28) + "\n")
