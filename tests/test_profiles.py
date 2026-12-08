# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import Auth, hash_password
from app.itemdb import ItemDB
from app.jobs import JobDB
from app.profiles import Profiles, ProfileError
from app.providers import Providers
from app.runner import Runner
from tests.conftest import ALL_MOCK
from tests.test_api import FIX, PW

FAKE = str(Path(__file__).parent / "fake_phase.py")
GOOD = {"default": "mock", "profiles": {
    "mock": {"enabled": True, "env": {"MOCKLLM_PORT": "18080"}, "phase_models": ALL_MOCK},
    "local": {"enabled": False, "env": {}, "phase_models": ALL_MOCK},
}}


def mk(tmp_path, data, providers=None):
    providers = providers or Providers(tmp_path / "providers.json")  # without one a pick cannot be resolved
    p = tmp_path / "profiles.json"
    p.write_text(json.dumps(data) if not isinstance(data, str) else data)
    return Profiles(p, providers=providers)


def test_missing_file_gives_a_single_default_profile(tmp_path):
    pr = Profiles(tmp_path / "no.json")
    assert pr.resolve(None) == "default" and pr.env(None) == {}


def test_resolve_default_named_unknown_and_disabled(tmp_path):
    pr = mk(tmp_path, GOOD)
    assert pr.resolve(None) == "mock" and pr.resolve("mock") == "mock"
    with pytest.raises(ProfileError) as e:
        pr.resolve("nope")
    assert e.value.code == "profile_not_found"
    with pytest.raises(ProfileError) as e:
        pr.resolve("local")
    assert e.value.code == "profile_disabled" and e.value.params == {"name": "local"}


def test_public_view_never_contains_variables(tmp_path):
    pub = mk(tmp_path, GOOD).public()
    assert pub == {"default": "mock", "profiles": [
        {"name": "mock", "enabled": True, "phase_models": ALL_MOCK},
        {"name": "local", "enabled": False, "phase_models": ALL_MOCK}]}
    assert "18080" not in json.dumps(pub)


@pytest.mark.parametrize("bad", [
    {"default": "a", "profiles": {"a": {"env": {"PATH": "/tmp/evil"}}}},
    {"default": "a", "profiles": {"a": {"env": {"LD_PRELOAD": "/tmp/x.so"}}}},
    {"default": "a", "profiles": {"a": {"env": {"HOME": "/root"}}}},
    {"default": "a", "profiles": {"a": {"env": {"codecome_model": "x"}}}},
    {"default": "a", "profiles": {"a": {"env": {"CODECOME_MODEL": "x\nPATH=/evil"}}}},
    {"default": "a", "profiles": {"a": {"env": {"CODECOME_MODEL": "x" * 600}}}},
    {"default": "a", "profiles": {"a": {"env": {"CODECOME_MODEL": 5}}}},
    {"default": "a", "profiles": {"a": {"env": ["CODECOME_X"]}}},
    {"default": "b", "profiles": {"a": {"env": {}}}},
    {"default": "../x", "profiles": {"../x": {"env": {}}}},
    {"default": "a", "profiles": {}},
    {"default": "a"},
    [],
])
def test_dangerous_or_malformed_files_are_rejected(tmp_path, bad):
    with pytest.raises(ProfileError) as e:
        mk(tmp_path, bad).public()
    assert e.value.code == "profiles_invalid"


def test_a_capitalized_name_is_valid(tmp_path):
    # User, 2026-11-30: "no reason a name can't start with a capital letter" - it's a display
    # name/storage key, not a slug someone has to type by a strict convention.
    pub = mk(tmp_path, {"default": "A", "profiles": {"A": {"env": {}}}}).public()
    assert pub["default"] == "A"


def test_broken_json_is_rejected(tmp_path):
    with pytest.raises(ProfileError):
        mk(tmp_path, "{no es json").public()


def test_file_is_reread_without_restart(tmp_path):
    pr = mk(tmp_path, GOOD)
    assert pr.env("mock")["MOCKLLM_PORT"] == "18080"
    (tmp_path / "profiles.json").write_text(json.dumps({**GOOD, "profiles": {"mock": {"env": {"MOCKLLM_PORT": "19999"}}}}))
    assert pr.env("mock")["MOCKLLM_PORT"] == "19999"


