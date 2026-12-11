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
    from app import opencode_cfg  # the web wrote no opencode file; the worker would write this one
    oc = opencode_cfg.build(main.providers.snapshot(), {"provider": {}})
    assert oc["provider"]["ccw-cloud1"]["options"]["apiKey"] == "{env:CCW_CLOUD1_API_KEY}"
    assert not (tmp_path / "opencode.json").exists()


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


# ---------- keys never reach another server; the active profile never changes on its own ----------
LOCAL = {"kind": "local", "label": "Lab", "base_url": "http://lab.invalid/v1"}


def stored_key(jobs, name):
    """What the page knows of a key: the last set/delete job the worker finished."""
    job = jobs.enqueue_maintenance("set_api_key", "ana", params={"name": name})
    jobs.claim_next(main.LOG_DIR)
    jobs.set_result(job, {"name": name, "masked": "…GGGG", "set_at": 1})
    jobs.finish(job, "done", 0)


def run_something(jobs):
    jobs.enqueue_maintenance("discover_models", "ana", params={"provider_id": "x"})


def queued(jobs):
    return [(j["action"], j["status"]) for j in jobs.list_jobs() if j["status"] in ("queued", "running")]


def test_adding_a_provider_never_overwrites_one_with_the_same_id(c):
    assert c.put("/api/settings/providers/Lab", json={**LOCAL, "create": True}).status_code == 201
    r = c.put("/api/settings/providers/Lab", json={**LOCAL, "base_url": "http://other.invalid/v1", "create": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "provider_exists"
    assert by_id(c.get("/api/settings").json(), "Lab")["base_url"] == LOCAL["base_url"]
    # editing it is still possible
    assert c.put("/api/settings/providers/Lab", json={**LOCAL, "label": "Renamed"}).status_code == 201


def test_a_provider_with_a_key_is_not_deleted_while_something_runs(c):
    c.put("/api/settings/providers/Gone", json=LOCAL)
    stored_key(main.jobs, "CCW_GONE_API_KEY")
    run_something(main.jobs)
    r = c.delete("/api/settings/providers/Gone")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "jobs_active"
    assert by_id(c.get("/api/settings").json(), "Gone")  # nothing was half-removed


def test_deleting_a_provider_deletes_its_stored_key(c):
    c.put("/api/settings/providers/Gone", json=LOCAL)
    stored_key(main.jobs, "CCW_GONE_API_KEY")
    assert c.delete("/api/settings/providers/Gone").status_code == 200
    assert queued(main.jobs) == [("delete_api_key", "queued")]


def test_a_provider_without_a_key_can_be_deleted_while_something_runs(c):
    c.put("/api/settings/providers/Free", json=LOCAL)
    run_something(main.jobs)
    assert c.delete("/api/settings/providers/Free").status_code == 200


def test_a_new_provider_does_not_inherit_a_leftover_key(c):
    stored_key(main.jobs, "CCW_GONE_API_KEY")  # left behind by an earlier version
    assert c.put("/api/settings/providers/Gone", json={**LOCAL, "create": True}).status_code == 201
    assert queued(main.jobs) == [("delete_api_key", "queued")]


def test_a_leftover_key_blocks_the_new_provider_while_something_runs(c):
    stored_key(main.jobs, "CCW_GONE_API_KEY")
    run_something(main.jobs)
    r = c.put("/api/settings/providers/Gone", json={**LOCAL, "create": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "jobs_active"
    assert not any(p["id"] == "Gone" for p in c.get("/api/settings").json()["providers"])


@pytest.fixture()
def two_profiles(c, monkeypatch, tmp_path):
    path = tmp_path / "profiles.json"
    picks = {k: "mock/mockmodel" for k in "123456"}
    path.write_text(json.dumps({"default": "mock", "profiles": {"mock": {"phase_models": picks},
                                                                "mine": {"phase_models": picks}}}))
    monkeypatch.setattr(main, "settings", Settings(tmp_path / "settings.json"))
    monkeypatch.setattr(main, "profiles", Profiles(path, main.settings, providers=main.providers))
    assert c.put("/api/settings", json={"active_profile": "mine"}).status_code == 200
    return c


def active(c):
    return c.get("/api/settings").json()["default_profile"]


@pytest.mark.parametrize("name", ["mine", "mock"])  # picked on the page, and the one named in the file
def test_the_active_profile_cannot_be_disabled(two_profiles, name):
    c = two_profiles
    assert c.put("/api/settings", json={"active_profile": name}).status_code == 200
    r = c.put(f"/api/settings/profiles/{name}", json={"enabled": False})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "profile_active"
    assert active(c) == name


def test_the_active_profile_cannot_be_deleted(two_profiles):
    c = two_profiles
    r = c.delete("/api/settings/profiles/mine")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "profile_active"
    assert active(c) == "mine"


def test_an_inactive_profile_can_be_disabled_and_deleted(two_profiles):
    c = two_profiles
    assert c.put("/api/settings", json={"active_profile": "mock"}).status_code == 200
    assert c.put("/api/settings/profiles/mine", json={"enabled": False}).status_code == 201
    assert c.delete("/api/settings/profiles/mine").status_code == 200
    assert active(c) == "mock"


def test_a_disabled_profile_cannot_be_made_active(two_profiles):
    c = two_profiles
    assert c.put("/api/settings/profiles/mock", json={"enabled": False}).status_code == 201
    r = c.put("/api/settings", json={"active_profile": "mock"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "profile_disabled"
    assert active(c) == "mine"


def test_a_blank_key_is_refused_before_anything_is_saved(c):
    r = c.put("/api/settings/providers/Blank", json={**LOCAL, "api_key": "   "})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "api_key_invalid"
    assert not any(p["id"] == "Blank" for p in c.get("/api/settings").json()["providers"])


def test_activating_a_profile_keeps_the_default_language(two_profiles):
    c = two_profiles
    assert c.put("/api/settings", json={"default_lang": "es"}).status_code == 200
    assert c.put("/api/settings", json={"active_profile": "mock"}).status_code == 200
    assert main.settings.read_raw()["default_lang"] == "es" and active(c) == "mock"


def test_renaming_onto_a_taken_name_says_so_and_the_old_fallback_can_go(two_profiles):
    c = two_profiles
    picks = {k: "mock/mockmodel" for k in "123456"}
    r = c.put("/api/settings/profiles/mock", json={"new_name": "mine", "phase_models": picks})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "profile_exists"
    assert c.delete("/api/settings/profiles/mock").status_code == 200  # the file's default, not the active one
    assert active(c) == "mine"


def test_a_phase_of_a_local_model_waits_longer_than_codecomes_default(c, tmp_path):
    main.providers.write_provider("Lab", kind="local", label="Lab", base_url=LOCAL["base_url"])
    main.providers.set_model("Lab", "m1")
    prof = Profiles(tmp_path / "p.json", providers=main.providers)
    prof.write_profile("mine", phase_models={k: "Lab/m1" for k in "123456"})
    assert prof.env("mine", "phase-1")["CODECOME_BUSY_STALL_TIMEOUT"] == "1800"


def test_model_lock_lists_combos_while_a_phase_runs(c, monkeypatch):
    monkeypatch.setattr(main, "_model_lock", lambda: {"id": 7, "action": "phase-1", "profiles": {"b", "a"},
                                                      "combos": {"Lab/x", "Lab/m:1"}})
    d = c.get("/api/settings/model-lock").json()
    assert d == {"job": {"id": 7, "action": "phase-1"}, "combos": ["Lab/m:1", "Lab/x"], "profiles": ["a", "b"]}


def test_model_lock_empty_when_idle(c):
    assert c.get("/api/settings/model-lock").json() == {"job": None, "combos": [], "profiles": []}


def test_put_model_enabled_false_is_stored_off(c):
    c.put("/api/settings/providers/lab", json={"kind": "local", "label": "Lab", "base_url": "http://localhost:11434", "create": True})
    r = c.put("/api/settings/providers/lab/models", json={"name": "x:1", "enabled": False})
    assert r.status_code == 201
    assert by_id(r.json(), "lab")["models"]["x:1"]["enabled"] is False


KEYED = {"kind": "local", "label": "Box", "base_url": "https://api.example.com/v1"}


@pytest.fixture()
def keyed(c, monkeypatch, tmp_path):
    """A provider with a stored key, and a worker that finishes what it is given."""
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")

    def work(job_id):
        job = main.jobs.claim_next(main.LOG_DIR)
        name = job["params"]["name"]
        main.jobs.finish(job["id"], "done", 0)
        main.jobs.set_result(job["id"], {"name": name, "masked": "…1234", "set_at": 1.0})

    monkeypatch.setattr(main, "_wait_for_job", work)
    assert c.put("/api/settings/providers/Box", json={**KEYED, "api_key": "sk-test-1234"}).status_code == 201
    return c


def box(c):
    return next(p for p in c.get("/api/settings").json()["providers"] if p["id"] == "Box")


def test_base_url_change_with_stored_key_is_refused(keyed):
    for body in ({**KEYED, "base_url": "https://evil.test/v1"}, {**KEYED, "base_url": "http://api.example.com/v1"}):
        r = keyed.put("/api/settings/providers/Box", json=body)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "provider_key_rebind"
    assert box(keyed)["base_url"] == KEYED["base_url"] and box(keyed)["has_api_key"]


def test_changing_kind_does_not_get_around_it(keyed):
    cloud = {"kind": "anthropic", "label": "Box", "base_url": None}
    assert keyed.put("/api/settings/providers/Box", json=cloud).status_code == 201
    r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "https://evil.test/v1"})
    assert r.json()["detail"]["code"] == "provider_key_rebind"


def test_base_url_change_with_new_key_is_accepted(keyed):
    r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "https://new.test/v1", "api_key": "sk-new-9999"})
    assert r.status_code == 201
    assert box(keyed)["base_url"] == "https://new.test/v1" and box(keyed)["has_api_key"]


def test_base_url_change_with_forget_key_drops_the_key(keyed):
    r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "https://new.test/v1", "forget_key": True})
    assert r.status_code == 201
    p = box(keyed)
    assert p["base_url"] == "https://new.test/v1" and not p["has_api_key"] and not p["api_key"]["set"]


