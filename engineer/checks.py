"""Data-quality checks. Read-only: they describe problems and never change the table."""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from . import values as V
from .load import Table

# What approving each problem does. None = a person has to decide; it is never automatic.
FIX = {
    "duplicate_rows": "remove the repeated copies, keep the first",
    "whitespace": "trim extra spaces",
    "label_variants": "use the most common spelling",
    "number_as_text": "turn into plain numbers",
    "mixed_dates": "write all dates as YYYY-MM-DD",
    "empty_column": "remove the column",
    "formula": "store as plain text (adds a leading ')",
    "header_row": None, "sensitive": None, "missing": None, "invalid_value": None,
    "outlier": None, "duplicate_key": None, "ambiguous_dates": None,
}
ENOUGH = 0.7                                            # share of cells that must fit a type to call the column that type


@dataclass
class Issue:
    id: int
    check: str
    column: str | None
    count: int
    example: str
    fix: str | None

    @property
    def key(self) -> str:
        return f"{self.check}:{self.column}" if self.column else self.check

    def to_dict(self) -> dict:
        return asdict(self)


def label_key(s: str) -> str:
    s = " ".join(s.split()).casefold()
    return re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")


def column_kind(cells: list[str]) -> str:
    """sensitive kind | number | date | text | empty — by what most of the filled cells are."""
    filled = [c for c in cells if not V.is_missing(c)]
    if not filled:
        return "empty"
    need = ENOUGH * len(filled)
    kind, n = Counter(filter(None, map(V.personal_kind, filled))).most_common(1)[0] if any(map(V.personal_kind, filled)) else ("", 0)
    if n >= need:
        return kind
    if sum(V.date_parts(c) is not None for c in filled) >= need:
        return "date"
    if sum(V.to_number(c) is not None for c in filled) >= need:
        return "number"
    return "text"


def _looks_like_key(name: str, cells: list[str]) -> bool:
    if re.search(r"(^|[_\s])(id|code|no|number|key|sku)$|^(كود|رقم)", name, re.I):
        return True
    return all(re.fullmatch(r"[A-Za-z]{1,5}-?\d+", c.strip()) for c in cells)


def _outliers(cells: list[str]) -> list[str]:
    pairs = [(c, V.to_number(c)) for c in cells]
    nums = [v for _, v in pairs if v is not None]
    if len(nums) < 8:
        return []
    med = statistics.median(nums)
    spread = max(statistics.median(abs(v - med) for v in nums), 0.05 * abs(med), 1e-9)
    odd = [c for c, v in pairs if v is not None and 0.6745 * abs(v - med) / spread > 10]
    return odd if len(odd) <= max(1, 0.02 * len(nums)) else []      # many "outliers" = a skewed column, not mistakes


def check(t: Table) -> list[Issue]:
    found: list[tuple[str, str | None, int, str]] = []
    if t.header_at:
        found.append(("header_row", None, t.header_at, "title rows above the header were skipped"))
    rows = [tuple(r) for r in t.rows]
    dup = len(rows) - len(set(rows))
    if dup:
        found.append(("duplicate_rows", None, dup, "identical in every column"))
    unique_rows = list(dict.fromkeys(rows))

    for i, name in enumerate(t.columns):
        cells = [r[i] for r in rows]
        filled = [c for c in cells if not V.is_missing(c)]
        kind = column_kind(cells)
        if kind == "empty":
            found.append(("empty_column", name, len(cells), "no values"))
            continue
        personal = kind not in ("number", "date", "text")

        def add(what: str, bad: list[str]):
            if bad:
                found.append((what, name, len(bad), V.mask(bad[0]) if personal else bad[0].strip()[:60]))

        if len(filled) < len(cells):
            found.append(("missing", name, len(cells) - len(filled), "empty or N/A"))
        add("formula", [c for c in filled if V.is_formula(c)])
        if personal:
            found.append(("sensitive", name, len(filled), f"{kind}: {V.mask(filled[0])}"))
            continue
        if i == 0:
            keys = [r[0].strip() for r in unique_rows if not V.is_missing(r[0])]
            extra = [k for k, n in Counter(keys).items() if n > 1]
            if extra and len(set(keys)) >= 0.75 * len(keys) and _looks_like_key(name, keys):
                add("duplicate_key", extra)
        if kind == "number":
            add("number_as_text", [c for c in filled if V.to_number(c) is not None and not V.PLAIN.fullmatch(c.strip())])
            add("invalid_value", [c for c in filled if V.to_number(c) is None and not V.is_formula(c)])
            add("outlier", _outliers(filled))
        elif kind == "date":
            parts = [(c, V.date_parts(c)) for c in filled]
            forms = Counter(p[0] for _, p in parts if p)
            if len(forms) > 1:
                rare = min(forms, key=forms.get)
                add("mixed_dates", [c for c, p in parts if p and p[0] == rare])
            if forms["num"] and V.day_first(filled) is None:
                add("ambiguous_dates", [c for c, p in parts if p and p[0] == "num"])
            add("invalid_value", [c for c, p in parts if not p and not V.is_formula(c)])
        else:
            add("whitespace", [c for c in filled if c != " ".join(c.split())])
            groups: dict[str, Counter] = defaultdict(Counter)
            for c in filled:
                groups[label_key(c)][" ".join(c.split())] += 1
            add("label_variants", [" / ".join(g) for g in groups.values() if len(g) > 1])
    return [Issue(n, c, col, k, ex, _fix_for(c, col, t)) for n, (c, col, k, ex) in enumerate(found, 1)]


def _fix_for(what: str, column: str | None, t: Table) -> str | None:
    if what == "mixed_dates":                           # only when day/month order is certain
        cells = t.col(column)
        open_order = any(p and p[0] == "num" for p in map(V.date_parts, cells)) and V.day_first(cells) is None
        return None if open_order else FIX[what]
    return FIX[what]
