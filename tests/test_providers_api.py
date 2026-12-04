# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""/api/settings/providers/* (docs/TODO.md "Provider/Profile/Mock design", 2026-11-30)."""
import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import Auth, hash_password
from app.itemdb import ItemDB
from app.jobs import JobDB
from app.profiles import Profiles
from app.settings import Settings
from app.providers import Providers
from tests.test_api import FIX, PW


@pytest.fixture()
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main, "providers", Providers(tmp_path / "providers.json"))
    cl = TestClient(main.app)
    assert cl.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    return cl


def by_id(settings, pid):
    return next(p for p in settings["providers"] if p["id"] == pid)


def test_settings_lists_the_fixed_mock_provider(c):
    d = c.get("/api/settings").json()
    assert [p["id"] for p in d["providers"]] == ["mock"]
    assert d["enabled_models"] == [{"provider_id": "mock", "provider_label": "Mock", "kind": "mock",
                                    "model": "mockmodel", "label": "Mock model", "color": "blue", "launchable": True}]


def test_provider_crud_api(c):
    r = c.put("/api/settings/providers/laptop", json={"kind": "local", "label": "Laptop",
                                                       "base_url": "http://localhost:11434"})
    assert r.status_code == 201
    prov = by_id(r.json(), "laptop")
    assert prov["kind"] == "local" and prov["base_url"] == "http://localhost:11434"

    bad = c.put("/api/settings/providers/laptop", json={"kind": "not-a-kind", "label": "x"})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "providers_invalid"

    ok = c.delete("/api/settings/providers/laptop")
    assert ok.status_code == 200
    assert not any(p["id"] == "laptop" for p in ok.json()["providers"])


def test_provider_crud_is_admin_only(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main, "providers", Providers(tmp_path / "providers.json"))
    monkeypatch.setattr(main, "ADMINS", {"root"})
    cl = TestClient(main.app)
    assert cl.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    assert cl.put("/api/settings/providers/laptop", json={"kind": "local", "label": "x",
                                                           "base_url": "http://x"}).status_code == 403
    assert cl.delete("/api/settings/providers/mock").status_code == 403
    assert cl.put("/api/settings/providers/mock/models", json={"name": "m"}).status_code == 403
    assert cl.request("DELETE", "/api/settings/providers/mock/models", json={"name": "m"}).status_code == 403


def test_cannot_edit_or_delete_the_mock_provider_via_the_api(c):
    bad = c.put("/api/settings/providers/mock", json={"kind": "local", "label": "x", "base_url": "http://x"})
    assert bad.status_code == 400
    bad = c.delete("/api/settings/providers/mock")
    assert bad.status_code == 400


def test_model_crud_api(c):
    c.put("/api/settings/providers/laptop", json={"kind": "local", "label": "Laptop",
                                                   "base_url": "http://localhost:11434"})
    r = c.put("/api/settings/providers/laptop/models", json={"name": "llama3.1:8b", "label": "Llama 3.1 8B"})
    assert r.status_code == 201
    prov = by_id(r.json(), "laptop")
    assert prov["models"]["llama3.1:8b"] == {"label": "Llama 3.1 8B", "enabled": True}
    combos = {(m["provider_id"], m["model"]) for m in r.json()["enabled_models"]}
    assert ("laptop", "llama3.1:8b") in combos

    r = c.request("DELETE", "/api/settings/providers/laptop/models", json={"name": "llama3.1:8b"})
    assert r.status_code == 200
    assert "llama3.1:8b" not in by_id(r.json(), "laptop")["models"]


def test_discover_endpoint_queues_a_job(c):
    c.put("/api/settings/providers/laptop", json={"kind": "local", "label": "Laptop",
                                                   "base_url": "http://localhost:11434"})
    r = c.post("/api/settings/providers/laptop/discover")
    assert r.status_code == 201 and "id" in r.json()
    assert any(j["action"] == "discover_models" and j["params"] == {"provider_id": "laptop"}
              for j in main.jobs.list_jobs(None))


def test_discover_endpoint_is_admin_only_and_checks_the_provider_exists(c, monkeypatch):
    bad = c.post("/api/settings/providers/nope/discover")
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "provider_not_found"
    monkeypatch.setattr(main, "ADMINS", {"root"})
    assert c.post("/api/settings/providers/mock/discover").status_code == 403


