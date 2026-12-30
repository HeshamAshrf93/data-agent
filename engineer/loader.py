"""Put a cleaned table in its own Postgres schema, readable by its own read-only role, so the v1 agent can query it.

One upload = one schema `up_<id>` + one role `up_<id>_ro`, removed together when they expire.
  * UPLOAD_DSN is the loader role: it can create upload schemas and roles, and has no access to core, agent or audit.
  * Questions never run on the loader's connection. They use the upload's own role, which can read that one schema only.
  * A reader password is derived from the loader's password and the upload id, so it is never stored.
A value is stored as it is in the cleaned file, except: empty/N-A cells become NULL and personal data is masked.
A column gets a number or date type only when every value fits. Otherwise it stays text and a note says why.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from agent.config import ROOT, Domain
from agent.guards import redact

from . import values as V
from .checks import column_kind, impossible
from .load import Table

UPLOAD_ID = re.compile(r"up_[0-9a-f]{16}")
MAX_TTL_HOURS = 168
SHOWN_VALUE = 40                                        # longer cell values are not listed for the model
_NOT_CARD = ("email", "phone", "iban", "national_id")


class UploadError(ValueError):
    """The upload can't be loaded or opened; the message is meant for the user."""


@dataclass
class Column:
    name: str
    type: str
    cells: list = field(repr=False, default_factory=list)
    masked: bool = False
    notes: list[str] = field(default_factory=list)      # what was hidden, emptied or left as text
    warn: dict = field(default_factory=dict)            # {en, ar}: repeated under every answer that uses the column


def _dsn() -> str:
    dsn = os.getenv("UPLOAD_DSN", "")
    if not dsn:
        raise UploadError("UPLOAD_DSN is not set. Run: python scripts/setup_uploads.py")
    return dsn


def _limit(var: str, default: int, top: int) -> int:
    try:
        return min(max(1, int(os.getenv(var, ""))), top)
    except ValueError:
        return default


# ── names and types ──────────────────────────────────────────────────────────────────────────
def identifier(text: str, fallback: str, reserved: set[str] = frozenset()) -> str:
    """Any text -> a plain identifier (letters, digits, _). Punctuation can't survive, so neither can SQL."""
    name = re.sub(r"\W+", "_", text.lower()).strip("_") or fallback
    if name[0].isdigit():
        name = f"c_{name}"
    while len(name.encode()) > 48:                      # Postgres cuts names at 63 bytes; leave room for suffixes
        name = name[:-1]
    name = name.rstrip("_") or fallback
    return f"{name}_col" if name in reserved else name


def _pseudonyms(cells: list[str]) -> list[str | None]:
    """01012345678 -> '#1 ****678'. The number keeps different people apart when the last digits are the same."""
    seen: dict[str, int] = {}
    out = []
    for c in cells:
        if V.is_missing(c):
            out.append(None)
            continue
        key = re.sub(r"[\s().-]", "", c.translate(V.DIGITS)).casefold()
        out.append(f"#{seen.setdefault(key, len(seen) + 1)} {V.mask(c)}")
    return out


def _hide(c: str) -> str:
    """Contact details inside free text."""
    if V.personal_kind(c) in _NOT_CARD:
        return V.mask(c)
    return redact(c) if re.search(r"[^\W\d_]", c) else c      # a bare code (barcode) is not personal data


def _warn(name: str, bad: list[str], total: int, what: str) -> dict:
    shown = _hide(bad[0]).strip()[:30]
    if what == "possible":
        return {"en": f"{len(bad)} of {total} values in {name} can't be right (for example '{shown}') and are counted in this result.",
                "ar": f"{len(bad)} من {total} قيم في {name} مستحيل تكون صح (مثال: '{shown}')، وداخلة في حساب النتيجة دي."}
    ar = {"numbers": "أرقام", "dates": "تواريخ"}[what]
    return {"en": f"{len(bad)} of {total} values in {name} are not {what} (for example '{shown}'), "
                  "so this result may leave them out.",
            "ar": f"{len(bad)} من {total} قيم في {name} مش {ar} (مثال: '{shown}')، فممكن النتيجة ماتكونش شاملاهم."}