def test_repo_profiles_file_is_valid_and_translated():
    cfg = Path(__file__).resolve().parent.parent / "config"
    # this installation's file if there is one; the published example otherwise (public branch)
    pr = Profiles(cfg / "profiles.json" if (cfg / "profiles.json").exists() else cfg / "profiles.example.json")
    names = [p["name"] for p in pr.public()["profiles"]]
    en = json.loads((Path(main.__file__).parent / "locales" / "en.json").read_text(encoding="utf-8"))
    assert all(pr.missing_phases(p["phase_models"]) == [] for p in pr.public()["profiles"]) or (cfg / "profiles.json").exists()
    assert pr.public()["default"] in names and all(f"profile.{n}" in en for n in names)


# ---------- ejecutor ----------
def run_env_job(tmp_path, profiles, profile, monkeypatch=None):
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    db = JobDB(tmp_path / "jobs.db")
    runner = Runner(db, root, profiles=profiles, argv_builder=lambda a, f: [sys.executable, FAKE, "env"], interval=0.1)
    jid = db.enqueue("phase-1", None, "ana", ItemDB(FIX), profile)
    status = runner.run(db.claim_next(tmp_path / "logs"))
    return db, jid, status


def test_profile_variables_reach_the_process_and_secrets_do_not_leak(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "worker-key")  # passes (allowed prefix): it is the worker's
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "no-debe-pasar")
    db, jid, status = run_env_job(tmp_path, mk(tmp_path, GOOD), "mock")
    assert status == "done"
    out = Path(db.get(jid)["log_path"]).read_text()
    assert "MODEL=test/mockmodel PORT=18080" in out and "STALL=None" in out
    assert "no-debe-pasar" not in out and db.get(jid)["profile"] == "mock"


def test_job_fails_cleanly_if_profile_disappears_before_start(tmp_path):
    pr = mk(tmp_path, GOOD)
    db = JobDB(tmp_path / "jobs.db")
    root = tmp_path / "root"
    root.mkdir()
    runner = Runner(db, root, profiles=pr, argv_builder=lambda a, f: [sys.executable, FAKE, "env"], interval=0.1)
    jid = db.enqueue("phase-1", None, "ana", ItemDB(FIX), "mock")
    (tmp_path / "profiles.json").write_text(json.dumps({"default": "x", "profiles": {"x": {"env": {}}}}))
    assert runner.run(db.claim_next(tmp_path / "logs")) == "failed"
    e = db.get(jid)["error"]
    assert e["code"] == "profile_unavailable" and e["params"]["reason"] == "profile_not_found"


# ---------- base de datos ----------
def test_old_database_without_profile_column_is_migrated(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, finding TEXT, status TEXT NOT NULL,"
              " requested_by TEXT NOT NULL, created_at REAL NOT NULL, started_at REAL, finished_at REAL, exit_code INTEGER,"
              " error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0, log_path TEXT, live TEXT)")
    c.execute("INSERT INTO jobs(action,status,requested_by,created_at) VALUES('phase-1','done','ana',1)")
    c.commit(); c.close()
    db = JobDB(p)
    assert db.get(1)["profile"] is None
    assert db.enqueue("phase-2", None, "ana", ItemDB(FIX), "mock")
    JobDB(p)  # abrir otra vez no falla (la columna ya existe)


# ---------- API ----------
@pytest.fixture()
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "db", ItemDB(FIX))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    pv = Providers(tmp_path / "providers.json")
    monkeypatch.setattr(main, "providers", pv)
    monkeypatch.setattr(main, "profiles", mk(tmp_path, GOOD, providers=pv))
    cl = TestClient(main.app)
    assert cl.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    return cl


def test_api_lists_profiles_without_variables(c):
    d = c.get("/api/jobs").json()
    assert d["default_profile"] == "mock" and [p["name"] for p in d["profiles"]] == ["mock", "local"]
    assert "test/mockmodel" not in json.dumps(d) and "18080" not in json.dumps(d)


def test_api_uses_default_and_stores_the_profile(c):
    jid = c.post("/api/jobs", json={"action": "phase-1"}).json()["id"]
    assert c.get(f"/api/jobs/{jid}").json()["job"]["profile"] == "mock"


