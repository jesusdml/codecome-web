# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Users from the web, "My account", sessions and MFA, over the API."""
import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import accounts, main, totp
from app.auth import IDLE_TTL, MAX_FAILS, MAX_PER_USER, SECURE_COOKIE, SESSION_TTL, Auth, hash_password
from tests.test_api import PW

NEW = "a-brand-new-password"
ORIGIN = {"origin": "http://testserver"}
H = hash_password(PW)


class Clock:
    def __init__(self):
        self.t = 1_700_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path, monkeypatch):
    path = tmp_path / "users.json"
    path.write_text(json.dumps({"boss": H, "aud": H}))
    path.chmod(0o600)
    clock = Clock()
    a = Auth({}, now=clock, users_path=path)
    a.reload()
    monkeypatch.setattr(main, "auth", a)
    monkeypatch.setattr(main, "ADMINS", {"boss"})
    return a, path, clock


def client(user="boss", password=PW, **extra):
    c = TestClient(main.app, headers=ORIGIN)
    r = c.post("/api/login", json={"username": user, "password": password, **extra})
    assert r.status_code == 200, r.text
    return c


def code_of(r):
    return r.json()["detail"]["code"]


def proof(**more):
    return {"current_password": PW, **more}


def remove(c, name, **body):
    return c.request("DELETE", f"/api/users/{name}", json=proof(confirm=name, **body))


# --- sessions ---

def test_logout_ends_the_session_even_for_a_copied_cookie(world):
    c = client()
    copy = c.cookies["cc_session"]
    thief = TestClient(main.app, cookies={"cc_session": copy})
    assert thief.get("/api/me").status_code == 200
    c.post("/api/logout")
    assert thief.get("/api/me").status_code == 401


