"""One-time setup of a cloud Postgres (e.g. Neon) for the bank demo — run from YOUR machine, never on the server.

    python scripts/setup_cloud_db.py "postgresql://<admin>:<pw>@<host>/<db>?sslmode=require"

Creates the schema, masked views and the two limited roles, gives the roles strong random
passwords, seeds the synthetic data, and prints AGENT_DSN / AUDIT_DSN to paste into the app's secrets.
The admin DSN is not saved anywhere.
"""
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "domains" / "bank" / "db"


def dsn_for(admin_dsn: str, user: str, pw: str) -> str:
    u = urlsplit(admin_dsn)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"{user}:{pw}@{host}", u.path, u.query, ""))


def main(admin_dsn: str):
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        for f in ("01_schema.sql", "02_views_roles.sql"):
            print(f"running {f} …")
            conn.execute((DB / f).read_text(encoding="utf-8"))
        pws = {r: secrets.token_urlsafe(24) for r in ("agent_ro", "audit_writer")}
        for role, pw in pws.items():
            conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)))
    print("seeding synthetic data …")
    subprocess.run([sys.executable, str(DB / "seed.py"), admin_dsn], check=True)
    print("\nDone. Paste these into the app's secrets (keep them private):\n")
    print(f'AGENT_DSN = "{dsn_for(admin_dsn, "agent_ro", pws["agent_ro"])}"')
    print(f'AUDIT_DSN = "{dsn_for(admin_dsn, "audit_writer", pws["audit_writer"])}"')


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
