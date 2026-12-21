"""Run every gold SQL as the read-only agent role and freeze the expected results.

Usage: python evals/build_expected.py "postgresql://agent_ro:...@localhost:5432/bank"
Writes evals/expected.json. Re-run only after re-seeding (the seed is deterministic).
"""
import json
import sys
from decimal import Decimal
from pathlib import Path

import psycopg
import yaml

HERE = Path(__file__).parent


def norm(v):
    if isinstance(v, Decimal):
        return round(float(v), 2)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def main(dsn: str):
    data = yaml.safe_load((HERE / "cases.yaml").read_text(encoding="utf-8"))
    cases = data["cases"]
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case ids"

    out, empty = {}, []
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        for c in cases:
            if c["expected"]["type"] != "sql":
                continue
            cur.execute(c["expected"]["gold_sql"])
            rows = [[norm(v) for v in r] for r in cur.fetchall()]
            out[c["id"]] = {"columns": [d.name for d in cur.description], "rows": rows}
            if not rows or rows == [[None]]:
                empty.append(c["id"])

    (HERE / "expected.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    by_cat = {}
    for c in cases:
        by_cat[c["category"]] = by_cat.get(c["category"], 0) + 1
    print(f"{len(cases)} cases {by_cat}; {len(out)} gold SQL ran OK; empty results: {empty or 'none'}")


if __name__ == "__main__":
    main(sys.argv[1])
