# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import Auth, hash_password
from app.profiles import Profiles
from app.providers import Providers
from app.settings import Settings, SettingsError, validate
from tests.conftest import ALL_MOCK
from tests.test_api import PW

PROF = {"default": "api", "profiles": {
    "api": {"phase_models": {**{k: "cloud/cheap" for k in "12346"}, "5": "cloud/strong"}},
    "mock": {"phase_models": ALL_MOCK}}}
LANGS = ("en", "es")


def setup(tmp_path, data=PROF):
    p = tmp_path / "profiles.json"; p.write_text(json.dumps(data))
    s = Settings(tmp_path / "data" / "settings.json")
    pv = Providers(tmp_path / "providers.json")
    pv.write_provider("cloud", kind="anthropic", label="Cloud", base_url=None)
    pv.set_model("cloud", "cheap")
    pv.set_model("cloud", "strong")
    return Profiles(p, s, LANGS, providers=pv), s, pv


def v(data):
    return validate(data, profiles={"api", "mock"}, langs=LANGS)


@pytest.mark.parametrize("bad", [
    {"default_lang": "xx"}, {"active_profile": "ghost"}, {"something_else": 1}, ["x"]])
def test_settings_only_choose_among_server_lists(bad):
    with pytest.raises(SettingsError):
        v(bad)


def test_a_broken_or_stale_settings_file_never_breaks_launches(tmp_path):
    pr, s, pv = setup(tmp_path)
    s.path.parent.mkdir(parents=True, exist_ok=True)
    s.path.write_text('{"active_profile": "removed-profile"}')
    assert pr.resolve(None) == "api"  # a stale reference never breaks launches: the server file rules
    s.path.write_text("not json")
    assert pr.resolve(None) == "api"


def test_write_is_atomic_and_group_readable(tmp_path):
    _, s, _ = setup(tmp_path)
    s.write(v({"default_lang": "es"}), "ana")
    assert oct(s.path.stat().st_mode & 0o777) == "0o660"
    assert json.loads(s.path.read_text())["updated_by"] == "ana"
    assert not list(s.path.parent.glob(".settings-*"))


@pytest.fixture()
def api(monkeypatch, tmp_path):
    pr, s, pv = setup(tmp_path)
    monkeypatch.setattr(main, "profiles", pr)
    monkeypatch.setattr(main, "providers", pv)
    monkeypatch.setattr(main, "settings", s)
    monkeypatch.setattr(main, "ADMINS", set())
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW), "bob": hash_password(PW)}, b"k" * 32))
    return TestClient(main.app)


def login(c, user="ana"):
    assert c.post("/api/login", json={"username": user, "password": PW}).status_code == 200


def test_api_get_put_and_public_default_language(api, monkeypatch):
    assert api.get("/api/settings").status_code == 401
    assert api.get("/api/ui").json() == {"default_lang": "en", "langs": list(main.LANGS)}
    login(api)
    d = api.get("/api/settings").json()
    assert d["can_edit"] and any(p["id"] == "cloud" for p in d["providers"])
    from app import __version__
    assert d["version"] == __version__  # Settings shows the version of the running code
    assert "env" not in json.dumps(d) and "anthropic/" not in json.dumps(d)
    r = api.put("/api/settings", json={"default_lang": "es"})
    assert r.status_code == 200 and r.json()["updated_by"] == "ana"
    assert api.get("/api/ui").json()["default_lang"] == "es"
    bad = api.put("/api/settings", json={"active_profile": "ghost"})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "settings_invalid"


