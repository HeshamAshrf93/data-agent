"""CLI:
  python -m engineer check sales.xlsx
  python -m engineer clean sales.xlsx --approve all          # every safe fix
  python -m engineer clean sales.xlsx --approve 1,3 --out out
The original file is never changed. Results: <name>_clean.csv and <name>_changes.json."""
import argparse
import csv
import json
import sys
from pathlib import Path

from .checks import check
from .fixes import apply
from .load import LoadError, load


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engineer", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "clean"):
        p = sub.add_parser(name)
        p.add_argument("file", type=Path)
        if name == "clean":
            p.add_argument("--approve", required=True, help="'all' safe fixes, or problem numbers like 1,3")
            p.add_argument("--out", type=Path, default=Path("out"))
    a = ap.parse_args(argv)
    try:
        t = load(a.file)
    except (LoadError, OSError) as e:
        print(f"Can't read the file: {e}", file=sys.stderr)
        return 2
    issues = check(t)
    print(f"{t.source}: {len(t.rows)} rows, {len(t.columns)} columns" + "".join(f"\n  note: {n}" for n in t.notes))
    for i in issues:
        print(f"  {i.id:>2}. {i.check:<16} {i.column or '(table)':<18} {i.count:>5}  e.g. {i.example}\n"
              f"      fix: {i.fix or ('done while reading' if i.check == 'header_row' else 'your decision')}")
    if not issues:
        print("  no problems found")
    if a.cmd == "check":
        return 0
    try:
        ids = {i.id for i in issues if i.fix} if a.approve == "all" else {int(x) for x in a.approve.split(",")}
        clean, log = apply(t, issues, ids)
    except ValueError as e:
        print(f"Nothing was changed: {e}", file=sys.stderr)
        return 2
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
