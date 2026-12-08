# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import Auth, hash_password
from app.itemdb import ItemDB
from app.jobs import JobDB
from tests.conftest import complete_profiles
from tests.test_api import FIX, PW

CHALLENGE = {"challenge": "thursday"}  # Emergency Stop: fixed by the autouse fixture below
_REAL_TODAY_DAY_NAMES = main._today_day_names  # captured before the autouse fixture patches it


@pytest.fixture(autouse=True)
def _fixed_challenge(monkeypatch):
    monkeypatch.setattr(main, "_today_day_names", lambda: {"thursday"})


@pytest.fixture()
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main, "profiles", complete_profiles(tmp_path))
    (tmp_path / "logs").mkdir()
    cl = TestClient(main.app)
    assert cl.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    return cl


def test_jobs_require_login(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "auth", Auth({"ana": "x"}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "j.db"))
    cl = TestClient(main.app)
    assert cl.get("/api/jobs").status_code == 401
    assert cl.post("/api/jobs", json={"action": "phase-1"}).status_code == 401
    assert cl.get("/api/jobs/1/log").status_code == 401


def test_create_list_get(c):
    r = c.post("/api/jobs", json={"action": "phase-1"})
    assert r.status_code == 201
    jid = r.json()["id"]
    d = c.get("/api/jobs").json()
    assert d["jobs"][0]["id"] == jid and d["jobs"][0]["requested_by"] == "ana"
    assert "phase-6" in d["actions"] and d["worker"]["alive"] is False
    assert c.get(f"/api/jobs/{jid}").json()["job"]["status"] == "queued"
    assert c.get("/api/jobs/999").status_code == 404


@pytest.mark.parametrize("body", [
    {"action": "rm -rf /"}, {"action": "phase-9"}, {"action": "phase-4"},
    {"action": "phase-4", "finding": "CC-1;ls"}, {"action": "phase-4", "finding": "CC-9999"},
    {"action": "phase-5", "finding": "CC-0001"}, {"action": "phase-1", "finding": "CC-0001"},
])
def test_create_rejects_bad_requests(c, body):
    assert c.post("/api/jobs", json=body).status_code == 400


def test_create_finding_phase_ok_and_duplicate(c):
    assert c.post("/api/jobs", json={"action": "phase-4", "finding": "CC-0001"}).status_code == 201
    assert c.post("/api/jobs", json={"action": "phase-4", "finding": "CC-0001"}).status_code == 409


def test_momentary_finding_busy_self_heals_without_a_409(c, monkeypatch):
    # The avoidable-409 fix: launch_reasons sees a sub-second-stale snapshot where a DIFFERENT
    # job for the same finding is still "running" right as it is about to close. A launch right
    # at that handoff should retry briefly and succeed, not bounce with a needless 409.
    monkeypatch.setattr(main.time, "sleep", lambda s: None)  # keep the test fast
    with main.jobs._conn() as cx:
        cx.execute("INSERT INTO jobs(action,finding,status,requested_by,created_at) VALUES(?,?,?,?,?)",
                   ("phase-4", "CC-0002", "running", "ana", 1.0))
    real_list_jobs, calls = main.jobs.list_jobs, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) >= 3:  # simulate the busy job finally closing, right before the 3rd check
            with main.jobs._conn() as cx:
                cx.execute("UPDATE jobs SET status='done' WHERE action='phase-4' AND finding='CC-0002'")
        return real_list_jobs(*a, **kw)

    monkeypatch.setattr(main.jobs, "list_jobs", flaky)
    r = c.post("/api/jobs", json={"action": "phase-5", "finding": "CC-0002"})  # CC-0002 is CONFIRMED
    assert r.status_code == 201 and len(calls) >= 3