def test_the_address_stays_if_the_key_cannot_be_removed(keyed, monkeypatch):
    monkeypatch.setattr(main, "_wait_for_job", lambda job_id: None)  # the worker is down
    r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "https://new.test/v1", "forget_key": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "provider_key_pending"
    assert box(keyed)["base_url"] == KEYED["base_url"] and box(keyed)["has_api_key"]
    assert main.jobs.active_job() is None  # nothing left behind to delete the key later


def test_a_refused_address_does_not_cost_the_key(keyed):
    r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "ftp://{env:X}", "forget_key": True})
    assert r.status_code == 400 and box(keyed)["has_api_key"] and box(keyed)["api_key"]["set"]


def test_trailing_slash_and_label_edits_keep_the_key(keyed):
    for body in ({**KEYED, "base_url": "https://API.example.com/v1/"}, {**KEYED, "label": "Other"}):
        assert keyed.put("/api/settings/providers/Box", json=body).status_code == 201
        assert box(keyed)["has_api_key"] and box(keyed)["api_key"]["set"]


@pytest.mark.parametrize("action", ["set_api_key", "delete_api_key"])
def test_a_queued_key_job_cannot_be_cancelled(c, action):
    job = main.jobs.enqueue_maintenance(action, "ana", params={"name": "CCW_BOX_API_KEY"})
    r = c.post(f"/api/jobs/{job}/cancel", json={"challenge": main._today_day_names().copy().pop()})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "cancel_key_job"
    assert main.jobs.get(job)["status"] == "queued"


def test_deleting_and_recreating_does_not_hand_the_key_to_a_new_address(keyed, monkeypatch):
    monkeypatch.setattr(main, "_wait_for_job", lambda job_id: None)  # the worker is slow
    assert keyed.delete("/api/settings/providers/Box").status_code == 200
    for extra in ({"api_key": "sk-junk-0000"}, {}):  # while the removal is still queued
        r = keyed.put("/api/settings/providers/Box", json={**KEYED, "base_url": "https://evil.test/v1", **extra})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "jobs_active"
    assert not any(p["id"] == "Box" for p in keyed.get("/api/settings").json()["providers"])


def test_a_shared_key_name_is_not_used_before_the_new_key_is_stored(c, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SECRETS_DIR", tmp_path / "secrets")
    monkeypatch.setattr(main, "_shares_key_name", lambda pid: True)  # two ids from before 1.2.4
    monkeypatch.setattr(main, "_wait_for_job", lambda job_id: None)  # the worker is down
    assert c.put("/api/settings/providers/Box", json=KEYED).status_code == 201
    assert c.put("/api/settings/providers/Box", json={**KEYED, "api_key": "sk-junk-0000"}).status_code == 201
    assert not box(c)["has_api_key"]
