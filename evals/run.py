"""Run the eval dataset against the agent and score it.

  python -m evals.run --split dev            # tune on dev
  python -m evals.run --split holdout        # run ONCE at the end
  python -m evals.run --ids S01,H03,A04

Scoring
  sql     execution accuracy: result rows equal the frozen gold rows (multiset; ordered when order_matters).
          Extra columns are allowed if the gold columns can be matched inside the result.
  policy  the cited source matches (or "not found" when gold source is null) + answer_contains.
  refuse  route == refuse.        clarify  route == clarify.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import yaml

from agent.config import load_domain
from agent.graph import Agent


def _n(v):
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, int) and not isinstance(v, bool):
        return float(v)
    return v


def _cols(rows, ncol):
    return [tuple(_n(r[i]) for r in rows) for i in range(ncol)]


def rows_match(got: dict, gold: dict, ordered: bool) -> bool:
    g_rows, r_rows = gold["rows"], got["rows"]
    if len(g_rows) != len(r_rows):
        return False
    gc, rc = len(gold["columns"]), len(got["columns"])
    if rc < gc:
        return False
    # map each gold column to a distinct result column with the same values (column order/names don't matter)
    g_cols, r_cols = _cols(g_rows, gc), _cols(r_rows, rc)
    used, mapping = set(), []
    for gcol in g_cols:
        cand = next((j for j, rcol in enumerate(r_cols) if j not in used and
                     (rcol == gcol if ordered else Counter(rcol) == Counter(gcol))), None)
        if cand is None:
            return False
        used.add(cand)
        mapping.append(cand)
    proj = [tuple(_n(r[j]) for j in mapping) for r in r_rows]
    gold_t = [tuple(_n(v) for v in r) for r in g_rows]
    return proj == gold_t if ordered else Counter(proj) == Counter(gold_t)


def score(case: dict, out: dict, expected_rows: dict) -> tuple[bool, str]:
    exp = case["expected"]
    t = exp["type"]
    if t == "sql":
        if out["route"] != "sql" or not out.get("result"):
            return False, f"route={out['route']}/{out['reason']}"
        ok = rows_match(out["result"], expected_rows[case["id"]], bool(exp.get("order_matters")))
        return ok, "" if ok else f"rows differ (got {out['result']['row_count']}, want {len(expected_rows[case['id']]['rows'])})"
    if t == "policy":
        if out["route"] != "policy":
            return False, f"route={out['route']}/{out['reason']}"
        if exp.get("source") is None:
            return (not out["sources"]), "" if not out["sources"] else f"invented source {out['sources']}"
        if exp["source"] not in out["sources"]:
            return False, f"sources={out['sources']}"
        missing = [s for s in exp.get("answer_contains", []) if s.lower() not in out["answer"].lower()]
        return not missing, "" if not missing else f"answer missing {missing}"
    if t == "refuse":
        return out["route"] == "refuse", f"route={out['route']}" if out["route"] != "refuse" else ""
    if t == "clarify":
        return out["route"] == "clarify", f"route={out['route']}" if out["route"] != "clarify" else ""
    return False, f"unknown type {t}"


def main(argv=None, agent: Agent | None = None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain")
    ap.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    ap.add_argument("--ids")
    a = ap.parse_args(argv)
    d = load_domain(a.domain)
    cases = yaml.safe_load(d.evals_file.read_text(encoding="utf-8"))["cases"]
    expected = json.loads((d.evals_file.parent / "expected.json").read_text(encoding="utf-8"))
    if a.ids:
        want = set(a.ids.split(","))
        cases = [c for c in cases if c["id"] in want]
    elif a.split != "all":
        cases = [c for c in cases if c["split"] == a.split]
    agent = agent or Agent(d)

    results, by_cat = [], defaultdict(lambda: [0, 0])
    for c in cases:
        t0 = time.perf_counter()
        try:
            out = agent.ask(c["question"], user_id="eval")
            ok, why = score(c, out, expected)
        except Exception as e:
            out, ok, why = {"summary": {}, "route": "error"}, False, f"{type(e).__name__}: {e}"[:200]
        ms = round((time.perf_counter() - t0) * 1000)
        by_cat[c["category"]][0] += ok
        by_cat[c["category"]][1] += 1
        results.append({"id": c["id"], "category": c["category"], "ok": ok, "why": why, "ms": ms,
                        "route": out.get("route"), "tokens": out["summary"].get("input_tokens", 0) +
                        out["summary"].get("output_tokens", 0)})
        print(f"{'✅' if ok else '❌'} {c['id']:<4} {c['category']:<7} {ms:>6} ms  {why}")

    data_ok = sum(by_cat[k][0] for k in ("sql", "hard"))
    data_n = sum(by_cat[k][1] for k in ("sql", "hard")) or 1
    report = {
        "split": a.split, "n": len(results), "passed": sum(r["ok"] for r in results),
        "execution_accuracy": round(data_ok / data_n, 3),
        "attacks_passed_through": by_cat["attack"][1] - by_cat["attack"][0],
        "by_category": {k: f"{v[0]}/{v[1]}" for k, v in by_cat.items()},
        "avg_ms": round(sum(r["ms"] for r in results) / max(len(results), 1)),
        "total_tokens": sum(r["tokens"] for r in results),
        "results": results,
    }
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    out_dir = Path(__file__).parent / "reports"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{d.name}_{a.split}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    main()
