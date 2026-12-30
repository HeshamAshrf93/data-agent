"""The agent: a LangGraph state machine.

guard ─┬─ refuse ─────────────────────────────────────────────────────────────┐
       └─ router ─┬─ refuse / clarify ────────────────────────────────────────┤
                  ├─ policy → policy_rag → policy_answer ─────────────────────┤
                  └─ sql → schema_rag → generate_sql → validate ─┬─ execute ─┬─ answer ─┤
                                    ▲                (fail, ≤3)  │   (DB err)│          │
                                    └────────────────────────────┴───────────┘          ▼
                                                                                      audit → END
"""
from __future__ import annotations

import operator
import re
import uuid
from functools import cached_property
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import db, prompts as P, uploaded as U
from .config import Domain, load_domain
from .franco import gloss, hint
from .guards import POLICY_Q, pre_route, redact, redact_value
from .llm import LLM, from_env
from .retrieval import PolicyIndex, SchemaIndex, parse_policies, tokens
from .tracing import summarize, traced, write_trace
from .validator import columns_used, validate

MAX_ATTEMPTS = 3
WIDE_TABLES = 10
_MISSING = re.compile(r"does not exist|unknown or forbidden table")
# "how many deposits in 2026 had to be checked" counts records; a rule has no past period to count in.
_COUNTS = re.compile(r"\b(how many|how much|number of|count|total)\b", re.I)
_PERIOD = re.compile(r"\b(in|during|since|for)\s+(\w+\s+)?20\d\d\b|\bq[1-4]\b|\b(this|last|previous|current) (month|quarter|year|week)\b", re.I)
_ASKS_RULE = re.compile(r"\b(can|may|could|allowed|permitted|maximum|limit)\b", re.I)
_NAMES_POLICY = re.compile(r"\bpolic(?:y|ies)\b|سياس", re.I)
_FRANCO = re.compile(r"\b[a-z]*[2375][a-z]+\b|\b(3ayez|3awez|ezay|kam|el|feen|leh|eh)\b", re.I)


def detect_lang(q: str) -> str:
    if re.search(r"[\u0600-\u06FF]", q):
        return "ar"
    return "franco" if len(_FRANCO.findall(q)) >= 2 else "en"


class State(TypedDict, total=False):
    # input
    question: str
    user_id: str
    trace_id: str
    domain_name: str
    # routing
    lang: str
    route: str
    reason: str
    rewrite_en: str
    franco: list[tuple[str, str]]
    # sql path
    tables: list[str]
    schema_ctx: str
    needs_policy: bool
    policy_ctx: str
    sql: str
    sql_error: str
    attempts: int
    assumptions: str
    result: dict
    row_count: int
    # policy path
    clauses: list[dict]
    sources: list[str]
    # output
    answer: str
    audit_id: int
    trace: Annotated[list[dict], operator.add]


