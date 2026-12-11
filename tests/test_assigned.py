# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Who is not an administrator works with the profile they were given, and only with that."""
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from app import safe_extract
from app import accounts, assigned, main
from app.auth import Auth, hash_password
from app.itemdb import ItemDB
from app.jobs import JobDB
from tests.test_api import PW
from tests.test_settings import setup

ORIGIN = {"origin": "http://testserver"}


@pytest.fixture()
def world(monkeypatch, tmp_path):
    pr, s, pv = setup(tmp_path)
    root = tmp_path / "CodeCome"
    (root / "src").mkdir(parents=True)
    path = tmp_path / "users.json"
    h = hash_password(PW)
    path.write_text(json.dumps({"ana": h, "bob": h}))
    path.chmod(0o600)
    a = Auth({}, users_path=path)
    a.reload()
    for name, value in [("profiles", pr), ("providers", pv), ("settings", s), ("auth", a), ("ADMINS", {"ana"}),
                        ("CODECOME_ROOT", root), ("jobs", JobDB(tmp_path / "jobs.db")), ("db", ItemDB(root)),
                        ("UPLOADS_DIR", tmp_path / "uploads")]:
        monkeypatch.setattr(main, name, value)
    return root, path


def client(user):
    c = TestClient(main.app, headers=ORIGIN)
    assert c.post("/api/login", json={"username": user, "password": PW}).status_code == 200
    return c


def give(admin, profile, to="bob"):
    return admin.put(f"/api/users/{to}/profile", json={"profile": profile})


def code_of(r):
    return r.json()["detail"]["code"]


def row(admin, name="bob"):
    return next(u for u in admin.get("/api/users").json()["users"] if u["name"] == name)


def launches(node):
    if isinstance(node, dict):
        yield from ([node["launch"]] if isinstance(node.get("launch"), dict) else [])
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            yield from launches(v)


def test_without_a_profile_he_can_look_but_neither_upload_nor_launch(world):
    bob, ana = client("bob"), client("ana")
    mine = bob.get("/api/settings").json()
    assert mine["my_profile"] == {"name": None, "problem": "none", "sample": False} and not mine["can_upload"]
    for path, body in [("/api/jobs", {"action": "phase-1"}), ("/api/upload/sample", {})]:
        r = bob.post(path, json=body)
        assert r.status_code == 403 and code_of(r) == "no_profile_assigned", path
    seen = list(launches(bob.get("/api/audit").json()))
    assert seen and all(not x["allowed"] and x["reasons"][0]["code"] == "no_profile_assigned" for x in seen)
    assert row(ana)["profile_problem"] == "none"
    assert row(ana, "ana")["profile_problem"] is None  # administrators need none
    assert ana.get("/api/settings").json()["my_profile"] is None


def test_with_a_profile_he_uploads_and_launches_with_it_not_with_the_active_one(world):
    root, path = world
    bob, ana = client("bob"), client("ana")
    assert give(ana, "mock").status_code == 200
    assert accounts.parse(json.loads(path.read_text())).profile("bob") == "mock"
    assert bob.get("/api/me").status_code == 200  # an assignment does not sign anybody out
    mine = bob.get("/api/settings").json()
    assert mine["can_upload"] and mine["default_profile"] == "mock" and mine["my_profile"]["problem"] is None
    (root / "src" / "own.py").write_text("print(1)\n")
    assert bob.post("/api/jobs", json={"action": "phase-1"}).status_code == 201
    assert main.jobs.list_jobs(None)[0]["profile"] == "mock"


def test_the_sample_runs_with_mock_whatever_the_profile(world):
    root, _ = world
    bob, ana = client("bob"), client("ana")
    give(ana, "api")
    shutil.rmtree(root / "src")
    shutil.copytree(main.SAMPLE_DIR, root / "src")
    assert assigned.is_sample(root, main.SAMPLE_DIR)
    view = bob.get("/api/settings").json()
    picks = next(p for p in view["profiles"] if p["name"] == "api")["phase_models"]
    assert set(picks.values()) == {assigned.MOCK_MODEL}
    assert bob.post("/api/jobs", json={"action": "phase-1"}).status_code == 201
    job = main.jobs.list_jobs(None)[0]
    assert (job["profile"], job["model"]) == ("api", assigned.MOCK_MODEL)


@pytest.mark.parametrize("change", [
    lambda src: (src / "app.py").write_text("changed\n"),
    lambda src: (src / "extra.py").write_text("x\n"),
    lambda src: (src / "requirements.txt").unlink(),
])
def test_anything_else_is_not_the_sample(world, change):
    root, _ = world
    shutil.rmtree(root / "src")
    shutil.copytree(main.SAMPLE_DIR, root / "src")
    change(root / "src")
    assert not assigned.is_sample(root, main.SAMPLE_DIR)


def test_the_administrator_is_told_when_the_given_profile_stops_working(world):
    ana = client("ana")
    assert code_of(give(ana, "nope")) == "profile_not_found"
    give(ana, "api")
    assert row(ana)["profile_problem"] is None
    main.providers.remove_model("cloud", "strong")
    assert row(ana)["profile_problem"] == "incomplete"
    give(ana, None)
    assert row(ana)["profile_problem"] == "none"


