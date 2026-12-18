"""Dashboard data: KPI tiles + charts defined in domain.yaml (`dashboard:`).

The queries are written by a human, but they still go through the same validator and the same read-only
role as LLM-generated SQL — one path to the database, one set of rules.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from . import db
from .config import Domain
from .validator import validate


@dataclass
class Tile:
    id: str
    label: str
    value: float | int | None = None
    error: str = ""


@dataclass
class Chart:
    id: str
    title: str
    kind: str
    sql: str = ""
    result: dict = field(default_factory=dict)
    error: str = ""


def load_config(d: Domain) -> dict:
    cfg = yaml.safe_load((d.dir / "domain.yaml").read_text(encoding="utf-8"))
    return cfg.get("dashboard") or {}


def _run(d: Domain, sql: str, allowed: set[str]) -> dict:
    sql = sql.replace("{as_of}", d.as_of_date)
    v = validate(sql, allowed_tables=allowed, schema=d.readable_schema, sensitive=set(d.sensitive_columns),
                 max_rows=d.max_rows)
    if not v.ok:
        raise ValueError("; ".join(v.errors))
    return db.execute(d.agent_dsn, v.sql, d.max_rows) | {"sql": v.sql}


def build(d: Domain, allowed_tables: set[str]) -> tuple[str, list[Tile], list[Chart]]:
    cfg = load_config(d)
    tiles, charts = [], []
    for k in cfg.get("kpis", []):
        t = Tile(k["id"], k["label"])
        try:
            res = _run(d, k["sql"], allowed_tables)
            t.value = res["rows"][0][0] if res["rows"] else None
        except Exception as e:                                   # one broken tile must not kill the page
            t.error = str(e)[:200]
        tiles.append(t)
    for c in cfg.get("charts", []):
        ch = Chart(c["id"], c["title"], c.get("kind", "bar"))
        try:
            res = _run(d, c["sql"], allowed_tables)
            ch.sql, ch.result = res.pop("sql"), res
        except Exception as e:
            ch.error = str(e)[:200]
        charts.append(ch)
    return cfg.get("title", "Dashboard"), tiles, charts
