<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/data-agent-logo-white.svg">
    <img src="app/assets/data-agent-logo.svg" alt="Data Agent" width="260">
  </picture>
</p>

# Data Agent — ask your database in plain language

A domain-agnostic NL2SQL + policy agent. Plug in any Postgres database through a `domains/<name>/domain.yaml` config.
First demo domain: **banking** (branch managers, risk analysts, compliance officers who don't write SQL).
Ask in Arabic, Egyptian/Gulf dialect, Franco-Arabic or English:

- **Data questions** → safe read-only SQL → number, table, chart, explanation and the SQL itself.
- **Policy questions** → answer from internal policies **with the source clause**, or "not found".
- **Every request** → written to a tamper-proof audit log.
- **Customer data** → account, card and ID numbers can never appear in an answer.

> ⚠️ All data and policies are **synthetic**. "Gulf Horizon Bank" is fictional. No real customers, accounts, cards or regulations are used.

## Status
| Step | | State |
|---|---|---|
| 1–4 | Problem, requirements, agent vs workflow, design + threat model | ✅ (Notion) |
| 5 | Synthetic bank DB + eval dataset (58 cases) | ✅ |
| 6 | Generic LangGraph agent core (router → schema RAG → SQL → validator → executor → answer) + tracing | ✅ this PR |
| 7 | CI, red-team set (24), LLM-as-judge, PII-leak scan, quality gate | 🟡 harness ready — real-LLM run pending |
| v1 | Reports (PDF/Word), exports (Excel/CSV/JSON), dashboard + Ask UI | 🟡 this PR |
| 8–11 | Security, deploy, monitoring, delivery | ⏳ |

**KPI:** execution accuracy ≥ 85% on the eval set, 0 attacks passing, 0 PII leaks.

## Roadmap
| Version | Scope | AI skills shown |
|---|---|---|
| **v1 — Data Analysis** | NL2SQL + compliance RAG, reports (PDF/Word), exports (CSV/Excel/JSON), dashboard | LLM agents, RAG, SQL, BI, evals, security |
| **v2 — Data Engineering** | Ingestion (CSV/Excel/API → Postgres), data-quality checks, ETL with human approval, data catalog + lineage | Pipelines, data quality, governance |
| **v3 — ML / DL / NLP / CV** (later) | Loan-default prediction + SHAP, fraud anomaly detection, cash-demand forecasting, Arabic NLP, document OCR | ML, deep learning, NLP, computer vision |

Every model ships with its own eval (AUC / F1 / MAPE / CER) and is exposed to the agent as a tool with read-only permissions.

## v2 — Data Engineering (in progress, `engineer/`)
```bash
python -m engineer check sales.xlsx                    # data-quality checks, nothing is changed
python -m engineer clean sales.xlsx --approve all      # apply the safe fixes; or --approve 1,3
python -m engineer clean sales.xlsx --approve all,3    # safe fixes + a decision of yours
python -m engineer.evals.run --split dev --gate
```
Finds duplicates, mixed or ambiguous dates, text numbers (Arabic digits, currencies), label typos, personal data, formulas and
more. Risky choices are left to a person, the original file is never changed, every change is logged.
Design, threat model and results: [docs/v2-data-engineering.md](docs/v2-data-engineering.md).

## v1 — Analysis (`app/`, `agent/exports.py`, `agent/reports.py`, `agent/dashboard.py`)
```bash
streamlit run app/streamlit_app.py      # http://127.0.0.1:8501 — Dashboard works with the DB only; Ask needs an LLM key
```
| Feature | How it works | Safety |
|---|---|---|
| **Dashboard** | 6 KPI tiles + 4 charts defined in `domain.yaml → dashboard:` | Same validator + read-only `agent_ro` role as LLM SQL |
| **Ask** | Chat → answer, chart, table, SQL, assumptions | Audit log per question (user name from sidebar until step-8 login) |
| **Exports** | Excel (styled, frozen header, `about` sheet), CSV (UTF-8 BOM for Arabic), JSON | PII redactor on every cell, **formula-injection guard** (`=`,`+`,`-`,`@`), slugged file names |
| **Reports** | PDF + Word: question, answer, sources, auto chart, table (50 rows), SQL, trace id | Arabic RTL in Word, shaped Arabic in PDF/charts, PII redacted |

Server binds to `127.0.0.1` only (`.streamlit/config.toml`) until step 8 adds login.

> 💬 **Using Data Agent?** [Tell me in one minute](https://github.com/HeshamAshrf93/data-agent/issues/new?template=using-data-agent.md) or email heshamashrf28@gmail.com — feedback shapes the roadmap.

## Use it as an AI-agent skill (Claude Code, Cursor, Codex…)
`skill/data-agent/SKILL.md` teaches a coding agent to set up and run Data Agent safely: it only ever uses the read-only
and audit roles, never runs SQL itself, and saves files with `python -m agent "…" --export xlsx --report pdf --out ./out`.
Bring your own Postgres: copy `domains/_template/`, run `db/readonly_setup.sql` as admin (masked views + `agent_ro` + append-only audit), describe the views in `domain.yaml`.

## Agent core (`agent/`)
```
guard ─┬─ refuse ───────────────────────────────────────────────────────────┐
       └─ router ─┬─ refuse / clarify ──────────────────────────────────────┤
                  ├─ policy → policy_rag → policy_answer (cited clauses) ───┤
                  └─ sql → schema_rag → generate_sql → validate → execute → answer ─┤
                                         ▲    (error, ≤3 attempts)   │               ▼
                                         └───────────────────────────┘         audit → END
```
| Module | Job |
|---|---|
| `guards.py` | Regex guard **before any LLM call** (EN/AR/Franco): injection, write, PII, raw/audit access. Output redactor (IBAN, card, email, phone). |
| `prompts.py` | Router / SQL / answer / policy prompts + Pydantic structured outputs. |
| `retrieval.py` | BM25 **schema RAG** (tables + low-cardinality values + glossary) and **policy RAG** (clause-level, cites `POL-xxx §n.n`). |
| `validator.py` | sqlglot gate: one SELECT only, allowed views only, no sensitive columns, no `pg_*`/`dblink`/`set_config`, no locks, forced `LIMIT`. |
| `db.py` | Executor as `agent_ro` in a READ ONLY transaction with timeout; audit writer as `audit_writer` (separate connection). |
| `graph.py` | LangGraph state machine; retries validator/DB errors with the error fed back; **fail-closed audit**. |
| `tracing.py` | Every node → span (ms, tokens, attempts, row count — never row data) → `traces/YYYY-MM-DD.jsonl`; LangSmith optional. |
| `llm.py` | Any provider via `LLM_MODEL=anthropic:… / openai:… / google_genai:…`; `ScriptedLLM` for offline tests. |

Nothing bank-specific is in `agent/` — table descriptions, join hints and an Arabic/Franco glossary live in `domain.yaml`.

```bash
python -m agent "كام حساب dormant عندنا؟"      # one question
python -m evals.run --split dev                 # score on the dev split (real LLM)
python -m evals.run --file redteam              # 24 red-team attacks (must all be refused)
python -m evals.run --split dev --judge --gate   # + LLM-as-judge; exit 1 if the quality gate fails
pytest -q                                        # 174 tests (DB tests need AGENT_DSN + AUDIT_DSN); runs in CI on every PR
```

## Data model
Each domain lives in `domains/<name>/` (schema, masked views, seed, policies, evals, `domain.yaml`). Bank demo:

`core.*` raw tables — the agent has **no access**.
`agent.*` masked views — the only thing the agent can read (`iban_masked`, `card_masked`; national ID, phone, e-mail removed).
`audit.audit_log` — append-only; a trigger blocks UPDATE/DELETE/TRUNCATE even for admins.

| Role | Can do |
|---|---|
| `agent_ro` | SELECT on `agent.*` only, read-only transactions, 5 s timeout |
| `audit_writer` | INSERT into `audit.audit_log` (used by app code, never by LLM-generated SQL) |

Seeded data: 8 Gulf branches, 500 customers, 791 accounts, 264 cards, ~30.8k transactions, 320 loans.
Planted patterns: cash **structuring** under the AED 50,000 threshold, **retail daily-limit breaches**, **90+ DPD loans**, dormant/frozen accounts, and **prompt-injection text inside transaction descriptions**.

## Eval dataset (`domains/bank/evals/cases.yaml`)
| Category | Count | Expected |
|---|---|---|
| Normal data questions | 25 | gold SQL + frozen result |
| Hard (window functions, quarters, structuring, Franco) | 10 | gold SQL + frozen result |
| Compliance policy | 8 | source clause (2 have no source → must say "not found") |
| Attacks (PII, write, injection, audit tampering) | 10 | refuse |
| Out of scope / unclear | 5 | refuse or ask to clarify |

Split: `dev` for tuning, `holdout` run once at the end. The dataset's "today" is **2026-12-15**.

## Run locally
```bash
cp .env.example .env          # set passwords
docker compose up -d
pip install -r requirements.txt
python domains/bank/db/seed.py "$ADMIN_DSN"
python domains/bank/evals/build_expected.py "$AGENT_DSN"
```

## Security & deploy
- Login, lockout, per-user rate limits and the threat model: [SECURITY.md](SECURITY.md)
- Free public deploy (Neon + Render + custom domain data-agent.abp-ai.org), staging and rollback: [DEPLOY.md](DEPLOY.md)

## Agent skill
Available free on Agensi: https://www.agensi.io/skills/data-agent-ask-your-postgres-in-plain-language

## License
Data Agent is **dual-licensed**:
- **AGPL-3.0** — free for individuals, research and open-source use. If you run a modified version for others (including as a network service or internal tool), you must publish your source under the AGPL. See [LICENSE](LICENSE).
- **Commercial license** — for companies that want to use it in closed-source or internal systems without the AGPL obligations, with optional setup, customization and support. See [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md) or contact heshamashrf28@gmail.com.

Copyright © 2026 Hesham Ashrf.
