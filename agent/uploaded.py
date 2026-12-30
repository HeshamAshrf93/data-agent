"""Extra honesty checks for a table that came from a user's file. Nobody described its columns, so the model has to be
stopped from two mistakes that look like good answers (both seen with real models on 2026-12-30):
  * a period in the question that the SQL ignores: "in December 2026" answered with every month;
  * a column passed off as something the file doesn't have: ratings shown as "account balance".
"""
from __future__ import annotations

import re

import sqlglot
from pydantic import Field
from sqlglot import exp

from .prompts import SQLDraft

_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)"
PERIOD = re.compile(
    rf"\b(?:in|during|since|for|of|from|before|after|until|till|by|on|between)\s+(?:the\s+)?(?:month\s+of\s+|year\s+)?(?:{_MONTH}\b|20\d\d\b)"
    rf"|\b{_MONTH}\s+(?:\d{{1,2}},?\s+)?20\d\d\b|\b20\d\d-\d\d\b|\bq[1-4]\b"
    r"|\b(?:this|last|previous|current|past)\s+(?:\d+\s+)?(?:day|week|month|quarter|year)s?\b|\b(?:today|yesterday)\b", re.I)

RULES = """- The table came from a user's file. Its name is only the file's name: it filters nothing and proves nothing about the rows.
- If the question names a period, put a condition on a date column for it, whatever the table is called.
- If no column holds what the question asks for, leave `sql` empty and name it in `missing`. Never use another column in its place.
"""
NO_DATE = {"en": "Note: this file has no date column, so the result covers every row and not only the period you asked about.",
           "ar": "ملحوظة: الملف مفيهوش عمود تاريخ، فالنتيجة على كل الصفوف مش على الفترة اللي سألت عنها بس."}


class UploadSQLDraft(SQLDraft):
    sql: str = Field(default="", description="one PostgreSQL SELECT statement, no trailing semicolon; empty when `missing` is filled")
    missing: str = Field(default="", description="only when no column holds what the question asks for: what is missing, in the user's "
                                                 "language, a few words. Leave empty if the columns can answer, also by calculation or "
                                                 "under another name (cost for price, paid = no for not collected)")


def names_period(*texts: str) -> bool:
    return any(PERIOD.search(t or "") for t in texts)


def date_columns(schema: dict[str, list[dict]]) -> list[str]:
    return [c["name"] for cols in schema.values() for c in cols if c["type"] == "date" or c["type"].startswith("timestamp")]


def ignores_period(sql: str, dates: list[str]) -> bool:
    """True if no condition in the query looks at a date column. Showing or grouping by a date is not a condition."""
    tree = sqlglot.parse_one(sql, read="postgres")
    for node in tree.find_all(exp.Where, exp.Having, exp.Filter, exp.If, exp.Join):
        if any(c.name.lower() in dates for c in node.find_all(exp.Column)):
            return False
    inner = {a.alias.lower() for a in tree.find_all(exp.Alias) if any(c.name.lower() in dates for c in a.find_all(exp.Column))}
    return not any(c.name.lower() in inner for w in tree.find_all(exp.Where, exp.Having) for c in w.find_all(exp.Column))


def not_in_file(missing: str, columns: list[str], lang: str) -> str:
    cols = ", ".join(columns[:30])
    if lang == "en":
        return f"The file doesn't have this: {missing}. Its columns are: {cols}."
    return f"المعلومة دي مش موجودة في الملف: {missing}.\nالأعمدة الموجودة: {cols}"