def _typed(name: str, cells: list[str], header: str = "") -> Column:
    kind = column_kind(cells, header)
    if kind == "empty":
        return Column(name, "text", [None] * len(cells), notes=["no values"])
    if kind not in ("number", "date", "text"):
        return Column(f"{name}_masked", "text", _pseudonyms(cells), True, [f"{kind} values are masked"])
    vals = [None if V.is_missing(c) else c.strip() for c in cells]
    filled = [c for c in vals if c is not None]
    notes = [f"{n} marker(s) like N/A loaded as empty"] if (n := sum(v is None and bool(c.strip()) for v, c in zip(vals, cells))) else []
    if kind == "number":
        if any(re.fullmatch(r"-?0\d+.*", c) for c in filled):
            return Column(name, "text", vals, notes=notes + ["kept as text: codes with leading zeros"])
        bad = [c for c in filled if not V.PLAIN.fullmatch(c)]
        if not bad:
            whole = all("." not in c and len(c.lstrip("-")) <= 18 for c in filled)
            wrong = impossible(header, filled)
            return Column(name, "bigint" if whole else "numeric", vals, notes=notes, warn=_warn(name, wrong, len(filled), "possible") if wrong else {})
        return Column(name, "text", vals, notes=notes + [f"kept as text: {len(bad)} value(s) are not plain numbers"],
                      warn=_warn(name, bad, len(filled), "numbers"))
    if kind == "date":
        iso = [V.date_parts(c) for c in filled]
        bad = [c for c, p in zip(filled, iso) if not p or p[0] != "iso" or not c.isascii()]
        if not bad:
            timed = any(":" in c for c in filled)
            return Column(name, "timestamp" if timed else "date", vals, notes=notes)
        first = V.day_first(filled)                     # one format, and the values themselves prove the day/month order
        if len({p[0] for p in iso if p}) == 1 and not any(":" in c for c in filled) and all(V.to_iso(c, first) for c in filled):
            how = {True: "day/month/year", False: "month/day/year"}.get(first, "written dates")
            return Column(name, "date", [c and V.to_iso(c, first) for c in vals], notes=notes + [f"read as {how}"])
        return Column(name, "text", vals, notes=notes + [f"kept as text: {len(bad)} value(s) are not clear YYYY-MM-DD dates"],
                      warn=_warn(name, bad, len(filled), "dates"))
    whole = dict(zip(ids := [c for c in filled if V.personal_kind(c) in _NOT_CARD], _pseudonyms(ids)))
    out = [None if c is None else whole.get(c) or _hide(c).replace("\x00", "") for c in vals]
    if n := sum(a != b for a, b in zip(out, vals)):
        notes.append(f"contact details hidden in {n} cell(s)")
    return Column(name, "text", out, notes=notes)


def plan(t: Table, reserved: set[str] = frozenset()) -> tuple[str, list[Column]]:
    """Table name + typed columns. Pure: no database."""
    cols, used = [], set()
    for i, header in enumerate(t.columns):
        col = _typed(identifier(header, f"column_{i + 1}", reserved), t.col(header), header)
        base, n = col.name, 1
        while col.name in used:
            n += 1
            col.name = f"{base}_{n}"
        used.add(col.name)
        cols.append(col)
    return identifier(Path(t.source).stem, "uploaded_table", reserved), cols


# ── database ─────────────────────────────────────────────────────────────────────────────────
def _reader_dsn(dsn: str, upload_id: str) -> str:
    u = urlsplit(dsn)
    pw = hmac.new(unquote(u.password or "").encode(), upload_id.encode(), hashlib.sha256).hexdigest()
    host = f"{u.hostname}:{u.port}" if u.port else u.hostname
    return urlunsplit((u.scheme, f"{upload_id}_ro:{quote(pw)}@{host}", u.path, u.query, ""))


def _live(conn) -> dict[str, dict]:
    rows = conn.execute("SELECT nspname, obj_description(oid, 'pg_namespace') FROM pg_namespace "
                        "WHERE nspname LIKE 'up\\_%' AND nspowner = current_user::regrole").fetchall()
    return {n: json.loads(c) for n, c in rows if c and UPLOAD_ID.fullmatch(n)}


def _drop(conn, upload_id: str):
    conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(upload_id)))
    conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(f"{upload_id}_ro")))


def _expired(meta: dict) -> bool:
    return dt.datetime.fromisoformat(meta["expires"]) <= dt.datetime.now(dt.timezone.utc)