@pytest.mark.parametrize("profile,code", [("nope", "profile_not_found"), ("local", "profile_disabled"),
                                          ("../etc", "profile_not_found"), ("MOCK", "profile_not_found")])
def test_api_rejects_unknown_or_disabled_profiles(c, profile, code):
    r = c.post("/api/jobs", json={"action": "phase-1", "profile": profile})
    assert r.status_code == 400 and r.json()["detail"]["code"] == code


def test_api_cannot_inject_variables_through_the_body(c):
    r = c.post("/api/jobs", json={"action": "phase-1", "profile": "mock", "env": {"PATH": "/evil"}})
    assert r.status_code == 201  # campo extra ignorado
    assert "PATH" not in json.dumps(c.get("/api/jobs").json())


def test_api_reports_invalid_profiles_file(c, tmp_path):
    (tmp_path / "profiles.json").write_text("{roto")
    assert c.get("/api/jobs").json()["detail"]["code"] == "profiles_invalid"
    assert c.post("/api/jobs", json={"action": "phase-1"}).json()["detail"]["code"] == "profiles_invalid"


# ---------- per-phase env overrides (unrelated to the model pick) ----------
PHASED = {"default": "api", "profiles": {"api": {"enabled": True,
    "env": {"CODECOME_MODEL": "anthropic/hidden", "CODECOME_BUSY_STALL_TIMEOUT": "600"},
    "phase_env": {"5": {"CODECOME_BUSY_STALL_TIMEOUT": "900"}},
    "phase_models": ALL_MOCK}}}


def test_phase_env_overrides_only_its_phase(tmp_path):
    pr = mk(tmp_path, PHASED)
    assert pr.env("api", "phase-1")["CODECOME_BUSY_STALL_TIMEOUT"] == "600"
    assert pr.env("api", "phase-5")["CODECOME_BUSY_STALL_TIMEOUT"] == "900"
    # a model in the variables is never used: only the phase's own assignment
    assert pr.env("api", "phase-1")["CODECOME_MODEL"] == "test/mockmodel" and "CODECOME_MODEL" not in pr.env("api")
    assert "phase_env" not in json.dumps(pr.public())


@pytest.mark.parametrize("phase_env", [{"9": {}}, {"5": {"LD_PRELOAD": "x"}}, {"5": "x"}, ["5"]])
def test_bad_phase_env_is_rejected(tmp_path, phase_env):
    data = json.loads(json.dumps(PHASED))
    data["profiles"]["api"]["phase_env"] = phase_env
    with pytest.raises(ProfileError):
        mk(tmp_path, data).env("api")


def test_runner_applies_the_phase_override(tmp_path):
    pr = mk(tmp_path, PHASED)
    root = tmp_path / "root"; root.mkdir()
    db = JobDB(tmp_path / "jobs.db")
    runner = Runner(db, root, profiles=pr, argv_builder=lambda a, f: [sys.executable, FAKE, "env"], interval=0.1)
    jid = db.enqueue("phase-1", None, "ana", ItemDB(FIX), "api")
    runner.run(db.claim_next(tmp_path / "logs"))
    log = Path(db.get(jid)["log_path"]).read_text()
    assert "MODEL=test/mockmodel" in log and "STALL=600" in log and "anthropic/hidden" not in log


# ---------- per-phase MODEL PICK: "<provider_id>/<model>" combos from app/providers.py ----------
def mkpv(tmp_path):
    pv = Providers(tmp_path / "providers.json")
    pv.write_provider("cloud", kind="anthropic", label="Cloud", base_url=None)
    pv.set_model("cloud", "cheap")
    pv.set_model("cloud", "strong")
    pv.set_model("cloud", "off", enabled=False)
    return pv


def test_phase_model_pick_resolves_to_the_real_codecome_model(tmp_path):
    pv = mkpv(tmp_path)
    pr = mk(tmp_path, {"default": "api", "profiles": {"api": {"enabled": True, "env": {}, "phase_env": {}}}}, providers=pv)
    pr.set_phase_model("api", "1", "cloud/cheap")
    pr.set_phase_model("api", "5", "cloud/strong")
    assert pr.env("api", "phase-1")["CODECOME_MODEL"] == "anthropic/cheap"
    assert pr.env("api", "phase-5")["CODECOME_MODEL"] == "anthropic/strong"
    with pytest.raises(ProfileError) as e:
        pr.env("api", "phase-2")  # no model assigned: it does not launch
    assert e.value.code == "phase_without_model"
    assert pr.public()["profiles"][0]["phase_models"] == {"1": "cloud/cheap", "5": "cloud/strong"}
    with pytest.raises(ProfileError) as e:
        pr.set_phase_model("api", "1", None)  # a phase is never left without one by hand
    assert e.value.code == "phase_model_required"


