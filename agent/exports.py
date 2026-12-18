"""Export a query result to CSV / Excel / JSON (bytes, ready for a download button or an API response).

Safety:
  * every cell goes through the PII redactor again (defense in depth — views are already masked);
  * CSV/Excel formula injection: text starting with = + - @ TAB CR is prefixed with ' so Excel never runs it
    (transaction descriptions are UNTRUSTED text and may contain "=HYPERLINK(...)");
  * file names are slugged — no user text reaches the file system.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone

from .guards import redact_value

FORMATS = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
}
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(v):
    v = redact_value(v)
    if isinstance(v, str) and v.startswith(_FORMULA):
        return "'" + v
    return v


def safe_filename(stem: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem or "").strip("_")[:40] or "result"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    return f"{stem}_{ts}.{ext}"


def _rows(result: dict) -> list[list]:
    return [[safe_cell(v) for v in r] for r in result.get("rows", [])]


def to_csv(result: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([safe_cell(c) for c in result.get("columns", [])])
    w.writerows(_rows(result))
    return ("\ufeff" + buf.getvalue()).encode("utf-8")          # BOM → Excel opens Arabic correctly


def to_json(result: dict, meta: dict | None = None) -> bytes:
    cols = result.get("columns", [])
    payload = {"meta": meta or {}, "columns": cols, "rows": [dict(zip(cols, r)) for r in _rows(result)],
               "truncated": bool(result.get("truncated"))}
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def to_xlsx(result: dict, meta: dict | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    cols = [safe_cell(c) for c in result.get("columns", [])]
    ws.append(cols)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
    for r in _rows(result):
        ws.append(r)
    for i, name in enumerate(cols, 1):
        width = max([len(str(name))] + [len(str(r[i - 1])) for r in result.get("rows", [])[:200]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 60)
    ws.freeze_panes = "A2"
    if meta:
        m = wb.create_sheet("about")
        for k, v in meta.items():
            m.append([str(k), safe_cell(v if isinstance(v, (int, float)) else str(v))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export(result: dict, fmt: str, meta: dict | None = None) -> tuple[bytes, str, str]:
    """→ (data, mime, filename)."""
    fmt = fmt.lower()
    if fmt not in FORMATS:
        raise ValueError(f"unsupported format {fmt!r}; choose one of {sorted(FORMATS)}")
    data = {"csv": lambda: to_csv(result), "json": lambda: to_json(result, meta),
            "xlsx": lambda: to_xlsx(result, meta)}[fmt]()
    return data, FORMATS[fmt], safe_filename((meta or {}).get("name", "result"), fmt)