def test_idle_and_absolute_expiry(world):
    _, _, clock = world
    c = client()
    clock.t += IDLE_TTL - 1
    assert c.get("/api/me").status_code == 200
    clock.t += IDLE_TTL + 1
    assert c.get("/api/me").status_code == 401
    c = client()
    for _ in range(SESSION_TTL // 1800 - 1):
        clock.t += 1800
        assert c.get("/api/me").status_code == 200
    clock.t += 1801
    assert c.get("/api/me").status_code == 401


def test_sessions_per_user_are_capped(world):
    a, _, clock = world
    tokens = []
    for _ in range(MAX_PER_USER + 2):
        clock.t += 1
        tokens.append(a.make_token("boss"))
    assert [bool(a.read_token(t)) for t in tokens] == [False, False] + [True] * MAX_PER_USER


def test_a_password_changed_in_the_console_ends_the_session(world):
    _, path, _ = world
    c = client("aud")
    data = json.loads(path.read_text())
    data["aud"] = hash_password(NEW)
    path.write_text(json.dumps(data))
    assert c.get("/api/me").status_code == 401


def test_secure_cookie_has_the_host_prefix(monkeypatch):
    monkeypatch.setattr(main, "auth", Auth({"boss": H}, secure_cookie=True))
    c = TestClient(main.app, base_url="https://testserver")
    r = c.post("/api/login", json={"username": "boss", "password": PW})
    assert r.headers["set-cookie"].startswith(SECURE_COOKIE + "=")
    assert "Secure" in r.headers["set-cookie"] and c.get("/api/me").status_code == 200


def test_an_open_log_stream_stops_when_the_session_is_revoked(world, monkeypatch):
    a, _, _ = world
    token = a.make_token("boss")

    class Request:
        cookies = {"cc_session": token}

        async def is_disconnected(self):
            return False

    monkeypatch.setattr(main.jobs, "get", lambda _id: {"status": "running", "log_path": None})
    monkeypatch.setattr(main, "_log_file", lambda job: None)

    async def go():
        stream = main._log_stream(Request(), 1, 0)
        task = asyncio.ensure_future(stream.__anext__())
        await asyncio.sleep(0.1)
        assert not task.done()
        a.revoke(token)
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(task, 3)

    asyncio.run(go())


# --- users ---

def test_list_has_no_secrets(world):
    r = client().get("/api/users")
    assert "scrypt$" not in r.text
    assert r.json()["users"][1] == {"name": "boss", "admin": True, "admin_source": "unit", "pinned": True,
                                    "mfa": False, "sessions": 1, "you": True, "profile": None, "profile_problem": None}


def test_create_use_and_delete_a_user(world):
    admin = client()
    r = admin.post("/api/users", json=proof(name="new", password=NEW, admin=False))
    assert r.status_code == 201, r.text
    assert code_of(admin.post("/api/users", json=proof(name="new", password=NEW))) == "user_exists"
    new = client("new", NEW)
    assert new.get("/api/me").json()["admin"] is False
    assert new.get("/api/users").status_code == 403
    assert remove(admin, "new").status_code == 200
    assert new.get("/api/me").status_code == 401
    assert admin.get("/api/me").status_code == 200


@pytest.mark.parametrize("body,code", [
    ({"name": "bad name", "password": NEW}, "invalid_user_name"),
    ({"name": "#accounts", "password": NEW}, "invalid_user_name"),
    ({"name": "x", "password": "short"}, "password_too_short"),
    ({"name": "x", "password": "with\ttab-inside-here"}, "password_invalid")])
def test_bad_new_users(world, body, code):
    assert code_of(client().post("/api/users", json=proof(**body))) == code


def test_guards(world, monkeypatch):
    admin = client()
    assert code_of(remove(admin, "boss")) == "cannot_delete_self"
    assert code_of(admin.put("/api/users/boss/admin", json=proof(admin=False))) == "cannot_demote_self"
    assert code_of(admin.put("/api/users/boss/password", json=proof(password=NEW))) == "use_account_page"
    r = admin.request("DELETE", "/api/users/aud", json=proof(confirm="other"))
    assert code_of(r) == "confirm_mismatch"
    assert code_of(remove(admin, "nobody")) == "user_not_found"
    assert admin.put("/api/users/aud/admin", json=proof(admin=True)).status_code == 200
    second = client("aud")
    assert code_of(remove(second, "boss")) == "admin_pinned"
    assert code_of(second.put("/api/users/boss/admin", json=proof(admin=False))) == "admin_pinned"


def test_a_just_demoted_admin_cannot_demote_the_other(world, monkeypatch):
    a, _, _ = world
    monkeypatch.setattr(main, "ADMINS", set())  # everybody is admin until roles are managed
    one, two = client("boss"), client("aud")
    assert one.put("/api/users/aud/admin", json=proof(admin=False)).status_code == 200
    r = two.put("/api/users/boss/admin", json=proof(admin=False))
    assert r.status_code == 403 and a.store.managed


def test_a_demoted_admin_loses_the_rights_at_once(world):
    admin = client()
    admin.put("/api/users/aud/admin", json=proof(admin=True))
    aud = client("aud")
    assert aud.get("/api/users").status_code == 200
    admin.put("/api/users/aud/admin", json=proof(admin=False))
    assert aud.get("/api/users").status_code == 403 and aud.get("/api/me").status_code == 200


def test_reauthentication_is_required_and_counts_towards_the_lockout(world):
    admin = client()
    for _ in range(MAX_FAILS):
        r = admin.post("/api/users", json={"name": "x", "password": NEW, "current_password": "wrong"})
        assert r.status_code == 403 and code_of(r) == "reauth_failed"
    assert admin.post("/api/users", json=proof(name="x", password=NEW)).status_code == 429
    assert admin.get("/api/me").status_code == 200  # still signed in


def test_password_reset_ends_their_sessions(world):
    admin, aud = client(), client("aud")
    assert admin.put("/api/users/aud/password", json=proof(password=NEW)).status_code == 200
    assert aud.get("/api/me").status_code == 401 and admin.get("/api/me").status_code == 200
    client("aud", NEW)


def test_close_sessions(world):
    admin, aud = client(), client("aud")
    assert admin.post("/api/users/aud/sessions/revoke").json() == {"closed": 1}
    assert aud.get("/api/me").status_code == 401


def test_own_password_keeps_this_session_and_ends_the_others(world):
    here, there = client("aud"), client("aud")
    r = here.put("/api/account/password", json=proof(password=NEW))
    assert r.status_code == 200, r.text
    assert here.get("/api/me").status_code == 200 and there.get("/api/me").status_code == 401
    assert here.post("/api/account/sessions/revoke-others").json() == {"closed": 0}


def test_a_poll_during_a_password_change_does_not_sign_out(world, monkeypatch):
    a, _, _ = world
    token = a.make_token("aud")
    seen, original = [], a.revoke_user

    def with_a_request_in_between(user, keep=None):
        reader = threading.Thread(target=lambda: seen.append(a.read_token(token)))
        reader.start()
        reader.join(0.3)
        n = original(user, keep)
        monkeypatch.setattr(a, "revoke_user", original)
        threads.append(reader)
        return n

    threads = []
    monkeypatch.setattr(a, "revoke_user", with_a_request_in_between)
    a.change_keeping(lambda raw: accounts.set_password(raw, "aud", hash_password(NEW)), "aud", token)
    threads[0].join(3)
    assert seen == ["aud"] and a.read_token(token) == "aud"


WRITES = [("post", "/api/users"), ("put", "/api/users/aud/password"), ("put", "/api/users/aud/admin"),
          ("post", "/api/users/aud/mfa/reset"), ("post", "/api/users/aud/sessions/revoke"),
          ("delete", "/api/users/aud"), ("put", "/api/account/password"),
          ("post", "/api/account/sessions/revoke-others"), ("post", "/api/account/mfa/start"),
          ("post", "/api/account/mfa/confirm"), ("post", "/api/account/mfa/disable"),
          ("post", "/api/account/mfa/recovery")]


@pytest.mark.parametrize("method,path", WRITES)
def test_changes_need_a_matching_origin_and_a_session(world, method, path):
    c = client()
    del c.headers["origin"]
    assert code_of(c.request(method, path, json={})) == "origin_not_allowed"
    r = c.request(method, path, json={}, headers={"origin": "http://elsewhere.example"})
    assert code_of(r) == "origin_not_allowed"
    assert TestClient(main.app, headers=ORIGIN).request(method, path, json={}).status_code == 401


# --- MFA ---

def enrol(c, clock):
    r = c.post("/api/account/mfa/start", json=proof())
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = c.post("/api/account/mfa/confirm", json={"code": totp.code_at(secret, int(clock.t) // 30)})
    assert r.status_code == 200, r.text
    clock.t += 90
    return secret, r.json()["recovery_codes"]


def now_code(secret, clock):
    return totp.code_at(secret, int(clock.t) // 30)


def login(**body):
    return TestClient(main.app).post("/api/login", json={"username": "aud", "password": PW, **body})


def test_enrolment_changes_nothing_until_a_code_proves_it(world):
    a, path, _ = world
    c = client("aud")
    c.post("/api/account/mfa/start", json=proof())
    r = c.post("/api/account/mfa/confirm", json={"code": "000000x"})
    assert code_of(r) == "bad_code" and a.store.totp("aud") is None
    assert "totp" not in path.read_text()
    assert code_of(client("aud").post("/api/account/mfa/confirm", json={"code": "123456"})) == "mfa_not_started"


def test_sign_in_with_mfa(world):
    a, path, clock = world
    here, there = client("aud"), client("aud")
    secret, recovery = enrol(here, clock)
    assert here.get("/api/me").json() == {"user": "aud", "admin": False, "mfa": True, "recovery_left": 10,
                                         "sessions": 1, "confirmed": False}
    assert there.get("/api/me").status_code == 401
    for _ in range(MAX_FAILS + 1):  # asking for the code is not a failure
        assert code_of(login()) == "mfa_required"
    assert code_of(login(code="000000")) == "bad_code"
    good = now_code(secret, clock)
    assert login(code=good).status_code == 200
    assert code_of(login(code=good)) == "bad_code"  # never twice
    assert login(code=recovery[0].lower()).status_code == 200
    assert code_of(login(code=recovery[0])) == "bad_code"
    assert len(a.store.recovery("aud")) == 9
    assert code_of(login(password="wrong")) == "bad_credentials"
    stored = path.read_text()
    assert secret in stored and recovery[1] not in stored
    assert secret not in here.get("/api/me").text + client("boss").get("/api/users").text


def test_wrong_codes_lock_the_account(world):
    _, _, clock = world
    secret, _ = enrol(client("aud"), clock)
    for _ in range(MAX_FAILS):
        assert code_of(login(code="000000")) == "bad_code"
    assert login(code=now_code(secret, clock)).status_code == 429


def test_actions_ask_for_the_code_too(world):
    _, _, clock = world
    admin = client()
    secret, _ = enrol(admin, clock)
    r = admin.post("/api/users", json=proof(name="x", password=NEW))
    assert r.status_code == 403 and code_of(r) == "mfa_required"
    r = admin.post("/api/users", json=proof(name="x", password=NEW, code=now_code(secret, clock)))
    assert r.status_code == 201, r.text


def test_disable_new_codes_and_admin_reset(world):
    a, _, clock = world
    aud = client("aud")
    secret, old = enrol(aud, clock)
    r = aud.post("/api/account/mfa/recovery", json=proof(code=now_code(secret, clock)))
    assert len(r.json()["recovery_codes"]) == 10 and r.json()["recovery_codes"] != old
    assert code_of(login(code=old[0])) == "bad_code"
    assert aud.post("/api/account/mfa/disable", json=proof(code=r.json()["recovery_codes"][0])).status_code == 200
    assert a.store.totp("aud") is None and a.store.recovery("aud") == []
    enrol(aud, clock)
    assert client().post("/api/users/aud/mfa/reset", json=proof()).status_code == 200
    assert aud.get("/api/me").status_code == 401 and login().status_code == 200


# ---- the ten-minute confirmation, only for managing other accounts

def test_a_recent_proof_is_enough_to_manage_others_for_ten_minutes(world):
    _, _, clock = world
    admin = client()
    new = {"name": "one", "password": NEW}
    r = admin.post("/api/users", json=new)
    assert r.status_code == 403 and code_of(r) == "reauth_needed"
    assert admin.post("/api/users", json=proof(**new)).status_code == 201
    assert admin.get("/api/me").json()["confirmed"] is True
    assert admin.post("/api/users", json={"name": "two", "password": NEW}).status_code == 201
    clock.t += 601  # not extended by using it
    r = admin.post("/api/users", json={"name": "three", "password": NEW})
    assert r.status_code == 403 and code_of(r) == "reauth_needed"


def test_the_confirmation_never_covers_ones_own_credentials_or_another_session(world):
    admin = client()
    assert admin.post("/api/users", json=proof(name="one", password=NEW)).status_code == 201
    for method, path, body in [("put", "/api/account/password", {"password": NEW}),
                               ("post", "/api/account/mfa/start", {})]:
        r = getattr(admin, method)(path, json=body)
        assert r.status_code == 403 and code_of(r) == "reauth_needed", path
    other = client()
    r = other.post("/api/users", json={"name": "two", "password": NEW})
    assert r.status_code == 403 and code_of(r) == "reauth_needed"
    assert admin.put("/api/account/password", json=proof(password=NEW)).status_code == 200
    assert admin.get("/api/me").json()["confirmed"] is False  # new credentials, prove them again
