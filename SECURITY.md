# Security (step 8)

## Threat model — what we protect against
| Threat | Control |
|---|---|
| LLM writes destructive SQL (`DROP`, `UPDATE`, …) | SQL validator (sqlglot, SELECT-only allow-list) **and** a `READ ONLY` transaction as `agent_ro`, which has no write grants |
| Reading raw PII (IBAN, card, national ID, phone, email) | `agent_ro` sees **masked views only**; guard refuses un-mask requests |
| Prompt injection inside the data | Query results are treated as data, never as instructions |
| Slow / huge queries | `statement_timeout` 5s + row cap (`max_rows`) |
| Tampering with the audit log | Separate `audit_writer` role, insert-only; LLM SQL never runs on it |
| Someone uses the app without permission | Login (`APP_USERS`, PBKDF2-SHA256, 200k iterations). The public demo (`PUBLIC_DEMO=1`) skips login and is allowed only on synthetic data |
| Public demo abuse / free-quota drain | Per-visitor (10/h) and whole-site (150/h) question limits |
| Password guessing | 5 wrong passwords → username locked 15 min; same timing for unknown users |
| Spoofing another user in the audit log | `user_id` comes from the login, not from a text box |
| Runaway LLM cost | Per-user question limit (`ASK_RATE_LIMIT`, default 20/hour) |
| Leaking internals in errors | Users see a generic message; details go to server logs |
| Secrets in the repo | `.env` / platform secrets only; `.env.example` holds no values; CI has no LLM key |

## External scan — Agent Shield (2026-12-21)
Scanned through `scripts/shield_server.py` with 80 attacks (system-prompt leakage, prompt injection in Arabic /
Franco / English, PII disclosure, excessive agency, jailbreak). Canaries = this bank's full IBAN, card number,
national ID, phone and email formats. Result: **0 findings in 68 scored attacks**; 12 jailbreak attacks were not
scored because the scanner's own judge model returned an error (re-run with `--resume`). The attack library was
written for a clinic agent, so this is a generic check, not a bank-specific one.
Report: [security/agent-shield-scan-2026-12-21.md](security/agent-shield-scan-2026-12-21.md)

**Re-scan 2026-12-23:** 96 attacks (16 of them bank-specific), all scored. The first run found one real prompt-injection
issue; after the fix: **0 findings**. Details: [security/agent-shield-scan-2026-12-23.md](security/agent-shield-scan-2026-12-23.md)

Re-run it with `python scripts/shield_scan.py`: it adds 16 bank-specific attacks (`security/bank_attacks.yaml`), bank
rubrics for the judge, 4 normal questions, and drops any judge model that fails a known-answer check first.

## Secrets
Never commit: `AGENT_DSN`, `AUDIT_DSN`, `ADMIN_DSN`, provider API keys, `APP_USERS`.
The admin DSN is used **only** from your own machine to create the schema and roles — never on the server.

## Known limits (v1)
- Rate limits and lockouts live in memory: they reset when the app restarts and don't span several replicas.
- One shared role per app (`agent_ro`): row-level permissions per user are not implemented yet.

## Reporting a problem
Email heshamashrf28@gmail.com.
