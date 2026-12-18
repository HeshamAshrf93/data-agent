"""Tracing from day one.

* Local: every node appends a span {node, ms, ok, ...} to state["trace"]; the whole run is written
  as one JSON line to traces/YYYY-MM-DD.jsonl. Spans hold metadata only (row counts, tokens,
  errors) — never result rows, so traces cannot leak customer data.
* LangSmith (optional): set LANGSMITH_TRACING=true + LANGSMITH_API_KEY and LangGraph traces
  every node and LLM call automatically.
"""
from __future__ import annotations

import functools
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

TRACE_DIR = ROOT / "traces"


def traced(name: str):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(state, *a, **kw):
            t0 = time.perf_counter()
            span = {"node": name, "ok": True}
            try:
                update = fn(state, *a, **kw) or {}
                span.update(update.pop("_span", {}))
                return {**update, "trace": [{**span, "ms": round((time.perf_counter() - t0) * 1000, 1)}]}
            except Exception as e:  # recorded, then re-raised so the graph fails loudly
                span.update(ok=False, error=f"{type(e).__name__}: {e}"[:300],
                            ms=round((time.perf_counter() - t0) * 1000, 1))
                state.setdefault("trace", []).append(span)
                write_trace(state)
                raise
        return wrapper
    return deco


def summarize(spans: list[dict]) -> dict:
    return {
        "total_ms": round(sum(s.get("ms", 0) for s in spans), 1),
        "llm_calls": sum(1 for s in spans if "input_tokens" in s),
        "input_tokens": sum(s.get("input_tokens", 0) for s in spans),
        "output_tokens": sum(s.get("output_tokens", 0) for s in spans),
    }


def write_trace(state: dict) -> None:
    TRACE_DIR.mkdir(exist_ok=True)
    spans = state.get("trace", [])
    rec = {
        "trace_id": state.get("trace_id"),
        "ts": datetime.now(timezone.utc).isoformat(),
        "domain": state.get("domain_name"),
        "user_id": state.get("user_id"),
        "question": state.get("question"),
        "route": state.get("route"),
        "reason": state.get("reason"),
        "sql": state.get("sql"),
        "row_count": state.get("row_count"),
        "attempts": state.get("attempts", 0),
        "summary": summarize(spans),
        "spans": spans,
    }
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with open(TRACE_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
