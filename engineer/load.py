"""Read one CSV/Excel file as text cells, within limits. Nothing in the file is executed or followed."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

MAX_BYTES, MAX_UNZIPPED = 5 * 1024 * 1024, 60 * 1024 * 1024
MAX_ROWS, MAX_COLS, MAX_CELL = 50_000, 100, 5_000


class LoadError(ValueError):
    """The file can't be read safely; the message is meant for the user."""


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]
    source: str = ""
    sha256: str = ""
    header_at: int = 0                                  # rows skipped above the header
    notes: list[str] = field(default_factory=list)
    sheet: str = ""

    def col(self, name: str) -> list[str]:
        i = self.columns.index(name)
        return [r[i] for r in self.rows]


def _decode(raw: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "cp1256"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise LoadError("Unknown text encoding: save the file as CSV UTF-8 and try again.")


def _csv_rows(text: str) -> list[list[str]]:
    best, best_score = ",", (-1.0, 0)
    for d in ",;\t|":
        widths = Counter(len(r) for r, _ in zip(csv.reader(io.StringIO(text), delimiter=d), range(200)) if any(r))
        if not widths:
            continue
        width, n = widths.most_common(1)[0]
        score = (n / sum(widths.values()) if width > 1 else -1.0, width)
        if score > best_score:
            best, best_score = d, score
    out = []
    try:
        for r in csv.reader(io.StringIO(text), delimiter=best):
            out.append(r)
            if len(out) > MAX_ROWS + 20:
                raise LoadError(f"Too many rows (limit {MAX_ROWS:,}).")
    except csv.Error as e:
        raise LoadError(f"The CSV is broken near line {len(out) + 1}: {e}") from None
    return out


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(sep=" ")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _pick_sheet(wb, wanted: str | None) -> tuple[list[list[str]], str, str]:
    """The sheet the person named, or the visible one with the most table-like cells. Cover pages and notes lose."""
    names = [ws.title for ws in wb.worksheets]
    if wanted and wanted not in names:
        raise LoadError(f"There is no sheet called '{wanted}'. The sheets are: {', '.join(names)}.")
    sheets = [ws for ws in wb.worksheets if ws.title == wanted] if wanted else (
        [ws for ws in wb.worksheets if ws.sheet_state == "visible"] or wb.worksheets)
    best, best_score = None, (-1, -1)
    for ws in sheets:
        rows, table, filled = [], 0, 0
        for r in ws.iter_rows(values_only=True, max_col=MAX_COLS + 1):
            rows.append([_cell(v) for v in r])
            n = sum(bool(c.strip()) for c in rows[-1])
            filled += n
            table += n if n > 1 else 0
            if len(rows) > MAX_ROWS + 20:
                break
        if (table, filled) > best_score:
            best, best_score = (rows, ws.title), (table, filled)
    if best is None:
        raise LoadError("The Excel file has no sheets with data.")
    if len(best[0]) > MAX_ROWS + 20:
        raise LoadError(f"Too many rows (limit {MAX_ROWS:,}).")
    others = [n for n in names if n != best[1]]
    return best[0], best[1], f"read sheet '{best[1]}'; not read: {', '.join(others)}" if others else ""


def _xlsx_rows(raw: bytes, sheet: str | None) -> tuple[list[list[str]], str, str]:
    import openpyxl

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise LoadError("The Excel file is too large when unpacked.")
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except LoadError:
        raise
    except Exception:
        raise LoadError("This is not a readable .xlsx file.") from None
    return _pick_sheet(wb, sheet)


def load_bytes(raw: bytes, name: str, sheet: str | None = None) -> Table:
    if len(raw) > MAX_BYTES:
        raise LoadError(f"The file is too large (limit {MAX_BYTES // 1024 // 1024} MB).")
    title, notes, ext = "", [], Path(name).suffix.lower()
    if ext == ".xlsx":
        grid, title, note = _xlsx_rows(raw, sheet)
        notes += [note] if note else []
    elif ext in (".csv", ".tsv", ".txt"):
        text, enc = _decode(raw)
        if "\x00" in text:
            raise LoadError("This is not a text file.")
        if enc != "utf-8-sig":
            notes.append("read as Windows-1256 (Arabic)")
        grid = _csv_rows(text)
    else:
        raise LoadError("Only .csv, .tsv, .txt and .xlsx files are supported.")

    filled = [(i, r) for i, r in enumerate(grid) if any(c.strip() for c in r)]
    if len(filled) < 2:
        raise LoadError("The file has no data rows.")
    width = max(max(j for j, c in enumerate(r) if c.strip()) + 1 for _, r in filled)
    if width > MAX_COLS:
        raise LoadError(f"Too many columns (limit {MAX_COLS}).")
    # Header = the first row that is mostly filled; anything above it is a title.
    pos = next((k for k, (_, r) in enumerate(filled[:15]) if sum(bool(c.strip()) for c in r) >= max(1, 0.7 * width)), 0)
    if len(filled) - pos < 2:
        pos = 0
    names, seen = [], Counter()
    for j in range(width):
        h = " ".join((filled[pos][1][j] if j < len(filled[pos][1]) else "").split()) or f"column_{j + 1}"
        seen[h] += 1
        if seen[h] > 1:
            notes.append(f"column name '{h}' is repeated")
            h = f"{h}_{seen[h]}"
        names.append(h)
    rows = [[c[:MAX_CELL] for c in (r + [""] * width)[:width]] for _, r in filled[pos + 1:]]
    if len(rows) > MAX_ROWS:
        raise LoadError(f"Too many rows (limit {MAX_ROWS:,}).")
    blank = len(grid) - filled[pos][0] - 1 - len(rows)
    if blank > 0:
        notes.append(f"{blank} blank row(s) skipped")
    return Table(names, rows, Path(name).name, hashlib.sha256(raw).hexdigest(), pos, notes, title)


def load(path: str | Path, sheet: str | None = None) -> Table:
    p = Path(path)
    if p.stat().st_size > MAX_BYTES:                    # before reading it into memory
        raise LoadError(f"The file is too large (limit {MAX_BYTES // 1024 // 1024} MB).")
    return load_bytes(p.read_bytes(), p.name, sheet)
