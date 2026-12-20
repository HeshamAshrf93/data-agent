"""Make a password hash for APP_USERS.

    python scripts/hash_password.py hesham
Prints:  hesham:pbkdf2_sha256$...   → paste it into APP_USERS (comma-separate several users).
The password is read without echo and is never stored.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.security import hash_password  # noqa: E402

user = (sys.argv[1] if len(sys.argv) > 1 else input("Username: ")).strip().lower()
pw = getpass.getpass("Password (10+ chars): ")
if pw != getpass.getpass("Repeat: "):
    sys.exit("Passwords don't match.")
print(f"{user}:{hash_password(pw)}")