def test_only_admins_can_change_when_admins_are_set(api, monkeypatch):
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    login(api, "bob")
    assert api.get("/api/settings").json()["can_edit"] is False
    r = api.put("/api/settings", json={"default_lang": "es"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "settings_forbidden"


def test_put_needs_same_origin(api):
    login(api)
    r = api.put("/api/settings", json={"default_lang": "es"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_active_profile_becomes_the_default_for_launches(tmp_path):
    pr, s, pv = setup(tmp_path)
    assert pr.resolve(None) == "api"
    s.write(v({"active_profile": "mock"}), "ana")
    assert pr.resolve(None) == "mock" and pr.public()["default"] == "mock"
    assert pr.env(None, "phase-1")["CODECOME_MODEL"] == "test/mockmodel"
    with pytest.raises(SettingsError):
        v({"active_profile": "ghost"})


def test_auditors_cannot_pick_another_profile(api, monkeypatch, tmp_path):
    from app.itemdb import ItemDB
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "db", ItemDB(tmp_path))
    main.auth.store.meta["bob"] = {"profile": "api"}
    login(api, "bob")
    r = api.post("/api/jobs", json={"action": "phase-1", "profile": "mock"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "profile_forbidden"
    assert api.post("/api/jobs", json={"action": "phase-1"}).status_code == 201    # the one he was given
    assert main.jobs.list_jobs(None)[0]["profile"] == "api"


def test_auditors_cannot_pick_another_model(api, monkeypatch, tmp_path):
    # CC-0006: models are an admin decision too, same as the profile - a non-admin crafting
    # body.model (the SPA never sends it) must be refused, never silently honoured.
    from app.itemdb import ItemDB
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "db", ItemDB(tmp_path))
    main.auth.store.meta["bob"] = {"profile": "api"}
    login(api, "bob")
    r = api.post("/api/jobs", json={"action": "phase-1", "model": "strong"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "model_forbidden"
    assert api.post("/api/jobs", json={"action": "phase-1"}).status_code == 201  # no model: fine
    login(api, "ana")  # an admin may still choose a model - never model_forbidden for an admin
    r2 = api.post("/api/jobs", json={"action": "phase-1", "model": "strong"})
    assert r2.status_code != 403


def test_system_panel_is_admin_only_and_reads_the_manifest(api, monkeypatch, tmp_path):
    manifest = tmp_path / ".install-manifest"
    manifest.write_text(
        "# CodeCome Web installation manifest\n"
        "VERSION=1.2.0\n"
        "INSTALLED_AT=2026-11-27T10:00:00+00:00\n"
        "CODECOME=/opt/CodeCome\n"
        "PREFIX=/opt/codecome-web\n"
        "WORKER_USER=codecome\n"
        "GROUP=codecome\n"
        "HOST=192.0.2.10\n"
        "PORT=8100\n"
        "TLS_DIR=/etc/codecome-web/tls\n")
    monkeypatch.setattr(main, "BASE", tmp_path)
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    login(api, "bob")
    assert api.get("/api/system").status_code == 403
    login(api, "ana")
    d = api.get("/api/system").json()
    assert d["worker_user"] == "codecome" and d["port"] == "8100" and d["version"] == "1.2.0"
    assert d["prefix"] == "/opt/codecome-web" and d["units"] == ["codecome-web.service", "codecome-worker.service"]
    assert d["web_user"]  # the running process's own user, always known


def test_system_panel_without_a_manifest_degrades_gracefully(api, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE", tmp_path / "no-manifest-here")
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    login(api, "ana")
    d = api.get("/api/system").json()
    assert d["worker_user"] is None and d["codecome_root"]  # live env-derived values still present


# ---------- API keys (web side) ----------

def test_api_key_endpoints_are_admin_only(api, monkeypatch, tmp_path):
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    login(api, "bob")
    r = api.post("/api/system/api-key", json={"name": "ANTHROPIC_API_KEY", "value": "sk-ant-x"})
    assert r.status_code == 403
    assert api.request("DELETE", "/api/system/api-key/ANTHROPIC_API_KEY").status_code == 403


def test_set_api_key_queues_a_one_shot_secret(api, monkeypatch, tmp_path):
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    login(api, "ana")
    r = api.post("/api/system/api-key", json={"name": "PATH", "value": "x"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "api_key_name_invalid"
    r = api.post("/api/system/api-key", json={"name": "ANTHROPIC_API_KEY", "value": "sk-ant-abcd1234"})
    assert r.status_code == 201
    secrets = list((tmp_path / "secrets").iterdir())
    assert len(secrets) == 1 and secrets[0].read_bytes() == b"sk-ant-abcd1234"
    j = main.jobs.get(r.json()["id"])
    assert j["action"] == "set_api_key" and j["params"] == {"name": "ANTHROPIC_API_KEY"}


def test_delete_api_key_endpoint(api, monkeypatch, tmp_path):
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    login(api, "ana")
    r = api.request("DELETE", "/api/system/api-key/ANTHROPIC_API_KEY")
    assert r.status_code == 201
    j = main.jobs.get(r.json()["id"])
    assert j["action"] == "delete_api_key" and j["params"] == {"name": "ANTHROPIC_API_KEY"}


def test_system_reports_the_masked_key_status_from_job_history(api, monkeypatch, tmp_path):
    from app.jobs import JobDB
    monkeypatch.setattr(main, "ADMINS", {"ana"})
    db = JobDB(tmp_path / "jobs.db")
    monkeypatch.setattr(main, "jobs", db)
    login(api, "ana")
    assert api.get("/api/system").json()["api_keys"]["ANTHROPIC_API_KEY"] == {"set": False}
    jid = db.enqueue_maintenance("set_api_key", "ana", params={"name": "ANTHROPIC_API_KEY"})
    db.set_result(jid, {"name": "ANTHROPIC_API_KEY", "masked": "…1234", "set_at": 1234.0})
    db.finish(jid, "done", 0)
    status = api.get("/api/system").json()["api_keys"]["ANTHROPIC_API_KEY"]
    assert status == {"set": True, "masked": "…1234", "set_at": 1234.0}
    jid2 = db.enqueue_maintenance("delete_api_key", "ana", params={"name": "ANTHROPIC_API_KEY"})
    db.set_result(jid2, {"name": "ANTHROPIC_API_KEY", "deleted": True})
    db.finish(jid2, "done", 0)
    assert api.get("/api/system").json()["api_keys"]["ANTHROPIC_API_KEY"] == {"set": False}
