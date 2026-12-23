"""Parse single cells: numbers, dates, missing markers, personal data. Pure functions, no guessing."""
from __future__ import annotations

import datetime as dt
import re

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")
MISSING = {"", "-", "--", "?", "n/a", "na", "nan", "null", "none", "nil", "unknown", "#n/a", "لا يوجد", "غير معروف"}
_CUR = re.compile(r"(?i)\b(egp|usd|eur|gbp|sar|aed|kwd|qar|bhd|omr|le|l\.e\.?)(?![a-z])|[$€£]|ج\.?\s?م\.?|جنيه|ريال|درهم|دينار")
PLAIN = re.compile(r"-?[0-9]+(\.[0-9]+)?")                # ASCII only: Arabic digits are text to other tools
_GROUPED = re.compile(r"-?\d{1,3}(,\d{3})+(\.\d+)?")
_FORMULA = re.compile(r"[=@]|\+(?![\d\s().-]+$)|-(?=[^\d\s.(-])")


def is_missing(s: str) -> bool:
    return s.strip().lower() in MISSING


def to_number(s: str) -> float | None:
    t = _CUR.sub("", s.translate(DIGITS)).strip()
    neg = t.startswith("(") and t.endswith(")")
    t = (t[1:-1] if neg else t).strip()
    if _GROUPED.fullmatch(t):
        t = t.replace(",", "")
    if not PLAIN.fullmatch(t):
        return None
    return -float(t) if neg else float(t)


def num_text(s: str) -> str:
    """Exact text of the number (no float rounding on long values)."""
    v = to_number(s)
    t = _CUR.sub("", s.translate(DIGITS)).strip().strip("()").strip().replace(",", "")
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return ("-" if v is not None and v < 0 and not t.startswith("-") else "") + t


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_ISO = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T]\d{1,2}:\d{2}.*)?")
_NUM = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?:[ T]\d{1,2}:\d{2}.*)?")
_TXT = re.compile(r"(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ ,-]+(\d{4})")


def date_parts(s: str) -> tuple[str, tuple[int, int, int]] | None:
    """('iso'|'text', (y, m, d)) or ('num', (first, second, y)) when day/month order is still open."""
    t = s.strip().translate(DIGITS)
    if m := _ISO.fullmatch(t):
        p = tuple(map(int, m.groups()))
        return ("iso", p) if make_date(*p) else None
    if m := _TXT.fullmatch(t):
        mon = _MONTHS.get(m[2].lower())
        return ("text", (int(m[3]), mon, int(m[1]))) if mon and make_date(int(m[3]), mon, int(m[1])) else None
    if m := _NUM.fullmatch(t):
        a, b, y = map(int, m.groups())
        return ("num", (a, b, y)) if make_date(y, b, a) or make_date(y, a, b) else None
    return None


def make_date(y: int, m: int, d: int) -> dt.date | None:
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def day_first(values: list[str]) -> bool | None:
    """True/False when the column itself proves the order (a part above 12), None when it doesn't."""
    nums = [p[1] for p in map(date_parts, values) if p and p[0] == "num"]
    first, second = any(a > 12 for a, _, _ in nums), any(b > 12 for _, b, _ in nums)
    return None if first == second else first


def to_iso(s: str, dayfirst: bool | None) -> str | None:
    p = date_parts(s)
    if not p:
        return None
    if p[0] == "num":
        if dayfirst is None:
            return None
        a, b, y = p[1]
        d = make_date(y, b, a) if dayfirst else make_date(y, a, b)
        return d.isoformat() if d else None
    return make_date(*p[1]).isoformat()


def is_formula(s: str) -> bool:
    return bool(_FORMULA.match(s.lstrip()))


def _luhn(digits: str) -> bool:
    n = [int(c) for c in reversed(digits)]
    return (sum(n[::2]) + sum(sum(divmod(2 * x, 10)) for x in n[1::2])) % 10 == 0


def personal_kind(s: str) -> str | None:
    t = s.strip().translate(DIGITS)
    if re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", t):
        return "email"
    c = re.sub(r"[\s().-]", "", t)
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", c):
        return "iban"
    if re.fullmatch(r"(\+|00)\d{10,14}|0?1[0125]\d{8}|05\d{8}", c):
        return "phone"
    if re.fullmatch(r"[23]\d{13}", c) and make_date(1700 + 100 * int(c[0]) + int(c[1:3]), int(c[3:5]), int(c[5:7])):
        return "national_id"
    if re.fullmatch(r"784\d{12}", c):
        return "national_id"
    if re.fullmatch(r"\d{13,19}", c) and _luhn(c):
        return "card"
    return None


def mask(s: str) -> str:
    s = s.strip()
    return "****" + s[-3:] if len(s) > 6 else "****"
