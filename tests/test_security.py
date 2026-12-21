import pytest

from agent.security import LoginGuard, RateLimiter, hash_password, load_users, verify_password


def test_hash_roundtrip_and_wrong_password():
    h = hash_password("correct horse battery", iterations=1000)
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong password!!", h)


def test_short_password_rejected():
    with pytest.raises(ValueError):
        hash_password("short")


def test_garbage_hash_never_verifies():
    assert not verify_password("anything123", "not-a-hash")
    assert not verify_password("anything123", "md5$1$00$00")


def test_load_users_parses_and_normalizes():
    h = hash_password("long enough pw", iterations=1000)
    users = load_users(f" Hesham:{h} , bad-entry, reviewer:{h}")
    assert set(users) == {"hesham", "reviewer"}


def test_rate_limiter_window():
    rl = RateLimiter(limit=2, window_s=60)
    assert rl.allow("u", now=0) and rl.allow("u", now=1)
    assert not rl.allow("u", now=2)
    assert rl.retry_after("u", now=2) > 0
    assert rl.allow("u", now=62)          # first hit expired
    assert rl.allow("other", now=2)       # per-user


def test_login_guard_locks_after_failures():
    users = {"hesham": hash_password("long enough pw", iterations=1000)}
    g = LoginGuard(max_fails=3, window_s=900)
    for t in range(3):
        assert g.check("hesham", "wrong-password", users, now=t) is None
    # locked: even the right password fails until the window passes
    assert g.check("hesham", "long enough pw", users, now=10) is None
    assert g.check("HESHAM", "long enough pw", users, now=1000) == "hesham"


def test_unknown_user_fails():
    g = LoginGuard()
    assert g.check("nobody", "whatever-pass", {}) is None


def test_demo_limits_parse(monkeypatch):
    from agent.security import demo_limits, demo_mode
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    monkeypatch.setenv("DEMO_RATE_LIMIT", "5/60")
    monkeypatch.setenv("DEMO_GLOBAL_LIMIT", "bad")
    assert demo_mode()
    assert demo_limits() == ((5, 60), (150, 3600))