def test_job_model_override_wins_over_the_profiles_own_pick(tmp_path):
    pv = mkpv(tmp_path)
    pr = mk(tmp_path, {"default": "api", "profiles": {"api": {"enabled": True, "env": {}, "phase_env": {}}}}, providers=pv)
    pr.set_phase_model("api", "2", "cloud/cheap")
    assert pr.env("api", "phase-2", "cloud/strong")["CODECOME_MODEL"] == "anthropic/strong"


def test_phase_model_pick_is_checked_against_enabled_models(tmp_path):
    pv = mkpv(tmp_path)
    pr = mk(tmp_path, {"default": "api", "profiles": {"api": {"enabled": True, "env": {}, "phase_env": {}}}}, providers=pv)
    with pytest.raises(ProfileError) as e:
        pr.set_phase_model("api", "1", "cloud/off")  # disabled
    assert e.value.code == "model_not_found"
    with pytest.raises(ProfileError):
        pr.set_phase_model("api", "1", "cloud/nope")
    with pytest.raises(ProfileError):
        pr.set_phase_model("api", "9", "cloud/cheap")  # not a real phase
    with pytest.raises(ProfileError):
        pr.env("api", "phase-2", "cloud/off")


def test_api_sets_a_phase_model_and_never_clears_it(c):
    r = c.put("/api/settings/providers/cloud", json={"kind": "anthropic", "label": "Cloud", "base_url": None})
    assert r.status_code == 201
    c.put("/api/settings/providers/cloud/models", json={"name": "cheap"})
    r = c.put("/api/settings/profiles/mock/phases/1", json={"model": "cloud/cheap"})
    assert r.status_code == 201
    prof = next(p for p in r.json()["profiles"] if p["name"] == "mock")
    assert prof["phase_models"]["1"] == "cloud/cheap"
    r = c.put("/api/settings/profiles/mock/phases/1", json={"model": None})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "phase_model_required"
    bad = c.put("/api/settings/profiles/mock/phases/1", json={"model": "cloud/nope"})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "model_not_found"


def test_api_stores_the_model_and_rejects_bad_ones(c):
    c.put("/api/settings/providers/cloud", json={"kind": "anthropic", "label": "Cloud", "base_url": None})
    c.put("/api/settings/providers/cloud/models", json={"name": "strong"})
    ok = c.post("/api/jobs", json={"action": "phase-1", "model": "cloud/strong"})
    assert ok.status_code == 201
    assert main.jobs.get(ok.json()["id"])["model"] == "cloud/strong"
    assert c.post("/api/jobs", json={"action": "phase-2", "model": "cloud/nope"}).json()["detail"]["code"] == "model_not_found"


# ---------- profile CRUD (2026-11-30: "Provider/Profile/Mock design") ----------

def test_write_profile_creates_and_edits(tmp_path):
    pr = mk(tmp_path, GOOD)
    with pytest.raises(ProfileError) as e:
        pr.write_profile("newone")  # no models: not saved
    assert e.value.code == "profile_incomplete" and "newone" not in pr.base()["profiles"]
    with pytest.raises(ProfileError):
        pr.write_profile("newone", phase_models={k: v for k, v in ALL_MOCK.items() if k != "6"})
    pr.write_profile("newone", phase_models=ALL_MOCK)
    d = pr.base()
    assert d["profiles"]["newone"] == {"enabled": True, "env": {}, "phase_env": {}, "phase_models": ALL_MOCK}
    pr.write_profile("newone", enabled=False)
    assert pr.base()["profiles"]["newone"]["enabled"] is False


def test_write_profile_preserves_existing_env_when_editing(tmp_path):
    pr = mk(tmp_path, GOOD)
    pr.write_profile("mock", enabled=False)
    assert pr.base()["profiles"]["mock"]["env"]["MOCKLLM_PORT"] == "18080"  # untouched
    pr.write_profile("mock", enabled=True)


