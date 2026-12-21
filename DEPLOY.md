# Deploy (step 9) — free: Neon (Postgres) + Render (app) + your domain

Result: **https://data-agent.abp-ai.org** with a login page. Nothing secret lives in the repo.
(Streamlit Community Cloud can't use a custom domain, so the app runs on Render.)

## 1. Database on Neon
1. neon.tech → New project → region **AWS Europe (Frankfurt)** → copy the connection string.
2. VS Code terminal in the project folder:
   ```bash
   pip install -r requirements.txt
   python scripts/setup_cloud_db.py "<Neon connection string>"
   ```
   It prints `AGENT_DSN` and `AUDIT_DSN`. (Local only: `python scripts/fill_env.py` writes them into `.env`.)

## 2. Users (only if PUBLIC_DEMO is off)
The Render blueprint ships as a **public demo** (`PUBLIC_DEMO=1`): no login, synthetic data only,
10 questions per visitor/hour and 150 per hour for the whole site. Never turn it on with real data.
For a private deployment set `PUBLIC_DEMO=0` and add `APP_USERS`:
```bash
python scripts/hash_password.py hesham
python scripts/hash_password.py demo       # optional: a login for recruiters
```
Join the printed lines with a comma → `APP_USERS`.

## 3. Free LLM keys (fallback chain — at least one, ideally all)
| Provider | Key page | Env var |
|---|---|---|
| Google AI Studio (Gemini) | aistudio.google.com → Get API key | `GOOGLE_API_KEY` |
| Groq | console.groq.com/keys | `GROQ_API_KEY` |
| Cerebras | cloud.cerebras.ai → API keys | `CEREBRAS_API_KEY` |
| Mistral (API is pay-as-you-go now, not free — optional) | console.mistral.ai → API keys | `MISTRAL_API_KEY` |
| OpenRouter (+ `openrouter/free` random free model) | openrouter.ai/keys | `OPENROUTER_API_KEY` |
| Requesty (200 free requests/day) | requesty.ai → API keys; add `requesty:<free model id>` to `LLM_MODELS` | `REQUESTY_API_KEY` |

`LLM_MODELS` lists them in order; when one is rate-limited or down, the next answers. Free tiers may use
prompts for training — fine for the synthetic demo, not for real customer data.

## 4. App on Render
1. render.com → sign in with GitHub → **New → Blueprint** → repo `HeshamAshrf93/data-agent` → it reads `render.yaml`.
2. Fill the secret values it asks for: `AGENT_DSN`, `AUDIT_DSN`, `APP_USERS`, and the LLM keys you have.
3. **Apply**. First build takes a few minutes; then open `https://data-agent-xxxx.onrender.com` and sign in.
   The free plan sleeps when idle, so the first visit after a while takes longer to wake up.

## 5. Your domain (Namecheap → abp-ai.org)
1. Render → the service → **Settings → Custom Domains → Add** → `data-agent.abp-ai.org`.
2. Namecheap → Domain List → abp-ai.org → **Manage → Advanced DNS → Add new record**:
   `CNAME` · Host `data-agent` · Value `<your-service>.onrender.com` · TTL Automatic.
3. Back in Render → **Verify**. Render issues the HTTPS certificate automatically.

## Staging → production
- **Staging** = a second Render service from a `staging` branch, pointing at a Neon **branch** of the same project
  (`staging-data-agent.abp-ai.org`). Test there first. **Production** = `main`, merged only after CI is green.

## Rollback
Render redeploys on every push to `main`; in the dashboard **Events → pick an earlier deploy → Rollback**,
or `git revert <bad merge>` and push. Neon keeps point-in-time restore for the database.

## After deploy
- Rotate the Neon owner password if it was ever shared, then never put `ADMIN_DSN` in Render.
- Set spending limits on any paid provider account.