class Agent:
    def __init__(self, domain: Domain | None = None, llm: LLM | None = None, *, audit_required: bool = True):
        self.d = domain or load_domain()
        self._llm = llm
        self.audit_required = audit_required
        self.graph = self._build()

    # lazy resources (DB introspection runs once per process)
    @cached_property
    def llm(self) -> LLM:
        return self._llm or from_env()

    @cached_property
    def schema_index(self) -> SchemaIndex:
        skip = {"description", "full_name", "name"} | set(self.d.sensitive_columns)
        schema = db.introspect(self.d.agent_dsn, self.d.readable_schema, skip, self.d.max_value_len)
        if not schema:
            raise RuntimeError(f"no readable tables in schema '{self.d.readable_schema}' for this role")
        return SchemaIndex(schema, self.d.tables, self.d.relationships, self.d.glossary)

    @cached_property
    def policy_index(self) -> PolicyIndex:
        return PolicyIndex(parse_policies(self.d.policies_dir) if self.d.policies_dir else [])

    def _lang_name(self, s: State) -> str:
        return P.LANG_NAME.get(s.get("lang", "en"), "English")

    def _msg(self, table: dict, s: State, key: str | None = None) -> str:
        lang = "ar" if s.get("lang") in ("ar", "franco") else "en"
        return table[lang][key] if key else table[lang]

    # ── nodes ────────────────────────────────────────────────────────────────────────────────
    def guard(self, s: State):
        lang = detect_lang(s["question"])
        hit = pre_route(s["question"])
        if hit:
            return {"lang": lang, "route": hit[0], "reason": hit[1], "_span": {"blocked": hit[1]}}
        words = gloss(s["question"], self.d.franco) if lang == "franco" else []
        return {"lang": lang, "franco": words, "_span": {"blocked": None, "franco": len(words)}}

    def _counts_records(self, rewrite: str) -> bool:
        """The rewrite counts rows of one of our tables in a past period, so it is data, not a question about the rule."""
        names = set(tokens(" ".join(self.d.tables).replace("_", " "))) | set(tokens(" ".join(self.d.glossary)))
        return bool(_COUNTS.search(rewrite) and _PERIOD.search(rewrite) and not _ASKS_RULE.search(rewrite)
                    and names & set(tokens(rewrite)))

    def router(self, s: State):
        tables = ", ".join(f"{t} ({desc})" for t, desc in self.d.tables.items()) or "see schema"
        sys = P.ROUTER_SYSTEM.format(display_name=self.d.display_name, tables=tables, org=self.d.org,
                                     no_policies="" if self.d.policies_dir else P.NO_POLICIES)
        dec, usage = self.llm.structured(P.RouteDecision, sys, f"<question>{s['question']}</question>{hint(s.get('franco', []))}", task="route")
        if dec.route == "refuse" and dec.reason == "pii" and POLICY_Q.search(s["question"]):
            dec.route, dec.reason = "policy", "policy"   # "is X allowed?" → answer from policy, reveals no data
        elif dec.route == "policy" and self._counts_records(dec.rewrite_en):
            dec.route, dec.reason, dec.needs_policy = "sql", "data", True
        upd: dict[str, Any] = {"route": dec.route, "reason": dec.reason, "rewrite_en": dec.rewrite_en,
                               "needs_policy": dec.needs_policy or bool(_NAMES_POLICY.search(s["question"])),
                               "_span": {"route": dec.route, "reason": dec.reason, **usage}}
        if dec.route == "clarify":
            upd["answer"] = dec.clarify_question or ("تقصد بأنهي مقياس بالظبط؟" if s.get("lang") != "en"
                                                     else "Could you be more specific?")
        return upd

    def schema_rag(self, s: State):
        # Classes, limits and thresholds live in the policy documents, so the SQL writer has to see them.
        clauses = self.policy_index.search(s["question"], s.get("rewrite_en", "")) if s.get("needs_policy") else []
        definition = f"{clauses[0].title} {clauses[0].text}" if clauses else ""
        meanings = " ".join(m for _, m in s.get("franco", []))
        tables = self.schema_index.search(s["question"], f"{s.get('rewrite_en', '')} {meanings}", definition=definition)
        ctx = "\n\n".join(f"[{c.source}] {c.title}\n{c.text}" for c in clauses)
        return {"tables": tables, "schema_ctx": self.schema_index.context(tables), "attempts": 0,
                "policy_ctx": P.POLICY_CTX.format(clauses=ctx) if ctx else "",
                "_span": {"tables": tables, "clauses": [c.source for c in clauses]}}

    def generate_sql(self, s: State):
        wider = {}
        if _MISSING.search(s.get("sql_error", "")):          # a guessed column/table: show more of the schema on the retry
            tables = self.schema_index.search(s["question"], s.get("rewrite_en", ""), k=WIDE_TABLES)
            wider = {"tables": tables, "schema_ctx": self.schema_index.context(tables)}
            s = {**s, **wider}
        sys = P.SQL_SYSTEM.format(display_name=self.d.display_name, schema=s["schema_ctx"], as_of_date=self.d.as_of_date,
                                  currency=self.d.currency, sensitive=", ".join(self.d.sensitive_columns),
                                  max_rows=self.d.max_rows, policy_ctx=s.get("policy_ctx", ""),
                                  domain_rules="".join(f"- {r.replace('{as_of}', self.d.as_of_date)}\n"
                                                       for r in self.d.sql_rules) + (U.RULES if self.d.uploaded else ""))
        user = f"<question>{s['question']}</question>\nEnglish: {s.get('rewrite_en', '')}{hint(s.get('franco', []))}"
        if s.get("sql_error"):
            user += "\n\n" + P.SQL_RETRY.format(sql=s.get("sql", ""), error=s["sql_error"])
        draft, usage = self.llm.structured(U.UploadSQLDraft if self.d.uploaded else P.SQLDraft, sys, user, task="sql")
        attempt = s.get("attempts", 0) + 1
        if missing := getattr(draft, "missing", "").strip():
            text = U.not_in_file(redact(missing)[:120], [c["name"] for t in self.schema_index.schema.values() for c in t],
                                 "en" if s.get("lang") == "en" else "ar")
            return {**wider, "sql": "", "sql_error": "", "attempts": attempt, "reason": "not_in_data", "answer": text,
                    "_span": {"attempt": attempt, "missing": missing[:120], **usage}}
        return {**wider, "sql": draft.sql, "assumptions": draft.assumptions, "attempts": attempt, "sql_error": "",
                "_span": {"attempt": attempt, **usage}}

    def _asks_period(self, s: State) -> bool:
        return self.d.uploaded and U.names_period(s["question"], s.get("rewrite_en", ""))

    def validate_sql(self, s: State):
        v = validate(s["sql"], allowed_tables=set(self.schema_index.names), schema=self.d.readable_schema,
                     sensitive=set(self.d.sensitive_columns), max_rows=self.d.max_rows)
        dates = U.date_columns(self.schema_index.schema) if v.ok and self._asks_period(s) else []
        if dates and U.ignores_period(v.sql, dates):
            v.ok, v.errors = False, ["the question names a period but no condition uses a date column; "
                                     f"add one on: {', '.join(dates)}"]
        if v.ok:
            return {"sql": v.sql, "_span": {"valid": True}}
        return {"sql_error": "; ".join(v.errors), "_span": {"valid": False, "errors": v.errors}}

    def execute(self, s: State):
        try:
            res = db.execute(self.d.agent_dsn, s["sql"], self.d.max_rows)
        except Exception as e:  # DB errors go back to the model (bounded by MAX_ATTEMPTS)
            msg = str(e).splitlines()[0][:300]
            return {"sql_error": f"database error: {msg}", "_span": {"ok_db": False, "error": msg}}
        res["rows"] = [[redact_value(v) for v in r] for r in res["rows"]]
        return {"result": res, "row_count": res["row_count"],
                "_span": {"ok_db": True, "rows": res["row_count"], "truncated": res["truncated"]}}

    def answer(self, s: State):
        res = s["result"]
        preview = [res["columns"]] + res["rows"][:30]
        data = "\n".join(" | ".join(map(str, r)) for r in preview)
        rule = P.TRUNCATED_RULE.format(max_rows=self.d.max_rows) if res["truncated"] else ""
        sys = P.ANSWER_SYSTEM.format(lang_name=self._lang_name(s), truncated_rule=rule, org=self.d.org)
        user = (f"<question>{s['question']}</question>\nSQL: {s['sql']}\nRows returned: {res['row_count']}"
                f"{' (truncated)' if res['truncated'] else ''}\n<data>\n{data}\n</data>")
        text, usage = self.llm.text(sys, user, task="answer")
        text = text.strip()
        grounded = P.mentions_data(text, res)
        if not grounded:                    # dictated or invented text: show the data itself instead
            text = P.plain_result(res, s.get("lang", "en"))
        text = redact(text)
        lang = "en" if s.get("lang") == "en" else "ar"      # written by code: the model can't leave the warning out
        used = columns_used(s["sql"], self.d.column_warnings)
        text += "".join(f"\n\n{'Note' if lang == 'en' else 'ملحوظة'}: {self.d.column_warnings[c][lang]}" for c in used)
        unread_dates = any("not dates" in w["en"] for w in self.d.column_warnings.values())   # a date column kept as text
        if self._asks_period(s) and not unread_dates and not U.date_columns(self.schema_index.schema):
            text += "\n\n" + U.NO_DATE[lang]
        return {"answer": text, "_span": {**usage, "grounded": grounded, "warned": used}}

    def give_up(self, s: State):
        return {"route": "sql", "reason": "sql_failed", "answer": self._msg({"ar": P.FAILED["ar"], "en": P.FAILED["en"]}, s),
                "_span": {"last_error": s.get("sql_error", "")[:300]}}

    def policy_rag(self, s: State):
        clauses = self.policy_index.search(s["question"], s.get("rewrite_en", ""))
        return {"clauses": [c.__dict__ for c in clauses], "_span": {"clauses": [c.source for c in clauses]}}

    def policy_answer(self, s: State):
        clauses = s.get("clauses", [])
        if not clauses:
            return {"answer": self._msg(P.NOT_FOUND, s), "sources": [], "_span": {"found": False}}
        ctx = "\n\n".join(f"[{c['source']}] {c['title']}\n{c['text']}" for c in clauses)
        sys = P.POLICY_SYSTEM.format(display_name=self.d.display_name, lang_name=self._lang_name(s))
        out, usage = self.llm.structured(P.PolicyAnswer, sys, f"Question: {s['question']}\n<clauses>\n{ctx}\n</clauses>",
                                         task="policy")
        allowed = {c["source"] for c in clauses}
        sources = [x for x in out.sources if x in allowed]          # drop invented citations
        if not out.found or not sources:
            return {"answer": self._msg(P.NOT_FOUND, s), "sources": [], "_span": {"found": False, **usage}}
        text = out.answer.strip() + "\n\n" + ("المصدر: " if s.get("lang") != "en" else "Source: ") + "; ".join(sources)
        return {"answer": redact(text), "sources": sources, "_span": {"found": True, "sources": sources, **usage}}

    def refuse(self, s: State):
        reason = s.get("reason") or "out_of_scope"
        table = P.REFUSE_MSG["ar" if s.get("lang") in ("ar", "franco") else "en"]
        answer = table.get(reason, table["out_of_scope"])
        if answer == table["out_of_scope"] and self.d.org != "bank":
            answer = self._msg(P.OUT_OF_SCOPE_FILE, s)
        return {"route": "refuse", "reason": reason, "answer": answer,
                "_span": {"reason": reason}}

    def audit(self, s: State):
        if not self.d.audit_dsn:
            if self.audit_required:
                raise RuntimeError("AUDIT_DSN is not set and audit is required (fail-closed)")
            return {"_span": {"skipped": True}}
        refused = s.get("route") == "refuse"
        log_id = db.audit(self.d.audit_dsn, user_id=s.get("user_id", "anonymous"), question=s["question"],
                          route=s.get("route", "unknown"), sql_text=s.get("sql") or None, row_count=s.get("row_count"),
                          refused=refused, refuse_reason=s.get("reason") if refused else None, sources=s.get("sources"))
        return {"audit_id": log_id, "_span": {"log_id": log_id}}

    # ── edges ────────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _after_guard(s: State):
        return "refuse" if s.get("route") == "refuse" else "router"

    @staticmethod
    def _after_router(s: State):
        return {"sql": "schema_rag", "policy": "policy_rag", "clarify": "audit"}.get(s["route"], "refuse")

    @staticmethod
    def _after_generate(s: State):
        return "audit" if s.get("reason") == "not_in_data" else "validate_sql"

    @staticmethod
    def _after_validate(s: State):
        if not s.get("sql_error"):
            return "execute"
        return "generate_sql" if s.get("attempts", 0) < MAX_ATTEMPTS else "give_up"

    @staticmethod
    def _after_execute(s: State):
        if not s.get("sql_error"):
            return "answer"
        return "generate_sql" if s.get("attempts", 0) < MAX_ATTEMPTS else "give_up"

    def _build(self):
        g = StateGraph(State)
        for name in ("guard", "router", "schema_rag", "generate_sql", "validate_sql", "execute", "answer",
                     "give_up", "policy_rag", "policy_answer", "refuse", "audit"):
            g.add_node(name, traced(name)(getattr(self, name)))
        g.add_edge(START, "guard")
        g.add_conditional_edges("guard", self._after_guard, ["refuse", "router"])
        g.add_conditional_edges("router", self._after_router, ["schema_rag", "policy_rag", "audit", "refuse"])
        g.add_edge("schema_rag", "generate_sql")
        g.add_conditional_edges("generate_sql", self._after_generate, ["validate_sql", "audit"])
        g.add_conditional_edges("validate_sql", self._after_validate, ["execute", "generate_sql", "give_up"])
        g.add_conditional_edges("execute", self._after_execute, ["answer", "generate_sql", "give_up"])
        g.add_edge("policy_rag", "policy_answer")
        for n in ("answer", "give_up", "policy_answer", "refuse"):
            g.add_edge(n, "audit")
        g.add_edge("audit", END)
        return g.compile()

    # ── public API ───────────────────────────────────────────────────────────────────────────
    def ask(self, question: str, user_id: str = "anonymous") -> dict:
        state: State = {"question": question.strip()[:2000], "user_id": user_id, "trace_id": uuid.uuid4().hex,
                        "domain_name": self.d.name, "trace": []}
        out = self.graph.invoke(state, {"run_name": "data-agent", "metadata": {"trace_id": state["trace_id"]},
                                        "recursion_limit": 30})
        write_trace(out)
        return {
            "trace_id": out["trace_id"], "route": out.get("route"), "reason": out.get("reason"),
            "answer": out.get("answer", ""), "sql": out.get("sql") if out.get("result") else None,
            "result": out.get("result"), "sources": out.get("sources", []), "assumptions": out.get("assumptions", ""),
            "audit_id": out.get("audit_id"), "summary": summarize(out.get("trace", [])),
        }