@pytest.mark.parametrize("bad", ["Bad Name!", "-startswithdash", "trailing ", "trailing.", "a/b", ""])
def test_write_profile_rejects_bad_name(tmp_path, bad):
    # Case is NOT one of these anymore (user, 2026-11-30: "no reason a name can't start with a
    # capital letter") - the generic "profiles_invalid" message for an actually bad name used to
    # read like server-side file corruption rather than "fix your input"; now its own code.
    pr = mk(tmp_path, GOOD)
    with pytest.raises(ProfileError) as e:
        pr.write_profile(bad)
    assert e.value.code == "profile_name_invalid"


@pytest.mark.parametrize("ok", ["Capitalized", "with spaces", "Déjà Vu", "123starts-with-digit"])
def test_write_profile_accepts_free_form_names(tmp_path, ok):
    pr = mk(tmp_path, GOOD)
    pr.write_profile(ok, phase_models=ALL_MOCK)
    assert ok in pr.base()["profiles"]


def test_rename_profile_rejects_bad_name(tmp_path):
    pr = mk(tmp_path, GOOD)
    with pytest.raises(ProfileError) as e:
        pr.rename_profile("mock", "bad/name")
    assert e.value.code == "profile_name_invalid"


def test_rename_profile_accepts_a_capitalized_name(tmp_path):
    pr = mk(tmp_path, GOOD)
    pr.rename_profile("mock", "Mi Perfil")
    assert "Mi Perfil" in pr.base()["profiles"]


def test_delete_profile(tmp_path):
    pr = mk(tmp_path, GOOD)  # default="mock", also has "local"
    pr.write_profile("third", phase_models=ALL_MOCK)  # so "mock" deleting isn't also last_profile
    pr.delete_profile("local")
    assert "local" not in pr.base()["profiles"]
    with pytest.raises(ProfileError) as e:
        pr.delete_profile("mock")  # it is the default
    assert e.value.code == "profile_active"
    with pytest.raises(ProfileError):
        pr.delete_profile("ghost")


def test_cannot_delete_the_last_profile(tmp_path):
    pr = mk(tmp_path, {"default": "only", "profiles": {"only": {"enabled": True, "env": {"CODECOME_MODEL": "a/b"}}}})
    with pytest.raises(ProfileError) as e:
        pr.delete_profile("only")
    assert e.value.params.get("reason") == "last_profile"


def test_profile_crud_api_is_admin_only(c, monkeypatch):
    monkeypatch.setattr(main, "ADMINS", {"someone-else"})
    r = c.put("/api/settings/profiles/newone", json={})
    assert r.status_code == 403
    assert c.delete("/api/settings/profiles/local").status_code == 403
    assert c.put("/api/settings/profiles/mock/phases/1", json={"model": None}).status_code == 403


def test_profile_crud_api(c):
    assert c.put("/api/settings/profiles/newone", json={}).json()["detail"]["code"] == "profile_incomplete"
    r = c.put("/api/settings/profiles/newone", json={"phase_models": ALL_MOCK})
    assert r.status_code == 201
    assert any(p["name"] == "newone" for p in r.json()["profiles"])
    r = c.put("/api/settings/profiles/newone", json={"new_name": "renamed"})
    assert any(p["name"] == "renamed" for p in r.json()["profiles"])
    ok = c.delete("/api/settings/profiles/renamed")
    assert ok.status_code == 200
    assert not any(p["name"] == "renamed" for p in ok.json()["profiles"])


def test_mock_model_is_the_id_opencodes_test_provider_defines(tmp_path):
    # Seen for real 2026-11-30 on the first server: `Model not found: test/mock. Did you mean: mockmodel?`.
    # The built-in mock used to be called "mock"; a stored pick of that must still launch.
    import json
    from app.profiles import Profiles
    from app.providers import Providers
    from app.settings import Settings
    prov = Providers(tmp_path / "providers.json")
    (tmp_path / "providers.json").write_text(json.dumps({"providers": {"mock": {
        "kind": "mock", "label": "Mock", "opencode_provider_id": "test",
        "models": {"mock": {"label": "Mock model", "enabled": True}}}}}))
    (tmp_path / "profiles.json").write_text(json.dumps({"default": "mock", "profiles": {"mock": {
        "enabled": True, "env": {}, "phase_env": {}, "phase_models": {"1": "mock/mock"}}}}))
    pr = Profiles(tmp_path / "profiles.json", Settings(tmp_path / "settings.json"), providers=prov)
    assert pr.env("mock", "phase-1")["CODECOME_MODEL"] == "test/mockmodel"
    assert pr.env("mock", "phase-2", model="mock/mock")["CODECOME_MODEL"] == "test/mockmodel"


