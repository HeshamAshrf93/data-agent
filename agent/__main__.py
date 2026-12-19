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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--domain")
    ap.add_argument("--user", default="cli")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    from .config import load_domain
    agent = Agent(load_domain(a.domain))
    if a.question:
        show(agent.ask(" ".join(a.question), a.user), a.json)
        return
    print("Ask a question (Ctrl+C to quit)")
    for line in sys.stdin:
        if line.strip():
            show(agent.ask(line, a.user), a.json)


if __name__ == "__main__":
    main()