def test_genuinely_busy_finding_still_gets_a_409(c, monkeypatch):
    # The retry must not mask a finding that is actually, persistently busy.
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    with main.jobs._conn() as cx:
        cx.execute("INSERT INTO jobs(action,finding,status,requested_by,created_at) VALUES(?,?,?,?,?)",
                   ("phase-4", "CC-0002", "running", "ana", 1.0))
    r = c.post("/api/jobs", json={"action": "phase-5", "finding": "CC-0002"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "launch_blocked"
    assert r.json()["detail"]["params"]["reasons"] == [{"code": "finding_busy", "params": {"id": 1, "action": "phase-4"}}]


def test_cross_origin_post_blocked(c):
    r = c.post("/api/jobs", json={"action": "phase-1"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = c.post("/api/jobs", json={"action": "phase-1"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 201


def test_form_post_rejected(c):
    r = c.post("/api/jobs", data="action=phase-1", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422


def test_cancel(c):
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    assert c.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE).status_code == 200
    assert c.get(f"/api/jobs/{jid}").json()["job"]["status"] == "cancelled"
    assert c.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE).status_code == 409
    assert c.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE, headers={"Origin": "http://evil.example"}).status_code == 403


def test_cancel_wrong_challenge_refused(c):
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    r = c.post(f"/api/jobs/{jid}/cancel", json={"challenge": "friday"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "challenge_wrong"
    assert c.get(f"/api/jobs/{jid}").json()["job"]["status"] == "queued"  # untouched
    # case- and accent-insensitive
    assert c.post(f"/api/jobs/{jid}/cancel", json={"challenge": "THuRsDay"}).status_code == 200


def test_cancel_is_launcher_or_admin_only(monkeypatch, tmp_path):
    # CC-0006 (b)/(c), decided 2026-11-29, REVISED 2026-11-30 for Emergency Stop: a non-admin
    # cannot cancel SOMEONE ELSE'S job - only the job's own launcher or an admin can.
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW), "bob": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main, "profiles", complete_profiles(tmp_path))
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    (tmp_path / "logs").mkdir()
    cl = TestClient(main.app)
    cl.post("/api/login", json={"username": "ana", "password": PW})
    jid = cl.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    cl.post("/api/login", json={"username": "bob", "password": PW})
    r = cl.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "cancel_forbidden"
    assert cl.get(f"/api/jobs/{jid}").json()["job"]["status"] == "queued"  # untouched
    cl.post("/api/login", json={"username": "ana", "password": PW})
    assert cl.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE).status_code == 200  # admin: works, even on bob's job


def test_launcher_can_cancel_their_own_job_without_being_admin(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"bob": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main, "profiles", complete_profiles(tmp_path))
    monkeypatch.setattr(main, "ADMINS", {"someone-else"})
    main.auth.store.meta["bob"] = {"profile": main.profiles.resolve(None)}  # without one he could not launch
    (tmp_path / "logs").mkdir()
    cl = TestClient(main.app)
    cl.post("/api/login", json={"username": "bob", "password": PW})
    jid = cl.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    assert cl.post(f"/api/jobs/{jid}/cancel", json=CHALLENGE).status_code == 200
    assert cl.get(f"/api/jobs/{jid}").json()["job"]["status"] == "cancelled"


def test_today_day_names_reads_every_locale_and_folds_accents(monkeypatch):
    # The real function (the autouse fixture above replaces it in every other test), pinned to a
    # known weekday.
    import datetime as real_datetime

    monkeypatch.setattr(main, "_today_day_names", _REAL_TODAY_DAY_NAMES)

    class FixedDatetime(real_datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.datetime(2026, 12, 3)  # a Thursday

    monkeypatch.setattr(main, "datetime", FixedDatetime)
    names = main._today_day_names()
    assert {"thursday", "jueves", "dijous"} <= names   # en, es, ca - accents already folded
    assert main._fold("JuEvEs") in names


def test_cancel_unknown_job_is_404(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    cl = TestClient(main.app)
    cl.post("/api/login", json={"username": "ana", "password": PW})
    r = cl.post("/api/jobs/999/cancel", json=CHALLENGE)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "job_not_found"


def _finished_job(c, tmp_path, text: bytes):
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    job = main.jobs.claim_next(tmp_path / "logs")
    (tmp_path / "logs" / f"{jid}.log").write_bytes(text)
    main.jobs.finish(job["id"], "done", 0)
    return jid


def test_finished_job_carries_its_real_ledger_cost(c, tmp_path):
    from app.ledger import Ledger
    jid = _finished_job(c, tmp_path, b"ok")
    led = Ledger(tmp_path / "ledger.db")
    prices_file = tmp_path / "prices.json"
    prices_file.write_text('{"models": {"claude-x": [{"valid_from": "2020-01-01", "input": 1, '
                            '"output": 2, "cache_read": 0, "cache_write": 0}]}}')
    led.load_prices(prices_file)
    led.record(project="p", user="ana", job_id=jid, finding=None, profile="local", fallback_phase="1",
               steps=[{"part_id": "a", "session_id": "s", "ts": time.time(), "provider": "anthropic",
                       "model": "claude-x", "cost": 0, "tokens": {"input": 1_000_000, "output": 0, "reasoning": 0,
                                                                  "cache": {"read": 0, "write": 0}}}])
    main.ledger = Ledger(led.path, readonly=True)
    r = c.get(f"/api/jobs/{jid}").json()["job"]
    assert r["cost"] == 1.0 and "cost_uncached" in r


def test_running_job_carries_no_cost_yet(c):
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    r = c.get(f"/api/jobs/{jid}").json()["job"]
    assert "cost" not in r


def _events(resp):
    out, ev = [], {}
    for line in resp.iter_lines():
        if line == "":
            if ev:
                out.append(ev)
            ev = {}
        elif ":" in line:
            k, _, v = line.partition(": ")
            ev[k] = v
    return out


def test_log_stream_replays_finished_job_and_ends(c, tmp_path):
    import json
    jid = _finished_job(c, tmp_path, b"hola\n\x1b[31mrojo\x1b[0m\n\xc3\xa1\n")
    with c.stream("GET", f"/api/jobs/{jid}/log") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        evs = _events(r)
    text = "".join(json.loads(e["data"]) for e in evs if e.get("event") == "log")
    assert text == "hola\nrojo\ná\n"  # ANSI removed, UTF-8 intact
    assert evs[-1]["event"] == "end"


def test_log_stream_resumes_from_last_event_id(c, tmp_path):
    import json
    jid = _finished_job(c, tmp_path, b"0123456789")
    with c.stream("GET", f"/api/jobs/{jid}/log", headers={"Last-Event-ID": "6"}) as r:
        evs = _events(r)
    assert json.loads(evs[0]["data"]) == "6789"


def test_log_outside_log_dir_is_never_served(c, tmp_path):
    secret = tmp_path / "secreto.txt"
    secret.write_text("NO-SERVIR")
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    job = main.jobs.claim_next(tmp_path / "logs")
    with main.jobs._conn() as cx:
        cx.execute("UPDATE jobs SET log_path=? WHERE id=?", (str(secret), jid))
    main.jobs.finish(job["id"], "done", 0)
    with c.stream("GET", f"/api/jobs/{jid}/log") as r:
        body = "".join(r.iter_lines())
    assert "NO-SERVIR" not in body and "event: end" in body


def test_log_unknown_job_404(c):
    assert c.get("/api/jobs/999/log").status_code == 404


def test_finished_job_reports_its_elapsed_time(c):
    # The phase-end notice read `elapsed` from this route, which did not carry it: always "0s".
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    with main.jobs._conn() as cx:
        cx.execute("UPDATE jobs SET status='done', started_at=100, finished_at=123.4 WHERE id=?", (jid,))
    assert c.get(f"/api/jobs/{jid}").json()["job"]["elapsed"] == 23.4
