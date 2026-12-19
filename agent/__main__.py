"""CLI:  python -m agent "How many dormant accounts?"   |   python -m agent   (interactive)"""
import argparse
import json
import sys

from .graph import Agent


def show(r: dict, as_json: bool):
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        return
    print(f"\n[{r['route']}/{r['reason']}]  {r['answer']}")
    if r.get("sql"):
        print(f"\nSQL:\n{r['sql']}")
        res = r["result"]
        print("\n" + " | ".join(res["columns"]))
        for row in res["rows"][:15]:
            print(" | ".join(map(str, row)))
        if res["row_count"] > 15:
            print(f"... {res['row_count']} rows")
    s = r["summary"]
    print(f"\ntrace={r['trace_id'][:8]}  {s['total_ms']} ms  llm_calls={s['llm_calls']}  "
          f"tokens={s['input_tokens']}+{s['output_tokens']}  audit_id={r['audit_id']}")


def save(r: dict, a, domain_name: str):
    """Write --export / --report files. Only file names we generate; folder must already exist."""
    from pathlib import Path
    from . import exports, reports
    out = Path(a.out).resolve()
    if (a.export or a.report) and not out.is_dir():
        sys.exit(f"--out folder does not exist: {out}")
    if a.export:
        if not r.get("result"):
            print("(no table to export for this answer)", file=sys.stderr)
        else:
            data, _, name = exports.export(r["result"], a.export, {"name": "result", "question": r["question"],
                                                                   "sql": r.get("sql") or ""})
            (out / name).write_bytes(data)
            print(f"saved {out / name}", file=sys.stderr)
    if a.report and r.get("route") in ("sql", "policy"):
        data, _, name = reports.build(r, a.report, domain_name=domain_name)
        (out / name).write_bytes(data)
        print(f"saved {out / name}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--domain")
    ap.add_argument("--user", default="cli")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--export", choices=["csv", "xlsx", "json"], help="save the result table")
    ap.add_argument("--report", choices=["pdf", "docx"], help="save a report (answer + chart + table + SQL)")
    ap.add_argument("--out", default=".", help="folder for --export / --report files (default: current folder)")
    a = ap.parse_args()
    from .config import load_domain
    agent = Agent(load_domain(a.domain))
    if a.question:
        q = " ".join(a.question)
        r = agent.ask(q, a.user)
        r["question"] = q
        show(r, a.json)
        save(r, a, agent.d.display_name)
        return
    print("Ask a question (Ctrl+C to quit)")
    for line in sys.stdin:
        if line.strip():
            show(agent.ask(line, a.user), a.json)


if __name__ == "__main__":
    main()
