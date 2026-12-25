"""Two small retrievers, both BM25 (no vector DB needed at this scale, deterministic, fast):
  * SchemaIndex — picks the tables relevant to a question (schema RAG).
  * PolicyIndex — picks the policy clauses relevant to a question (compliance RAG).
The router also gives an English rewrite of the question, so Arabic/Franco questions still match."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from rank_bm25 import BM25Okapi

_TOK = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)
_STOP = {"the", "a", "an", "of", "in", "on", "for", "to", "is", "are", "what", "how", "many", "much",
         "and", "or", "by", "per", "with", "show", "me", "give", "list", "each", "which", "do", "does", "we"}


def tokens(text: str) -> list[str]:
    out = []
    for t in _TOK.findall(text.lower()):
        if t in _STOP:
            continue
        out.append(t)
        if len(t) > 4 and t.endswith("s") and t.isascii():
            out.append(t[:-1])          # loans -> loan
            if t.endswith(("ches", "shes", "sses", "xes", "zes")):
                out.append(t[:-2])      # branches -> branch
            elif t.endswith("ies"):
                out.append(t[:-3] + "y")   # cities -> city
    return out


class SchemaIndex:
    def __init__(self, schema: dict[str, list[dict]], descriptions: dict[str, str],
                 relationships: list[str], glossary: dict[str, list[str]]):
        self.schema, self.desc, self.rels, self.glossary = schema, descriptions, relationships, glossary
        self.names = sorted(schema)
        docs = []
        for t in self.names:
            parts = [t, t, descriptions.get(t, "")]
            for c in schema[t]:
                parts += [c["name"].replace("_", " "), c["name"], *c.get("values", [])]
            docs.append(tokens(" ".join(parts)))
        self.bm25 = BM25Okapi(docs)

    def table_doc(self, t: str) -> str:
        cols = []
        for c in self.schema[t]:
            s = f"{c['name']} {c['type']}"
            if c.get("values"):
                s += " {" + ", ".join(c["values"]) + "}"
            cols.append(s)
        return f"TABLE {t} -- {self.desc.get(t, '')}\n  " + "\n  ".join(cols)

    def search(self, question: str, rewrite: str = "", k: int = 4, definition: str = "") -> list[str]:
        """`definition`: the policy clause behind the question. "NPL ratio" never says "loans", its definition does."""
        if len(self.names) <= k:
            return list(self.names)
        q = tokens(f"{question} {rewrite}")
        defined = set(tokens(definition))
        boost: dict[str, float] = {}
        low = question.lower()
        for term, tables in self.glossary.items():
            if term.lower() in low:
                for t in tables:
                    boost[t] = boost.get(t, 0) + 2.0
        for t in self.names:                # a table named in the question is needed, however common the word is
            name = set(tokens(t.replace("_", " ")))
            boost[t] = boost.get(t, 0) + 2.0 * (bool(name & set(q)) + bool(name & defined))
        scores = self.bm25.get_scores(q) if q else [0] * len(self.names)
        ranked = sorted(((s + boost.get(t, 0), t) for s, t in zip(scores, self.names)), reverse=True)
        picked = [t for s, t in ranked[:k] if s > 0]
        return self._with_bridges(picked) if picked else list(self.names)

    def _with_bridges(self, picked: list[str]) -> list[str]:
        """Add the tables needed to join the picked ones (branches + accounts need customers in between).
        Without them the model can't write the join and invents one."""
        near: dict[str, set[str]] = {}
        for r in self.rels:
            a, b = (side.strip().split(".")[0] for side in r.split("="))
            if a in self.schema and b in self.schema:
                near.setdefault(a, set()).add(b)
                near.setdefault(b, set()).add(a)
        out = list(picked)
        for target in picked[1:]:
            paths, seen = [[picked[0]]], {picked[0]}
            while paths:                                   # breadth-first: shortest join path
                path = paths.pop(0)
                if path[-1] == target:
                    out += [t for t in path if t not in out]
                    break
                for n in sorted(near.get(path[-1], ()) - seen):
                    seen.add(n)
                    paths.append(path + [n])
        return out

    def context(self, tables: list[str]) -> str:
        rels = [r for r in self.rels if sum(r.split("=")[i].strip().split(".")[0] in tables for i in (0, 1)) == 2]
        out = "\n\n".join(self.table_doc(t) for t in tables)
        if rels:
            out += "\n\nJOINS:\n" + "\n".join(f"  {r}" for r in rels)
        return out


@dataclass
class Clause:
    source: str      # e.g. "POL-TRF-02 §2.1"
    title: str
    text: str


_POLICY_ID = re.compile(r"^#\s*(POL-[A-Z]+-\d+)\s*[—-]\s*(.+)$", re.M)
_CLAUSE = re.compile(r"^\*\*(\d+(?:\.\d+)+)\s+([^*]+?)\*\*(.*)$")


def parse_policies(folder: Path) -> list[Clause]:
    clauses: list[Clause] = []
    for f in sorted(folder.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        m = _POLICY_ID.search(text)
        pid, ptitle = (m.group(1), m.group(2).strip()) if m else (f.stem, f.stem)
        cur: list[str] | None = None
        num = title = ""
        for line in text.splitlines():
            cm = _CLAUSE.match(line.strip())
            if cm:
                if cur is not None:
                    clauses.append(Clause(f"{pid} §{num}", f"{ptitle} — {title}", "\n".join(cur).strip()))
                num, title, cur = cm.group(1), cm.group(2).strip().rstrip("."), [cm.group(3).strip()]
            elif cur is not None:
                cur.append(line)
        if cur is not None:
            clauses.append(Clause(f"{pid} §{num}", f"{ptitle} — {title}", "\n".join(cur).strip()))
    return clauses


class PolicyIndex:
    def __init__(self, clauses: list[Clause]):
        self.clauses = clauses
        self.bm25 = BM25Okapi([tokens(f"{c.title} {c.title} {c.text}") for c in clauses]) if clauses else None

    def search(self, question: str, rewrite: str = "", k: int = 4) -> list[Clause]:
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(tokens(f"{question} {rewrite}"))
        ranked = sorted(zip(scores, range(len(self.clauses))), reverse=True)
        return [self.clauses[i] for s, i in ranked[:k] if s > 0]