def test_a_renamed_profile_stays_with_whoever_had_it(world):
    ana = client("ana")
    give(ana, "mock")
    r = ana.put("/api/settings/profiles/mock", json={"new_name": "demo"})
    assert r.status_code == 201, r.text
    assert (row(ana)["profile"], row(ana)["profile_problem"]) == ("demo", None)


def test_only_administrators_assign(world):
    r = give(client("bob"), "api")
    assert r.status_code == 403


def test_the_mock_gets_its_port_from_a_profile_made_in_the_web(world):
    assert main.profiles.pick("api", "phase-1", assigned.MOCK_MODEL).env["MOCKLLM_PORT"] == "18080"
    assert "MOCKLLM_PORT" not in main.profiles.pick("api", "phase-1").env  # a real model gets none


def test_what_codeql_leaves_in_src_does_not_end_the_free_sample(world):
    root, _ = world
    shutil.rmtree(root / "src")
    shutil.copytree(main.SAMPLE_DIR, root / "src")
    (root / "src" / "_codeql_detected_source_root").symlink_to(".")
    assert assigned.is_sample(root, main.SAMPLE_DIR)


def test_a_rename_that_cannot_reach_the_users_file_changes_nothing(world, monkeypatch):
    ana = client("ana")
    give(ana, "mock")

    def full_disk(_mutate):
        raise OSError("no space left")

    monkeypatch.setattr(main.auth, "change", full_disk)
    r = ana.put("/api/settings/profiles/mock", json={"new_name": "demo"})
    assert r.status_code == 500 and code_of(r) == "users_not_saved"
    names = [p["name"] for p in ana.get("/api/settings").json()["profiles"]]
    assert "mock" in names and "demo" not in names
    assert row(ana)["profile"] == "mock"


def test_addresses_and_key_hints_are_only_for_administrators(world):
    main.providers.write_provider("box", kind="local", label="Box", base_url="http://models.example:11434/v1")
    seen = {p["id"]: p for p in client("bob").get("/api/settings").json()["providers"]}
    assert "base_url" not in seen["box"] and seen["box"]["api_key"] == {"set": False}
    assert set(seen["cloud"]["api_key"]) == {"set"}
    full = {p["id"]: p for p in client("ana").get("/api/settings").json()["providers"]}
    assert full["box"]["base_url"] == "http://models.example:11434/v1"


def test_the_downloaded_sample_uploaded_back_is_audited_like_any_code(world, tmp_path):
    root, _ = world
    bob, ana = client("bob"), client("ana")
    give(ana, "api")
    r = bob.get("/api/sample.zip")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    archive = tmp_path / "codecome-sample.zip"
    archive.write_bytes(r.content)
    shutil.rmtree(root / "src")
    safe_extract.extract(archive, tmp_path / "out")
    top = tmp_path / "out" / "sample-app"
    shutil.copytree(top if top.is_dir() else tmp_path / "out", root / "src")
    assert (root / "src" / "app.py").is_file()
    assert not assigned.is_sample(root, main.SAMPLE_DIR)
    assert bob.get("/api/settings").json()["my_profile"]["sample"] is False


def test_on_the_sample_he_may_choose_his_own_profile_at_launch(world):
    root, _ = world
    bob, ana = client("bob"), client("ana")
    give(ana, "api")
    shutil.rmtree(root / "src")
    shutil.copytree(main.SAMPLE_DIR, root / "src")
    assert bob.post("/api/jobs", json={"action": "phase-1", "own": True}).status_code == 201
    job = main.jobs.list_jobs(None)[0]
    assert job["profile"] == "api" and job["model"] != assigned.MOCK_MODEL
    # choosing "own" never lets him pick a model or somebody else's profile
    assert bob.post("/api/jobs", json={"action": "phase-1", "own": True, "model": "mock/mockmodel"}).status_code == 403
    assert bob.post("/api/jobs", json={"action": "phase-1", "own": True, "profile": "mock"}).status_code == 403


def test_choosing_mock_never_becomes_a_real_run_if_the_audit_changed(world):
    root, _ = world
    bob, ana = client("bob"), client("ana")
    give(ana, "api")
    shutil.rmtree(root / "src")
    shutil.copytree(main.SAMPLE_DIR, root / "src")
    (root / "src" / "extra.py").write_text("print(1)\n")  # no longer the sample, with the question still open
    r = bob.post("/api/jobs", json={"action": "phase-1", "own": False})
    assert r.status_code == 409 and code_of(r) == "sample_changed" and not main.jobs.list_jobs(None)
    assert bob.post("/api/jobs", json={"action": "phase-1"}).status_code == 201  # an ordinary launch


def test_leftover_folder_names_are_only_for_administrators(world):
    (main.CODECOME_ROOT / "src.client-x").mkdir()
    admin, bob = client("ana"), client("bob")
    assert admin.get("/api/audit").json()["warnings"][0]["params"] == {"count": 1, "names": ["src.client-x"]}
    assert bob.get("/api/audit").json()["warnings"][0]["params"] == {"count": 1, "names": []}