def test_add_profile_dialog_never_edits_an_existing_one(c):
    # User, 2026-12-01: "Add profile" is now a full dialog; typing a taken name must not edit that profile.
    r = c.put("/api/settings/profiles/mock", json={"create": True, "enabled": False})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "profile_exists"
    assert next(p for p in c.get("/api/settings").json()["profiles"] if p["name"] == "mock")["enabled"] is True
    r = c.put("/api/settings/profiles/Brand New one", json={"create": True, "phase_models": ALL_MOCK})
    assert r.status_code == 201 and any(p["name"] == "Brand New one" for p in r.json()["profiles"])


def test_rename_accepts_the_same_length_as_a_name(c):
    long = "A profile name that is longer than 24 chars"
    r = c.put("/api/settings/profiles/newbie", json={"create": True, "phase_models": ALL_MOCK})
    assert r.status_code == 201
    r = c.put("/api/settings/profiles/newbie", json={"new_name": long})
    assert r.status_code == 201 and any(p["name"] == long for p in r.json()["profiles"])


# ---- AR-02: a profile may pass only a short list of variables to a phase

def test_a_profile_cannot_hand_code_or_a_foreign_host_to_a_phase(tmp_path):
    bad = {"default": "mock", "profiles": {"mock": {"enabled": True, "phase_models": ALL_MOCK, "env": {
        "MOCKLLM_PORT": "1" + "@evil.example:80/x#",
        "OPENCODE_CONFIG_CONTENT": '{"plugin": ["x"]}',
        "OPENCODE_CONFIG": "/tmp/evil.json",
        "CODECOME_CODEQL_BIN": "/tmp/evil",
        "OLLAMA_HOST": "evil:1",
        "CODECOME_BUSY_STALL_TIMEOUT": "600",
    }, "phase_env": {"1": {"OPENCODE_PERMISSION": "{}", "MOCKLLM_PORT": "18081"}}}}}
    pr = mk(tmp_path, bad)
    env = pr.env("mock", "phase-1")
    assert env["MOCKLLM_PORT"] == "18081" and env["CODECOME_BUSY_STALL_TIMEOUT"] == "600"
    assert not {"OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG", "CODECOME_CODEQL_BIN", "OLLAMA_HOST", "OPENCODE_PERMISSION"} & set(env)
    assert pr.env("mock", "phase-2")["MOCKLLM_PORT"] == "18080"  # the bad port is dropped, ours goes in its place
    left = pr.ignored_env()
    assert "mock: OPENCODE_CONFIG_CONTENT" in left and "mock: MOCKLLM_PORT" in left and "mock: OLLAMA_HOST" in left


def test_launch_env_checks_the_value_not_only_the_name():
    from app.profiles import launch_env
    assert launch_env({"MOCKLLM_PORT": "18080"})[0] == {"MOCKLLM_PORT": "18080"}
    for port in ("80", "1023", "65536", "18080.evil", " 18080", "18080\n", "0x4650", ""):
        assert launch_env({"MOCKLLM_PORT": port})[0] == {}, port
    assert launch_env({"CODECOME_BUSY_STALL_TIMEOUT": "0"})[0] == {}
    assert launch_env({"CODECOME_BUSY_STALL_TIMEOUT": "90"})[0] == {"CODECOME_BUSY_STALL_TIMEOUT": "90"}
    ok, left = launch_env({"CODECOME_MODEL": "x/y", "PATH": "/"})
    assert ok == {} and left == ["PATH"]  # the model is handled apart, silently


def test_the_demo_runs_without_docker_because_the_worker_says_so_not_the_profile(tmp_path):
    pr = mk(tmp_path, GOOD)
    assert pr.env("mock", "phase-2")["CODECOME_ALLOW_NO_SANDBOX"] == "1"
