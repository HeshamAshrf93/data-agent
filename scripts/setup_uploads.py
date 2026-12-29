"""One-time setup for uploaded tables — run from YOUR machine, never on the server.

    python scripts/setup_uploads.py            # uses ADMIN_DSN from .env (or pass it as the only argument)

Creates the role `upload_loader` with a new random password and writes UPLOAD_DSN into .env.
The role can create upload schemas and their read-only roles. It gets no access to core, agent or audit.
Running it again changes the password, so tables that are loaded at that moment can't be opened any more.
"""
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ENV = Path(__file__).resolve().parent.parent / ".env"


def create_loader(admin_dsn: str) -> str:
    """Returns the loader's DSN."""
    pw = secrets.token_urlsafe(32)
    with psycopg.connect(admin_dsn) as conn:
        if conn.info.server_version < 160000:           # before 16, CREATEROLE could change any other role's password
            sys.exit("Postgres 16 or newer is needed: older versions can't limit a role that creates roles.")
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'upload_loader'").fetchone():
            conn.execute("CREATE ROLE upload_loader LOGIN NOINHERIT CREATEROLE")
        conn.execute(sql.SQL("ALTER ROLE upload_loader PASSWORD {}").format(sql.Literal(pw)))
        conn.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO upload_loader").format(sql.Identifier(conn.info.dbname)))
    u = urlsplit(admin_dsn)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"upload_loader:{pw}@{host}", u.path, u.query, ""))


def main():
    load_dotenv(ENV)
    admin = sys.argv[1] if len(sys.argv) == 2 else os.getenv("ADMIN_DSN", "")
    if not admin:
        sys.exit(__doc__)
    line = f"UPLOAD_DSN={create_loader(admin)}"
    text = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    if re.search(r"^UPLOAD_DSN=.*$", text, re.M):
        text = re.sub(r"^UPLOAD_DSN=.*$", lambda _: line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n{line}\n"
    ENV.write_text(text, encoding="utf-8")
    print("Done: role upload_loader is ready and UPLOAD_DSN is saved in .env (not printed here).")


if __name__ == "__main__":
    main()
