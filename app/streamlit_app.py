"""Data Agent UI (v1): Dashboard + Ask + downloads.

    streamlit run app/streamlit_app.py

Dashboard needs only the database. "Ask" also needs an LLM key (LLM_MODEL + provider key in .env).
Real login comes in step 8 — until then the server binds to 127.0.0.1 only (.streamlit/config.toml).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

from agent import dashboard, exports, reports
from agent.config import load_domain
from agent.graph import Agent

st.set_page_config(page_title="Data Agent", page_icon="📊", layout="wide")


@st.cache_resource
def get_agent() -> Agent:
    return Agent(load_domain())


@st.cache_data(ttl=600, show_spinner="Loading dashboard…")
def get_dashboard():
    a = get_agent()
    title, tiles, charts = dashboard.build(a.d, set(a.schema_index.names))
    return title, [t.__dict__ for t in tiles], [c.__dict__ for c in charts]


def fmt_num(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, (int, float)):
        return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}"
    return str(v)


def to_df(result: dict) -> pd.DataFrame:
    return pd.DataFrame(result.get("rows", []), columns=result.get("columns", []))


def downloads(r: dict, key: str):
    meta = {"name": "result", "question": r.get("question", ""), "sql": r.get("sql") or "",
            "trace_id": r.get("trace_id", ""), "rows": (r.get("result") or {}).get("row_count", 0)}
    cols = st.columns(5)
    if r.get("result"):
        for i, fmt in enumerate(["xlsx", "csv", "json"]):
            data, mime, name = exports.export(r["result"], fmt, meta)
            cols[i].download_button(fmt.upper(), data, name, mime, key=f"{key}-{fmt}", use_container_width=True)
    for i, fmt in enumerate(["pdf", "docx"], start=3):
        data, mime, name = reports.build(r, fmt, domain_name=get_agent().d.display_name)
        cols[i].download_button("PDF report" if fmt == "pdf" else "Word report", data, name, mime,
                                key=f"{key}-{fmt}", use_container_width=True)


def show_chart(result: dict, kind: str | None = None):
    spec = reports.chart_spec(result)
    if not spec:
        return
    df = pd.DataFrame({spec["x"]: spec["labels"], spec["y"]: spec["values"]}).set_index(spec["x"])
    (st.line_chart if (kind or spec["kind"]) == "line" else st.bar_chart)(df, height=280)


# ── sidebar ───────────────────────────────────────────────────────────────────────────────
d = get_agent().d
st.sidebar.title("📊 Data Agent")
st.sidebar.caption(f"{d.display_name} · data as of {d.as_of_date}")
user_id = st.sidebar.text_input("Your name (written to the audit log)", value="demo_user", max_chars=40)
st.sidebar.info("Synthetic data. Read-only. Account/card numbers are masked and never shown.")

tab_dash, tab_ask = st.tabs(["Dashboard", "Ask"])

# ── dashboard ─────────────────────────────────────────────────────────────────────────────
with tab_dash:
    try:
        title, tiles, charts = get_dashboard()
    except Exception as e:
        st.error(f"Database not reachable: {e}")
        st.stop()
    st.subheader(title)
    cols = st.columns(len(tiles) or 1)
    for col, t in zip(cols, tiles):
        col.metric(t["label"], fmt_num(t["value"]) if not t["error"] else "error",
                   help=t["error"] or None)
    for i in range(0, len(charts), 2):
        row = st.columns(2)
        for col, ch in zip(row, charts[i:i + 2]):
            with col:
                st.markdown(f"**{ch['title']}**")
                if ch["error"]:
                    st.warning(ch["error"])
                    continue
                show_chart(ch["result"], ch["kind"])
                with st.expander("Data & SQL"):
                    st.dataframe(to_df(ch["result"]), hide_index=True, use_container_width=True)
                    st.code(ch["sql"], language="sql")
                    data, mime, name = exports.export(ch["result"], "xlsx", {"name": ch["id"], "sql": ch["sql"]})
                    st.download_button("Excel", data, name, mime, key=f"dl-{ch['id']}")

# ── ask ───────────────────────────────────────────────────────────────────────────────────
with tab_ask:
    st.caption("Ask in Arabic, Egyptian/Gulf dialect, Franco or English — e.g. «كام حساب dormant في كل فرع؟»")
    if "history" not in st.session_state:
        st.session_state.history = []
    q = st.chat_input("Ask about the data or a policy…", max_chars=500)
    if q:
        with st.spinner("Thinking…"):
            try:
                r = get_agent().ask(q, user_id=user_id.strip() or "anonymous")
                r["question"] = q
            except Exception as e:
                r = {"question": q, "route": "error", "answer": f"Error: {str(e)[:300]}", "result": None}
        st.session_state.history.insert(0, r)
    for n, r in enumerate(st.session_state.history):
        with st.chat_message("user"):
            st.write(r["question"])
        with st.chat_message("assistant"):
            st.write(r["answer"])
            res = r.get("result")
            if res:
                show_chart(res)
                st.dataframe(to_df(res), hide_index=True, use_container_width=True)
                if res.get("truncated"):
                    st.caption(f"Showing the first {res['row_count']} rows.")
                with st.expander("SQL"):
                    st.code(r.get("sql") or "", language="sql")
                    if r.get("assumptions"):
                        st.caption(f"Assumptions: {r['assumptions']}")
            if r.get("route") in ("sql", "policy"):
                downloads(r, key=f"h{len(st.session_state.history) - n}")
