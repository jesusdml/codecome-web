# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import COOKIE, MAX_FAILS, Auth, hash_password
from tests.test_api import FIX, PW  # noqa: F401
from app.itemdb import ItemDB


def make(monkeypatch, now=None):
    a = Auth({"ana": hash_password(PW)}, b"k" * 32, **({"now": now} if now else {}))
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", a)
    return TestClient(main.app), a


@pytest.mark.parametrize("path", ["/api/findings", "/api/findings/CC-0001", "/api/me"])
def test_requires_login(monkeypatch, path):
    c, _ = make(monkeypatch)
    assert c.get(path).status_code == 401


def test_health_and_index_public(monkeypatch):
    c, _ = make(monkeypatch)
    assert c.get("/api/health").status_code == 200
    assert c.get("/").status_code == 200


def test_login_ok_sets_secure_cookie_flags(monkeypatch):
    c, _ = make(monkeypatch)
    r = c.post("/api/login", json={"username": "ana", "password": PW})
    h = r.headers["set-cookie"].lower()
    assert "httponly" in h and "samesite=strict" in h
    assert c.get("/api/me").json() == {"user": "ana"}


def test_wrong_password_and_unknown_user(monkeypatch):
    c, _ = make(monkeypatch)
    assert c.post("/api/login", json={"username": "ana", "password": "mala"}).status_code == 401
    assert c.post("/api/login", json={"username": "nadie", "password": PW}).status_code == 401


def test_lockout_after_failures(monkeypatch):
    c, _ = make(monkeypatch)
    for _ in range(MAX_FAILS):
        c.post("/api/login", json={"username": "ana", "password": "mala"})
    r = c.post("/api/login", json={"username": "ana", "password": PW})
    assert r.status_code == 429


def test_lockout_expires(monkeypatch):
    t = [1000.0]
    c, _ = make(monkeypatch, now=lambda: t[0])
    for _ in range(MAX_FAILS):
        c.post("/api/login", json={"username": "ana", "password": "mala"})
    t[0] += 301
    assert c.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200


def test_per_ip_lockout_defeats_unique_username_flood(monkeypatch):
    # CC-0005: the per-(ip,user) key is attacker-controlled (a fresh username per request never
    # repeats), so a flood of distinct usernames from one IP must still get capped by IP alone.
    from app.auth import IP_MAX_FAILS
    c, a = make(monkeypatch)
    for i in range(IP_MAX_FAILS):
        assert c.post("/api/login", json={"username": f"nobody{i}", "password": "x"}).status_code == 401
    r = c.post("/api/login", json={"username": "ana", "password": PW})
    assert r.status_code == 429  # a never-before-seen username is now locked out too
    assert len(a._fails) > 0 and len(a._ip_fails) > 0


def test_fails_table_is_swept_once_entries_expire(monkeypatch):
    # CC-0005: previously _fails grew forever (never evicted). Once a table passes MAX_TRACKED
    # and some entries' lockout window has elapsed, those stale entries must be dropped.
    from app.auth import MAX_TRACKED
    t = [1000.0]
    _, a = make(monkeypatch, now=lambda: t[0])
    for i in range(MAX_TRACKED + 50):
        a._fail("1.2.3.4", f"u{i}")
    before = len(a._fails)
    t[0] += 301  # every entry above is now past its LOCKOUT_S window
    a._fail("1.2.3.4", "trigger-a-sweep")
    assert len(a._fails) < before  # swept, not left to grow forever


def test_non_ascii_cookie_signature_is_rejected_not_a_500(monkeypatch):
    # CC-0005 hardening note: a client-controlled non-ASCII cookie signature must not raise
    # TypeError inside hmac.compare_digest(str, str). Exercised at the Auth level: the HTTP test
    # client itself refuses to send a non-ASCII header, same as a real browser would - the
    # vulnerable byte arrives already decoded as a Latin-1-range str by the ASGI server.
    _, a = make(monkeypatch)
    tok = a.make_token("ana")
    payload, _ = tok.rsplit(".", 1)
    assert a.read_token(payload + ".ééé") is None  # must not raise


def test_tampered_cookie_rejected(monkeypatch):
    c, a = make(monkeypatch)
    tok = a.make_token("ana")
    c.cookies.set(COOKIE, tok[:-1] + ("0" if tok[-1] != "0" else "1"))
    assert c.get("/api/me").status_code == 401


def test_cookie_signed_with_other_key_rejected(monkeypatch):
    c, _ = make(monkeypatch)
    other = Auth({"ana": "x"}, b"z" * 32)
    c.cookies.set(COOKIE, other.make_token("ana"))
    assert c.get("/api/me").status_code == 401


def test_expired_session(monkeypatch):
    t = [1000.0]
    c, a = make(monkeypatch, now=lambda: t[0])
    c.post("/api/login", json={"username": "ana", "password": PW})
    t[0] += 9 * 3600
    assert c.get("/api/me").status_code == 401


def test_logout_clears_session(monkeypatch):
    c, _ = make(monkeypatch)
    c.post("/api/login", json={"username": "ana", "password": PW})
    c.post("/api/logout")
    assert c.get("/api/me").status_code == 401


def test_login_requires_json_body(monkeypatch):
    c, _ = make(monkeypatch)
    r = c.post("/api/login", data="username=ana&password=x",
               headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422


def test_security_headers(monkeypatch):
    c, _ = make(monkeypatch)
    h = c.get("/").headers
    assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in h["content-security-policy"]


def test_no_openapi_exposed(monkeypatch):
    c, _ = make(monkeypatch)
    assert c.get("/openapi.json").status_code == 404 and c.get("/docs").status_code == 404


def test_a_user_added_while_the_web_runs_can_sign_in(tmp_path, monkeypatch):
    import json
    from app.auth import Auth, hash_password
    path = tmp_path / "users.json"
    monkeypatch.setenv("CODECOME_USERS", str(path))
    a = Auth.from_env(tmp_path)
    assert not a.check_login("1.2.3.4", "second", "a-long-password-1")
    path.write_text(json.dumps({"second": hash_password("a-long-password-1")}))
    assert a.check_login("1.2.3.4", "second", "a-long-password-1")
    token = a.make_token("second")
    path.write_text("{not json")  # half-written: keep what was loaded
    assert a.read_token(token) == "second"
