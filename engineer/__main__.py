"""CLI:
  python -m engineer check sales.xlsx
  python -m engineer clean sales.xlsx --approve all          # every safe fix
  python -m engineer clean sales.xlsx --approve 1,3 --out out
  python -m engineer load sales.xlsx --approve all           # clean copy -> its own schema, prints an id
  python -m engineer ask up_1a2b... "Total sales by branch"
  python -m engineer uploads | drop up_1a2b... | purge       # list, delete one, delete the expired ones
The original file is never changed. Results: <name>_clean.csv and <name>_changes.json."""
import argparse
import csv
import json
import sys
from pathlib import Path

from .checks import check
from .fixes import apply
from .load import LoadError, load


def _uploads(a) -> int:
    from .loader import UploadError, domain_for, drop, purge, uploads

    try:
        if a.cmd == "ask":
            from agent.__main__ import show
            from agent.graph import Agent

            show(Agent(domain_for(a.id)).ask(a.question, "cli"), False)
        elif a.cmd == "drop":
            drop(a.id)
            print(f"dropped {a.id}")
        elif a.cmd == "purge":
            print(f"{purge()} expired table(s) removed")
        else:
            for i, m in uploads().items():
                print(f"{i}  {m['table']}  {m['rows']} rows  until {m['expires']}")
    except UploadError as e:
        print(e, file=sys.stderr)
        return 2
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engineer", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "clean", "load"):
        p = sub.add_parser(name)
        p.add_argument("file", type=Path)
        p.add_argument("--sheet", help="Excel sheet to read (default: the one with the most data)")
        if name != "check":
            p.add_argument("--approve", required=True, help="'all' safe fixes, 'none', problem numbers like 1,3, or all,5 to add a decision of yours")
        if name == "clean":
            p.add_argument("--out", type=Path, default=Path("out"))
    p = sub.add_parser("ask")
    p.add_argument("id")
    p.add_argument("question")
    sub.add_parser("drop").add_argument("id")
    sub.add_parser("uploads")
    sub.add_parser("purge")
    a = ap.parse_args(argv)
    if a.cmd in ("ask", "drop", "uploads", "purge"):
        return _uploads(a)
    try:
        t = load(a.file, a.sheet)
    except (LoadError, OSError) as e:
        print(f"Can't read the file: {e}", file=sys.stderr)
        return 2
    issues = check(t)
    print(f"{t.source}: {len(t.rows)} rows, {len(t.columns)} columns" + "".join(f"\n  note: {n}" for n in t.notes))
    for i in issues:
        print(f"  {i.id:>2}. {i.check:<16} {i.column or '(table)':<18} {i.count:>5}  e.g. {i.example}\n"
              f"      fix: {i.fix or (f'your decision: approve {i.id} to {i.choice}' if i.choice else 'done while reading' if i.check == 'header_row' else 'your decision')}")
    if not issues:
        print("  no problems found")
    if a.cmd == "check":
        return 0
    try:
        picked = a.approve.split(",")
        ids = {i.id for i in issues if i.fix} if "all" in picked else set()
        ids |= {int(x) for x in picked if x not in ("all", "none")}
        clean, log = apply(t, issues, ids)
    except ValueError as e:
        print(f"Nothing was changed: {e}", file=sys.stderr)
        return 2
    if a.cmd == "load":
        from .loader import UploadError, load_table

        try:
            up = load_table(clean)
        except UploadError as e:
            print(f"Not loaded: {e}", file=sys.stderr)
            return 2
        print(f"\n{len(log)} fix(es) applied, {up['rows']} rows loaded into table {up['table']} until {up['expires']}")
        for c, typ in up["columns"].items():
            print(f"  {c} {typ}" + "".join(f"\n      note: {n}" for n in up["notes"].get(c, [])))
        print(f"\nid: {up['id']}\nask: python -m engineer ask {up['id']} \"your question\"")
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    data, changes = a.out / f"{a.file.stem}_clean.csv", a.out / f"{a.file.stem}_changes.json"
    with data.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([clean.columns, *clean.rows])
    changes.write_text(json.dumps({
        "source": t.source, "sha256": t.sha256, "rows_before": len(t.rows), "rows_after": len(clean.rows), "steps": log,
        "left_for_you": [i.to_dict() for i in issues if i.id not in ids]}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{len(log)} fix(es) applied, rows {len(t.rows)} -> {len(clean.rows)}\n  {data}\n  {changes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
