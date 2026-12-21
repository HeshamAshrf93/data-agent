"""Step 8 — login + rate limits (stdlib only, no extra dependencies).

Users come from the APP_USERS secret, never from the code:
    APP_USERS="hesham:pbkdf2_sha256$200000$<salt_hex>$<hash_hex>,reviewer:pbkdf2_sha256$..."
Make a hash with:  python scripts/hash_password.py

AUTH_DISABLED=1 skips login — only for local development on 127.0.0.1.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque

ALGO = "pbkdf2_sha256"
ITERATIONS = 200_000


def hash_password(password: str, *, iterations: int = ITERATIONS, salt: bytes | None = None) -> str:
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"{ALGO}${iterations}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt_hex, hash_hex = stored.split("$")
        if algo != ALGO:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(it))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def load_users(raw: str | None = None) -> dict[str, str]:
    raw = os.getenv("APP_USERS", "") if raw is None else raw
    users: dict[str, str] = {}
    for item in filter(None, (p.strip() for p in raw.split(","))):
        name, _, h = item.partition(":")
        if name and h:
            users[name.strip().lower()] = h.strip()
    return users


def auth_disabled() -> bool:
    return os.getenv("AUTH_DISABLED", "") == "1"


def demo_mode() -> bool:
    """PUBLIC_DEMO=1: anyone can try it without a login — only for synthetic demo data."""
    return os.getenv("PUBLIC_DEMO", "") == "1"


def demo_limits() -> tuple[tuple[int, int], tuple[int, int]]:
    """(per visitor, whole site): DEMO_RATE_LIMIT="10/3600", DEMO_GLOBAL_LIMIT="150/3600"."""
    def parse(var, default):
        try:
            n, w = os.getenv(var, default).split("/")
            return max(1, int(n)), max(1, int(w))
        except ValueError:
            n, w = default.split("/")
            return int(n), int(w)
    return parse("DEMO_RATE_LIMIT", "10/3600"), parse("DEMO_GLOBAL_LIMIT", "150/3600")


class RateLimiter:
    """Sliding window per key, in memory (one app process). Thread-safe."""

    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, q: deque, now: float):
        while q and now - q[0] > self.window:
            q.popleft()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            self._prune(q, now)
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def retry_after(self, key: str, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            self._prune(q, now)
            return 0 if len(q) < self.limit else int(self.window - (now - q[0])) + 1


class LoginGuard:
    """Locks a username after `max_fails` wrong passwords within `window_s`."""

    def __init__(self, max_fails: int = 5, window_s: int = 900):
        self._fails = RateLimiter(max_fails, window_s)

    def locked(self, user: str, now: float | None = None) -> int:
        return self._fails.retry_after(user.lower(), now)

    def check(self, user: str, password: str, users: dict[str, str], now: float | None = None) -> str | None:
        """Returns the normalized username on success, None on failure (and records the failure)."""
        user = user.strip().lower()
        if self.locked(user, now):
            return None
        stored = users.get(user)
        # always run a hash so a missing user takes the same time as a wrong password
        ok = verify_password(password, stored or f"{ALGO}${ITERATIONS}${'00' * 16}${'00' * 32}")
        if ok and stored:
            return user
        self._fails.allow(user, now)
        return None


def ask_limit() -> tuple[int, int]:
    """ASK_RATE_LIMIT="20/3600" → 20 questions per user per hour (default)."""
    raw = os.getenv("ASK_RATE_LIMIT", "20/3600")
    try:
        n, w = raw.split("/")
        return max(1, int(n)), max(1, int(w))
    except ValueError:
        return 20, 3600
