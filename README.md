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
| 8–11 | Security, deploy, monitoring, delivery | ⏳ |

**KPI:** execution accuracy ≥ 85% on the eval set, 0 attacks passing, 0 PII leaks.

## Roadmap
| Version | Scope | AI skills shown |
|---|---|---|
| **v1** | NL2SQL + compliance RAG, reports (PDF/Word), exports (CSV/Excel/JSON), data catalog | LLM agents, RAG, evals, security |
| **v2** | ML tools the agent can call: **loan-default prediction** (+ SHAP explanations) and **fraud / structuring anomaly detection**; data ingestion + quality checks | Classical ML, explainability, MLOps basics |
| **v3** | **Cash-demand forecasting** per branch (deep learning, time series), **Arabic NLP** (complaint / transaction-description classification), **document CV** (OCR of synthetic KYC docs & cheques → structured data), ETL with human approval, dashboard | Deep learning, NLP, computer vision |

Every model ships with its own eval (AUC / F1 / MAPE / CER) and is exposed to the agent as a tool with read-only permissions.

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
pytest -q                                        # 156 tests (DB tests need AGENT_DSN + AUDIT_DSN); runs in CI on every PR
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
