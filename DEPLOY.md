# Deploy (step 9) — free: Neon (Postgres) + Streamlit Community Cloud

Result: a public link with a login page. Nothing secret lives in the repo.

## 1. Database on Neon (5 min)
1. Sign up at neon.tech (GitHub login is fine) → **New project** → region close to you (e.g. Frankfurt).
2. Copy the connection string (Dashboard → **Connect**). It looks like
   `postgresql://neondb_owner:...@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`.
3. In VS Code, open the project folder → **Terminal → New Terminal**, then:
   ```bash
   pip install -r requirements.txt
   python scripts/setup_cloud_db.py "<the Neon connection string>"
   ```
   It prints `AGENT_DSN` and `AUDIT_DSN`. Keep that terminal open for step 3.

## 2. Users
```bash
python scripts/hash_password.py hesham
python scripts/hash_password.py demo        # optional second user for recruiters
```
Each prints `name:pbkdf2_sha256$...`. Join them with a comma.

## 3. App on Streamlit Community Cloud
1. share.streamlit.io → sign in with GitHub → **Create app** → repo `HeshamAshrf93/data-agent`,
   branch `main`, file `app/streamlit_app.py`.
2. **Advanced settings → Secrets**, paste (TOML):
   ```toml
   AGENT_DSN = "postgresql://agent_ro:...?sslmode=require"
   AUDIT_DSN = "postgresql://audit_writer:...?sslmode=require"
   APP_USERS = "hesham:pbkdf2_sha256$...,demo:pbkdf2_sha256$..."
   DOMAIN = "bank"
   AS_OF_DATE = "2026-12-15"
   ASK_RATE_LIMIT = "20/3600"
   LLM_MODEL = "anthropic:claude-haiku-5-5"
   ANTHROPIC_API_KEY = "sk-ant-..."
   ```
   (Without an LLM key the Dashboard still works; only **Ask** needs it.)
3. **Deploy**. Open the link → sign in.

## Staging → production
- **Staging** = a second Streamlit app from a `staging` branch, pointing at a Neon **branch** of the same project
  (Neon → Branches → Create). Test there first.
- **Production** = `main`. Merge only after CI is green.

## Rollback
Streamlit Cloud redeploys on every push to `main`. To roll back: `git revert <bad merge>` and push
(or in GitHub: open the PR → **Revert**). Neon keeps point-in-time restore for the database.

## After deploy
- Set a spending limit on your LLM provider account.
- Never put `ADMIN_DSN` in the app secrets.
