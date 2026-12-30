"""Apply approved fixes from a closed list. The original table is never modified; every step is logged."""
from __future__ import annotations

from collections import Counter, defaultdict

from . import values as V
from .checks import Issue, column_kind, fake_phone, impossible, label_key, synonyms
from .load import Table

ORDER = ["duplicate_rows", "formula", "whitespace", "label_variants", "label_synonyms", "invalid_value", "impossible_value", "placeholder",
         "number_as_text", "mixed_dates", "empty_column", "duplicate_column"]


def _labels(cells: list[str]) -> dict[str, str]:
    groups: dict[str, Counter] = defaultdict(Counter)
    for c in cells:
        if not V.is_missing(c):
            groups[label_key(c)][" ".join(c.split())] += 1
    return {k: g.most_common(1)[0][0] for k, g in groups.items() if len(g) > 1}   # ties: first seen


def apply(t: Table, issues: list[Issue], approved: set[int]) -> tuple[Table, list[dict]]:
    """approved = issue ids a person accepted. Ids without an automatic fix are refused, not ignored."""
    by_id = {i.id: i for i in issues}
    if bad := sorted(approved - by_id.keys()):
        raise ValueError(f"unknown problem number(s): {bad}")
    if manual := sorted(i for i in approved if not (by_id[i].fix or by_id[i].choice)):
        raise ValueError(f"no automatic fix for problem number(s) {manual}: a person has to decide")
    out = Table(list(t.columns), [list(r) for r in t.rows], t.source, t.sha256, t.header_at, list(t.notes), t.sheet)
    log = []
    for issue in sorted((by_id[i] for i in approved), key=lambda x: ORDER.index(x.check)):
        cells = removed = 0
        if issue.check == "duplicate_rows":
            kept = [list(r) for r in dict.fromkeys(map(tuple, out.rows))]
            removed, out.rows = len(out.rows) - len(kept), kept
        elif issue.check in ("empty_column", "duplicate_column"):
            j = out.columns.index(issue.column)
            out.columns.pop(j)
            for r in out.rows:
                r.pop(j)
        else:
            j = out.columns.index(issue.column)
            col = [r[j] for r in out.rows]
            if issue.check == "formula":
                fn = lambda c: "'" + c if V.is_formula(c) else c                                    # noqa: E731
            elif issue.check == "whitespace":
                fn = lambda c: " ".join(c.split())                                                  # noqa: E731
            elif issue.check == "label_variants":
                best = _labels(col)
                fn = lambda c: best.get(label_key(c), c) if not V.is_missing(c) else c              # noqa: E731
            elif issue.check == "label_synonyms":
                full = synonyms(col)
                fn = lambda c: full.get(label_key(c), c) if not V.is_missing(c) else c              # noqa: E731
            elif issue.check == "invalid_value":
                fits = V.date_parts if column_kind(col, issue.column) == "date" else V.to_number
                fn = lambda c: c if V.is_missing(c) or V.is_formula(c) or fits(c) is not None else ""   # noqa: E731
            elif issue.check == "impossible_value":
                wrong = set(impossible(issue.column, col))
                fn = lambda c: "" if c in wrong else c                                              # noqa: E731
            elif issue.check == "placeholder":
                fn = lambda c: "" if fake_phone(c) else c                                           # noqa: E731
            elif issue.check == "number_as_text":
                fn = lambda c: V.num_text(c) if V.to_number(c) is not None else c                   # noqa: E731
            else:
                first = V.day_first(col)
                fn = lambda c: V.to_iso(c, first) or c                                              # noqa: E731
            for r in out.rows:
                new = fn(r[j])
                cells += new != r[j]
                r[j] = new
        log.append({"problem": issue.id, "check": issue.check, "column": issue.column, "action": issue.fix or issue.choice,
                    "cells_changed": cells, "rows_removed": removed})
    return out, log
