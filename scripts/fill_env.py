"""Give agent_ro / audit_writer new random passwords and write AGENT_DSN / AUDIT_DSN into .env.

    python scripts/fill_env.py "<admin connection string>"
Nothing is printed except a confirmation; the admin DSN is not saved.
"""
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

ENV = Path(__file__).resolve().parent.parent / ".env"


def dsn_for(admin: str, user: str, pw: str) -> str:
    u = urlsplit(admin)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"{user}:{pw}@{host}", u.path, u.query, ""))


def set_line(text: str, key: str, value: str) -> str:
    line = f"{key}={value}"
    pat = re.compile(rf"(?m)^{key}=.*$")
    return pat.sub(lambda _: line, text) if pat.search(text) else text.rstrip("\n") + "\n" + line + "\n"


if len(sys.argv) > 1:
    admin = sys.argv[1]
else:
    from dotenv import dotenv_values
    admin = dotenv_values(ENV).get("ADMIN_DSN", "")
    if "neon.tech" not in admin:
        sys.exit("Pass the admin DSN, or set ADMIN_DSN in .env")
pws = {r: secrets.token_urlsafe(24) for r in ("agent_ro", "audit_writer")}
with psycopg.connect(admin, autocommit=True) as conn:
    for role, pw in pws.items():
        conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)))
text = ENV.read_text(encoding="utf-8")
text = set_line(text, "AGENT_DSN", dsn_for(admin, "agent_ro", pws["agent_ro"]))
text = set_line(text, "AUDIT_DSN", dsn_for(admin, "audit_writer", pws["audit_writer"]))
ENV.write_text(text, encoding="utf-8")
with psycopg.connect(dsn_for(admin, "agent_ro", pws["agent_ro"])) as c:
    n = c.execute("select count(*) from agent.accounts").fetchone()[0] if c.execute(
        "select to_regclass('agent.accounts')").fetchone()[0] else "?"
print(f".env updated (AGENT_DSN, AUDIT_DSN). agent_ro login OK, accounts visible: {n}")