def test_provider_api_key_travels_as_a_one_shot_secret(c, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    r = c.put("/api/settings/providers/cloud1", json={"kind": "local", "label": "Cloud 1",
                                                       "base_url": "https://api.example.com/v1",
                                                       "api_key": "sk-abcd1234"})
    assert r.status_code == 201
    prov = by_id(r.json(), "cloud1")
    assert prov["api_key"]["set"] is False  # the maintenance job hasn't run yet in this test
    secrets = list((tmp_path / "secrets").iterdir())
    assert len(secrets) == 1 and secrets[0].read_bytes() == b"sk-abcd1234"
    assert any(j["action"] == "set_api_key" and j["params"]["name"] == "CCW_CLOUD1_API_KEY"
              for j in main.jobs.list_jobs(None))
    oc = json.loads((tmp_path / "providers.json").with_name("opencode.json").read_text())
    assert oc["provider"]["ccw-cloud1"]["options"]["apiKey"] == "{env:CCW_CLOUD1_API_KEY}"


def test_removing_a_model_or_provider_unassigns_the_profile_phases_that_used_it(c, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "profiles", Profiles(tmp_path / "profiles.json", providers=main.providers))
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    pid = "Portátil de Ana"  # free-form names must be assignable too, however long
    long = "m" * 60 + ":32k"
    assert c.put(f"/api/settings/providers/{pid}", json={"kind": "local", "label": "x",
                                                        "base_url": "http://gpu.test/v1"}).status_code == 201
    for m in ("a", long):
        assert c.put(f"/api/settings/providers/{pid}/models", json={"name": m}).status_code == 201
    name = "A profile with a rather long name"
    picks_by_phase = {k: f"{pid}/{long if k == '2' else 'a'}" for k in "123456"}
    r = c.put(f"/api/settings/profiles/{name}", json={"create": True, "phase_models": picks_by_phase})
    assert r.status_code == 201, r.text

    def picks(r):
        return next(p for p in r.json()["profiles"] if p["name"] == name)["phase_models"]

    r = c.request("DELETE", f"/api/settings/providers/{pid}/models", json={"name": "a"})
    assert picks(r) == {"2": f"{pid}/{long}"}
    assert picks(c.delete(f"/api/settings/providers/{pid}")) == {}
    job = c.post("/api/jobs", json={"action": "phase-1", "profile": name})
    assert job.status_code != 422  # a long profile name is not refused by the request itself


def test_a_profile_is_only_saved_activated_and_launched_whole(c, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "profiles", Profiles(tmp_path / "profiles.json", providers=main.providers))
    monkeypatch.setattr(main, "settings", Settings(tmp_path / "settings.json"))
    c.put("/api/settings/providers/box", json={"kind": "local", "label": "x", "base_url": "http://gpu.test/v1"})
    for m in ("a", "b"):
        c.put("/api/settings/providers/box/models", json={"name": m})
    full = {k: "box/a" for k in "123456"}
    code = lambda r: r.json()["detail"]["code"]  # noqa: E731
    assert code(c.put("/api/settings/profiles/p", json={"create": True})) == "profile_incomplete"
    assert code(c.put("/api/settings/profiles/p", json={"create": True, "phase_models": {"1": "box/a"}})) == "profile_incomplete"
    assert c.put("/api/settings/profiles/p", json={"create": True, "phase_models": full}).status_code == 201
    c.request("DELETE", "/api/settings/providers/box/models", json={"name": "a"})  # every phase loses it
    assert code(c.put("/api/settings", json={"active_profile": "p"})) == "profile_incomplete"
    assert code(c.put("/api/settings/profiles/p", json={"new_name": "q"})) == "profile_incomplete"
    assert code(c.post("/api/jobs", json={"action": "phase-1", "profile": "p"})) == "phase_without_model"
    # choosing for one phase makes that phase launchable again, the others still ask
    assert c.put("/api/settings/profiles/p/phases/1", json={"model": "box/b"}).status_code == 201
    assert main.profiles.env("p", "phase-1")["CODECOME_MODEL"].endswith("/b")
    c.put("/api/settings/providers/box/models", json={"name": "b", "enabled": False})
    assert code(c.post("/api/jobs", json={"action": "phase-1", "profile": "p"})) == "model_not_found"
