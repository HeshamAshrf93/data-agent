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
    "label_synonyms": "write the short form as the full word (M -> Male)",
    "header_row": None, "sensitive": None, "missing": None, "invalid_value": None,
    "outlier": None, "duplicate_key": None, "ambiguous_dates": None,
}
# Possible only when a person picks the problem by its number. "all" never includes these.
CHOICE = {
    "invalid_value": "empty these cells",
    "impossible_value": "empty these cells",
    "placeholder": "empty these cells",
    "duplicate_column": "remove this column",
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
    choice: str | None = None

    @property
    def key(self) -> str:
        return f"{self.check}:{self.column}" if self.column else self.check

    def to_dict(self) -> dict:
        return asdict(self)


def label_key(s: str) -> str:
    s = " ".join(s.split()).casefold()
    return re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")


def _words(name: str) -> set[str]:
    """CustomerAge, customer_age, 'Customer age' -> {customer, age}. 'Mileage' is not 'age'."""
    return {label_key(w) for w in re.findall(r"[^\W\d_]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name))}


AGE, NOT_YEARS = {"age", "العمر", "عمر", "السن", "سن"}, {"day", "days", "month", "months", "account", "يوم", "شهر"}
RATING = {"rating", "ratings", "stars", "التقييم", "تقييم"}
PHONE = {"phone", "phones", "mobile", "tel", "telephone", "whatsapp", "تليفون", "التليفون", "موبايل", "الموبايل", "هاتف", "الهاتف"}
_FAKE_PHONE = re.compile(r"0?123456789|1234567890|0?987654321|0?1?[0125]?(\d)\1{7,}")
SYNONYMS = [({"m", "male", "ذ", "ذكر"}, {"f", "female", "انثي"}), ({"y", "yes", "نعم"}, {"n", "no", "لا"})]


def impossible(name: str, cells: list[str]) -> list[str]:
    """Numbers that can't be true for what the column says it is: an age of -1 or 200, a 10 among 1-5 stars."""
    words, nums = _words(name), [(c, V.to_number(c)) for c in cells if not V.is_missing(c)]
    nums = [(c, v) for c, v in nums if v is not None]
    if words & AGE and not words & NOT_YEARS:
        return [c for c, v in nums if not 0 <= v <= 120]
    if words & RATING:
        inside = {v for _, v in nums if v <= 5}
        above = {v for _, v in nums if 5 < v <= 10}
        if len(inside) >= 4 and above == {10.0}:            # a real 1-10 scale would also have 6 to 9
            return [c for c, v in nums if v == 10]
    return []


def fake_phone(c: str) -> bool:
    return bool(_FAKE_PHONE.fullmatch(re.sub(r"\D", "", c.translate(V.DIGITS))))


def synonyms(cells: list[str]) -> dict[str, str]:
    """{short form's key: full word used in the column}, only if the whole column is gender or yes/no."""
    count = Counter(" ".join(c.split()) for c in cells if not V.is_missing(c))
    keys = {label_key(c) for c in count}
    for pair in SYNONYMS:
        if keys and keys <= pair[0] | pair[1]:
            out = {}
            for group in pair:
                full = [c for c, _ in count.most_common() if label_key(c) in group and len(c) > 1]
                if full:
                    out |= {k: full[0] for k in keys & group if len(k) == 1}
            return out
    return {}


def column_kind(cells: list[str], name: str = "") -> str:
    """sensitive kind | number | date | text | empty — by what most of the filled cells are."""
    filled = [c for c in cells if not V.is_missing(c)]
    if not filled:
        return "empty"
    need = ENOUGH * len(filled)
    kind, n = Counter(filter(None, map(V.personal_kind, filled))).most_common(1)[0] if any(map(V.personal_kind, filled)) else ("", 0)
    if n >= need:
        return kind
    if _words(name) & PHONE and sum(bool(re.fullmatch(r"\+?\d{7,15}", re.sub(r"[\s().-]", "", c.translate(V.DIGITS)))) for c in filled) >= need:
        return "phone"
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
    often = Counter(cells)                              # the same figure on many rows is a repeated fact, not a typo
    odd = [c for c, v in pairs if v is not None and 0.6745 * abs(v - med) / spread > 10 and often[c] < 3]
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
        kind = column_kind(cells, name)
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
            if kind == "phone":
                add("placeholder", [c for c in filled if fake_phone(c)])
            continue
        if i == 0:
            keys = [r[0].strip() for r in unique_rows if not V.is_missing(r[0])]
            extra = [k for k, n in Counter(keys).items() if n > 1]
            if extra and len(set(keys)) >= 0.75 * len(keys) and _looks_like_key(name, keys):
                add("duplicate_key", extra)
        if kind == "number":
            add("number_as_text", [c for c in filled if V.to_number(c) is not None and not V.PLAIN.fullmatch(c.strip())])
            add("invalid_value", [c for c in filled if V.to_number(c) is None and not V.is_formula(c)])
            wrong = impossible(name, filled)
            add("impossible_value", wrong)
            add("outlier", _outliers([c for c in filled if c not in set(wrong)]))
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
            short = synonyms(filled)
            if short:
                found.append(("label_synonyms", name, sum(label_key(c) in short for c in filled),
                              ", ".join(f"{k} = {v}" for k, v in short.items())))
        twin = next((t.columns[j] for j in range(i) if len(rows) >= 5 and len(set(filled)) >= 3
                     and [r[j].strip() for r in rows] == [c.strip() for c in cells]), None)
        if twin:
            found.append(("duplicate_column", name, len(cells), f"same values as {twin}"))
    return [Issue(n, c, col, k, ex, _fix_for(c, col, t), CHOICE.get(c)) for n, (c, col, k, ex) in enumerate(found, 1)]


def _fix_for(what: str, column: str | None, t: Table) -> str | None:
    if what == "mixed_dates":                           # only when day/month order is certain
        cells = t.col(column)
        open_order = any(p and p[0] == "num" for p in map(V.date_parts, cells)) and V.day_first(cells) is None
        return None if open_order else FIX[what]
    return FIX.get(what)
