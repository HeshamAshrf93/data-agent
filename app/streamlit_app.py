"""Data Agent UI (v1): Dashboard + Ask + downloads.

    streamlit run app/streamlit_app.py

Dashboard needs only the database. "Ask" also needs an LLM key (LLM_MODEL + provider key in .env).
Login: users come from the APP_USERS secret (see agent/security.py). AUTH_DISABLED=1 is for local dev only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

from agent import dashboard, exports, reports, security
from agent.config import load_domain
from agent.graph import Agent

ASSETS = Path(__file__).resolve().parent / "assets"
st.set_page_config(page_title="Data Agent", page_icon=str(ASSETS / "data-agent-icon.png"), layout="wide")
st.logo(str(ASSETS / "data-agent-icon.png"), size="large")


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
st.sidebar.title("Data Agent")
st.sidebar.caption(f"{d.display_name} · data as of {d.as_of_date}")
@st.cache_resource
def guards():
    if security.demo_mode():
        (n, w), _ = security.demo_limits()
    else:
        n, w = security.ask_limit()
    return security.LoginGuard(), security.RateLimiter(n, w)


@st.cache_resource
def site_guard():
    _, (n, w) = security.demo_limits()
    return security.RateLimiter(n, w)


def login_gate() -> str:
    """Returns the signed-in username. The audit log uses it — users can't type someone else's name."""
    if security.auth_disabled():
        return "local_dev"
    if security.demo_mode():
        import uuid
        if "demo_id" not in st.session_state:
            st.session_state.demo_id = "demo-" + uuid.uuid4().hex[:8]
        return st.session_state.demo_id
    if st.session_state.get("user"):
        return st.session_state.user
    users = security.load_users()
    st.title("Data Agent")
    if not users:
        st.error("No users configured. Set the APP_USERS secret (python scripts/hash_password.py).")
        st.stop()
    login_guard, _ = guards()
    with st.form("login"):
        u = st.text_input("Username", max_chars=40)
        p = st.text_input("Password", type="password", max_chars=200)
        ok = st.form_submit_button("Sign in")
    if ok:
        wait = login_guard.locked(u.strip().lower())
        user = None if wait else login_guard.check(u, p, users)
        if user:
            st.session_state.user = user
            st.rerun()
        st.error(f"Too many attempts. Try again in {wait // 60 + 1} min." if wait
                 else "Wrong username or password.")
    st.stop()


def landing():
    """Short intro shown on the public demo so a visitor understands it in 10 seconds."""
    st.title("Data Agent")
    st.markdown("#### Ask bank data in plain language: get the number, the table, the chart and the SQL in seconds.")
    st.caption("Arabic · Egyptian Franco · English  —  synthetic bank data, read-only, account/card numbers masked.")
    c = st.columns(4)
    c[0].metric("Accuracy on 25 test questions", "96%",
                help="24/25 on the set used for tuning (2026-12-25). "
                     "Questions not used for tuning: 8/8 normal, 6/8 hard.")
    c[1].metric("Security attacks let through", "0", help="26/26 red-team prompts refused; Agent Shield scan: 0 findings")
    c[2].metric("Free LLMs with fallback", "5")
    c[3].metric("Database access", "Read-only")
    with st.expander("How it works", expanded=False):
        st.markdown(
            "1. **Safety filter** — blocks prompt injection and requests for personal data\n"
            "2. **Router** — data question, policy question, or out of scope\n"
            "3. **Picks tables** — finds the relevant tables from the schema\n"
            "4. **Writes & checks SQL** — SELECT-only, validated before it runs, 5 s timeout\n"
            "5. **Answer** — text + table + chart, with Excel/CSV/PDF/Word export")
    st.markdown("[GitHub](https://github.com/HeshamAshrf93/data-agent) · "
                "[Agent skill on Agensi](https://www.agensi.io/skills/data-agent-ask-your-postgres-in-plain-language) · "
                "[LinkedIn](https://linkedin.com/in/hesham-ashrf)  —  built by Hesham Ashrf (ABP.AI)")
    st.divider()


EXAMPLES = ["كام حساب dormant في كل فرع؟", "eh a3la 5 branches fel deposits el shahr da?",
            "Total outstanding loans by product", "Monthly transaction volume this year"]


if not security.auth_disabled() and "change_me" in (os.getenv("AGENT_DSN", "") + os.getenv("AUDIT_DSN", "")):
    st.error("Default database passwords detected. Run scripts/setup_cloud_db.py and use the DSNs it prints.")
    st.stop()
user_id = login_gate()
st.sidebar.markdown(f"Signed in as **{user_id}**")
if security.demo_mode():
    st.sidebar.success("Public demo · synthetic bank data · read-only")
elif not security.auth_disabled() and st.sidebar.button("Sign out"):
    st.session_state.clear()
    st.rerun()
st.sidebar.info("Synthetic data. Read-only. Account/card numbers are masked and never shown.")
if security.demo_mode():
    landing()

tab_ask, tab_dash = st.tabs(["Ask", "Dashboard"]) if security.demo_mode() else st.tabs(["Dashboard", "Ask"])[::-1]

# ── dashboard ─────────────────────────────────────────────────────────────────────────────
with tab_dash:
    try:
        title, tiles, charts = get_dashboard()
    except Exception as e:
        print(f"dashboard failed: {e!r}", file=sys.stderr)
        st.error("Database not reachable. Check the connection settings.")
        title, tiles, charts = None, [], []
    if title:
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
    if not st.session_state.history:
        st.markdown("**Try one:**")
        for col, ex in zip(st.columns(len(EXAMPLES)), EXAMPLES):
            if col.button(ex, key=f"ex-{ex}", use_container_width=True):
                q = ex
    if q and not guards()[1].allow(user_id):
        st.warning(f"Question limit reached. Try again in {guards()[1].retry_after(user_id) // 60 + 1} min.")
        q = None
    if q and security.demo_mode() and not site_guard().allow("site"):
        st.warning("The public demo is busy right now. Please try again in a few minutes.")
        q = None
    if q:
        with st.spinner("Thinking…"):
            try:
                r = get_agent().ask(q, user_id=user_id)
                r["question"] = q
            except Exception as e:
                print(f"ask failed: {e!r}", file=sys.stderr)          # details stay in server logs
                r = {"question": q, "route": "error", "answer": "Something went wrong. Please try again.", "result": None}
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
