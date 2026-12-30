"""Load a domain (domains/<name>/domain.yaml) + environment. Nothing domain-specific lives in agent/."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass
class Domain:
    name: str
    dir: Path
    display_name: str
    as_of_date: str
    currency: str
    readable_schema: str
    sensitive_columns: list[str]
    policies_dir: Path | None
    evals_file: Path
    tables: dict[str, str] = field(default_factory=dict)        # table -> description
    relationships: list[str] = field(default_factory=list)      # join hints
    glossary: dict[str, list[str]] = field(default_factory=dict)  # term -> tables
    franco: dict[str, str] = field(default_factory=dict)      # English meaning -> Franco spellings
    sql_rules: list[str] = field(default_factory=list)         # business definitions for the SQL writer
    max_rows: int = 200
    org: str = "bank"                                          # what the prompts call the owner of the data
    column_warnings: dict[str, dict] = field(default_factory=dict)  # column -> {en, ar} shown under answers that use it
    uploaded: bool = False                                     # one table from a user's file: stricter checks, see agent/uploaded.py
    max_value_len: int | None = None                           # hide a column's value list from the model if any value is longer
    agent_dsn: str = ""
    audit_dsn: str = ""


def load_domain(name: str | None = None) -> Domain:
    name = name or os.getenv("DOMAIN", "bank")
    ddir = ROOT / "domains" / name
    cfg = yaml.safe_load((ddir / "domain.yaml").read_text(encoding="utf-8"))
    pol = cfg.get("policies_dir")
    return Domain(
        name=cfg["name"],
        dir=ddir,
        display_name=cfg.get("display_name", name),
        as_of_date=os.getenv("AS_OF_DATE", str(cfg.get("as_of_date", ""))),
        currency=cfg.get("currency", ""),
        readable_schema=cfg["readable_schema"],
        sensitive_columns=[c.lower() for c in cfg.get("sensitive_columns", [])],
        policies_dir=(ddir / pol) if pol else None,
        evals_file=ddir / cfg.get("evals", "evals/cases.yaml"),
        tables=cfg.get("tables", {}) or {},
        relationships=cfg.get("relationships", []) or [],
        glossary=cfg.get("glossary", {}) or {},
        franco=cfg.get("franco", {}) or {},
        sql_rules=cfg.get("sql_rules", []) or [],
        max_rows=int(cfg.get("max_rows", 200)),
        org=cfg.get("org", "bank"),
        agent_dsn=os.getenv("AGENT_DSN", ""),
        audit_dsn=os.getenv("AUDIT_DSN", ""),
    )
