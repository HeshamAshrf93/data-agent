"""python -m engineer.evals.run --split dev|holdout [--gate]   — precision/recall on planted problems."""
import argparse
import csv
import io
from pathlib import Path

import yaml

from ..checks import check
from ..fixes import apply
from ..load import load_bytes

CASES = yaml.safe_load((Path(__file__).parent / "cases.yaml").read_text(encoding="utf-8"))["cases"]


def build(case: dict) -> tuple[bytes, str]:
    if "sheets" in case:
        import openpyxl

        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, text in case["sheets"].items():
            ws = wb.create_sheet(title)
            for r in csv.reader(io.StringIO(text)):
                ws.append([c or None for c in r])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), "case.xlsx"
    text = case["file"]
    if case.get("format") == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook()
        for r in csv.reader(io.StringIO(text)):
            wb.active.append([c or None for c in r])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), "case.xlsx"
    return text.encode(case.get("encoding", "utf-8")), "case.csv"


def score(split: str) -> dict:
    planted = found = false = clean_ok = clean_n = 0
    details = []
    for c in (c for c in CASES if c["split"] == split):
        t = load_bytes(*build(c))
        issues = check(t)
        if t.sheet != c.get("sheet", t.sheet):
            issues = []                                  # the wrong sheet finds nothing
        got, want = {i.key for i in issues}, set(c["expected"])
        planted, found, false = planted + len(want), found + len(got & want), false + len(got - want)
        note = "".join([f" missed={sorted(want - got)}" if want - got else "", f" false={sorted(got - want)}" if got - want else ""])
        if "clean" in c:
            clean_n += 1
            fixed, _ = apply(t, issues, {i.id for i in issues if i.fix})
            ok = [fixed.columns, *fixed.rows] == list(csv.reader(io.StringIO(c["clean"])))
            clean_ok += ok
            note += "" if ok else f" CLEAN DIFFERS: {[fixed.columns, *fixed.rows]}"
        details.append((c["id"], note or " ok"))
    return {"recall": found / planted, "false_rate": false / max(1, found + false), "planted": planted, "found": found,
            "false": false, "clean": (clean_ok, clean_n), "details": details}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "real", "holdout"])
    ap.add_argument("--gate", action="store_true")
    a = ap.parse_args()
    s = score(a.split)
    for cid, note in s["details"]:
        print(cid + note)
    print(f"\n{a.split}: found {s['found']}/{s['planted']} = {s['recall']:.1%} (target >= 90%) | "
          f"false alarms {s['false']} = {s['false_rate']:.1%} (target <= 10%) | clean output {s['clean'][0]}/{s['clean'][1]}")
    ok = s["recall"] >= 0.9 and s["false_rate"] <= 0.1 and s["clean"][0] == s["clean"][1]
    return 0 if ok or not a.gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