def load_table(t: Table) -> dict:
    """Create the schema, table and reader in one transaction: all of it exists or none of it does."""
    dsn = _dsn()
    if not urlsplit(dsn).password:
        raise UploadError("UPLOAD_DSN needs a password: reader passwords are derived from it.")
    purge()
    upload_id = f"up_{secrets.token_hex(8)}"
    reader = f"{upload_id}_ro"
    expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=_limit("UPLOAD_TTL_HOURS", 24, MAX_TTL_HOURS))
    S, I = sql.SQL, sql.Identifier
    with psycopg.connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('data-agent-uploads'))")
        if len(_live(conn)) >= _limit("MAX_UPLOADS", 20, 500):
            raise UploadError("Too many tables are loaded right now. Drop one or try again later.")
        reserved = {r[0] for r in conn.execute("SELECT word FROM pg_get_keywords() WHERE catcode IN ('R', 'T')")}
        table, cols = plan(t, reserved)
        meta = {"table": table, "rows": len(t.rows), "expires": expires.isoformat(timespec="seconds"),
                "masked": [c.name for c in cols if c.masked], "warn": {c.name: c.warn for c in cols if c.warn},
                "names": [c.name for c in cols]}
        conn.execute(S("CREATE SCHEMA {}").format(I(upload_id)))
        conn.execute(S("CREATE TABLE {}.{} ({})").format(I(upload_id), I(table), S(", ").join(
            S("{} {}").format(I(c.name), S(c.type)) for c in cols)))
        with conn.cursor() as cur, cur.copy(S("COPY {}.{} FROM STDIN").format(I(upload_id), I(table))) as cp:
            for row in zip(*(c.cells for c in cols)):
                cp.write_row(row)
        n = conn.execute(S("SELECT count(*) FROM {}.{}").format(I(upload_id), I(table))).fetchone()[0]
        if n != len(t.rows):
            raise UploadError(f"Loaded {n} rows instead of {len(t.rows)}; nothing was kept.")
        pw = unquote(urlsplit(_reader_dsn(dsn, upload_id)).password)
        conn.execute(S("CREATE ROLE {} LOGIN NOINHERIT CONNECTION LIMIT 5 PASSWORD {}").format(I(reader), sql.Literal(pw)))
        for k, v in (("statement_timeout", "5s"), ("default_transaction_read_only", "on"), ("search_path", upload_id)):
            conn.execute(S("ALTER ROLE {} SET {} = {}").format(I(reader), I(k), sql.Literal(v)))
        conn.execute(S("GRANT USAGE ON SCHEMA {} TO {}").format(I(upload_id), I(reader)))
        conn.execute(S("GRANT SELECT ON {}.{} TO {}").format(I(upload_id), I(table), I(reader)))
        conn.execute(S("COMMENT ON SCHEMA {} IS {}").format(I(upload_id), sql.Literal(json.dumps(meta, ensure_ascii=False))))
    return {"id": upload_id, **meta, "columns": {c.name: c.type for c in cols}, "notes": {c.name: c.notes for c in cols if c.notes}}


def uploads() -> dict[str, dict]:
    with psycopg.connect(_dsn()) as conn:
        return _live(conn)


def drop(upload_id: str):
    with psycopg.connect(_dsn()) as conn:
        if upload_id not in _live(conn):
            raise UploadError("There is no loaded table with this id.")
        _drop(conn, upload_id)


def purge() -> int:
    """Remove every expired upload."""
    with psycopg.connect(_dsn()) as conn:
        old = [i for i, m in _live(conn).items() if _expired(m)]
        for i in old:
            _drop(conn, i)
    return len(old)


def domain_for(upload_id: str) -> Domain:
    """What the v1 agent needs to answer questions about one upload, and nothing else."""
    if not UPLOAD_ID.fullmatch(upload_id):
        raise UploadError("There is no loaded table with this id.")
    meta = uploads().get(upload_id)
    if not meta or _expired(meta):
        raise UploadError("There is no loaded table with this id, or it has expired.")
    text_only = "".join(f" {c} is text: some values do not fit a number or a date." for c, w in meta["warn"].items() if " are not " in w["en"])
    masked = f" Masked: {', '.join(meta['masked'])}; each '#n' is a different person." if meta["masked"] else ""
    return Domain(
        name="upload", dir=ROOT, display_name="a company that uploaded one table", org="company",
        as_of_date=os.getenv("UPLOAD_AS_OF_DATE") or dt.date.today().isoformat(), currency="the file's own currency",
        readable_schema=upload_id, sensitive_columns=[c.removesuffix("_masked") for c in meta["masked"]],
        policies_dir=None, evals_file=ROOT / "engineer/evals/ask_cases.yaml",
        tables={meta["table"]: f"Table from the user's file, {meta['rows']} rows. Columns: {', '.join(meta['names'])}.{text_only}{masked}"},
        column_warnings=meta["warn"], uploaded=True, max_value_len=SHOWN_VALUE,
        agent_dsn=_reader_dsn(_dsn(), upload_id), audit_dsn=os.getenv("AUDIT_DSN", ""))
