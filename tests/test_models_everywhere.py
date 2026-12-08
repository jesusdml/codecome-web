# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""A change made in Settings reaches every place that needs it: opencode's own file (it refuses a model
it does not list) and the name under which opencode reads Anthropic's key. Both failed up to 1.2.2."""
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from app import apikeys, opencode_cfg
from app.profiles import Profiles
from app.providers import Providers
from tools import mock_llm

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture()
def pr(tmp_path):
    return Providers(tmp_path / "providers.json")


def oc(tmp_path):
    """What the worker would write for opencode (AR-02: the web writes none of it)."""
    return opencode_cfg.build(Providers(tmp_path / "providers.json").snapshot(),
                              opencode_cfg.load_local(tmp_path / "opencode.local.json", log=lambda m: None))["provider"]


def lab(pr, url="http://gpu.test:11434/v1", **kw):
    return pr.write_provider("Lab", kind="local", label="Lab", base_url=url, **kw)["opencode_provider_id"]


def test_a_model_added_in_settings_is_listed_for_opencode(pr, tmp_path):
    pid = lab(pr)
    pr.set_model("Lab", "small:32k")
    assert oc(tmp_path)[pid]["models"]["small:32k"] == {"limit": {"context": 65536, "output": 4096}}
    pr.set_model("Lab", "small:32k", context=8192)
    assert oc(tmp_path)[pid]["models"]["small:32k"]["limit"] == {"context": 8192, "output": 4096}
    pr.set_model("Lab", "small:32k", enabled=False)  # switching it off keeps what was set
    assert oc(tmp_path)[pid]["models"]["small:32k"]["limit"]["context"] == 8192
    pr.remove_model("Lab", "small:32k")
    assert oc(tmp_path)[pid]["models"] == {}


def test_a_hand_written_entry_is_added_to_but_never_taken_from(pr, tmp_path, monkeypatch):
    local = tmp_path / "opencode.local.json"  # the administrator's own entries
    local.write_text(json.dumps({"provider": {"mine": {
        "options": {"baseURL": "http://gpu.test:11434/v1", "timeout": 5},
        "models": {"tuned": {"limit": {"context": 111111, "output": 7}}}}}}))
    local.chmod(0o644)
    monkeypatch.setenv("CODECOME_OPENCODE_LOCAL", str(local))
    assert lab(pr) == "mine"
    pr.set_model("Lab", "tuned")
    pr.set_model("Lab", "new")
    assert oc(tmp_path)["mine"]["models"]["tuned"]["limit"] == {"context": 111111, "output": 7}
    assert "new" in oc(tmp_path)["mine"]["models"]
    pr.remove_model("Lab", "tuned")
    pr.delete_provider("Lab")
    assert "tuned" in oc(tmp_path)["mine"]["models"] and oc(tmp_path)["mine"]["options"]["timeout"] == 5


def test_an_installation_without_them_is_repaired(pr, tmp_path):
    f = tmp_path / "providers.json"  # what an older version left: models, an address, but no id in opencode's file
    f.write_text(json.dumps({"providers": {"Lab": {
        "kind": "local", "label": "Lab", "base_url": "http://gpu.test:11434/v1", "has_api_key": False,
        "models": {"a": {"label": "a", "enabled": True}, "b": {"label": "b", "enabled": True}}}}}))
    assert pr.normalize_ids() == ["providers.json: opencode ids assigned"]
    assert pr.normalize_ids() == []
    pid = next(p["opencode_provider_id"] for p in pr.admin_view()["providers"] if p["id"] == "Lab")
    assert set(oc(tmp_path)[pid]["models"]) == {"a", "b"}


def test_editing_a_provider_reaches_opencode_and_keeps_the_rest(pr, tmp_path):
    pid = lab(pr)
    pr.set_model("Lab", "a", context=16384)
    lab(pr, url="http://other.test/v1", has_api_key=True)
    entry = oc(tmp_path)[pid]
    assert entry["options"] == {"baseURL": "http://other.test/v1", "apiKey": "{env:CCW_LAB_API_KEY}"}
    assert entry["models"]["a"]["limit"]["context"] == 16384
    lab(pr, url="http://other.test/v1")  # edited again with the key field blank
    assert oc(tmp_path)[pid]["options"]["apiKey"] == "{env:CCW_LAB_API_KEY}"
    assert pr.admin_view()["providers"][-1]["has_api_key"]


def test_deleting_a_provider_removes_its_entry(pr, tmp_path):
    pid = lab(pr)
    pr.set_model("Lab", "a")
    pr.delete_provider("Lab")
    assert pid not in oc(tmp_path)


def test_the_web_key_of_the_chosen_anthropic_provider_reaches_opencode(pr, tmp_path):
    pr.write_provider("Team A", kind="anthropic", label="A", base_url=None, has_api_key=True)
    pr.set_model("Team A", "claude-x")
    profiles = Profiles(tmp_path / "profiles.json", providers=pr)
    profiles.write_profile("p", phase_models={k: "Team A/claude-x" for k in "123456"})
    pick = profiles.pick("p", "phase-1")
    assert (pick.provider, pick.kind, pick.opencode_id, pick.has_api_key) == ("Team A", "anthropic", "anthropic", True)
    plan = apikeys.plan(provider=pick.provider, kind=pick.kind, opencode_id=pick.opencode_id, entry={},
                        has_api_key=pick.has_api_key, stored={"CCW_TEAM_A_API_KEY": "web"},
                        environ={"ANTHROPIC_API_KEY": "from-worker-env"}, auth={}, profile_env=pick.env)
    assert plan.env == {"ANTHROPIC_API_KEY": "web"} and plan.source == "settings" and plan.anthropic_ref


@pytest.mark.skipif(not shutil.which("opencode"), reason="opencode is not on PATH")
def test_real_opencode_runs_a_model_added_only_from_settings(pr, tmp_path):
    srv = mock_llm.serve(REPO / "config" / "mock" / "phase1.json", port=0, quiet=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        pid = lab(pr, url=f"http://127.0.0.1:{srv.server_address[1]}/v1")
        pr.set_model("Lab", "bugfinder:32k")
        for d in ("home", "empty"):
            (tmp_path / d).mkdir()
        cfg = tmp_path / "generated" / "opencode.json"  # written the way the worker writes it
        opencode_cfg.write_effective(cfg, opencode_cfg.build(pr.snapshot(), {"provider": {}}))
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin:" + str(Path(shutil.which("opencode")).parent),
               "HOME": str(tmp_path / "home"), "OPENCODE_CONFIG": str(cfg),
               "OPENCODE_DISABLE_MODELS_FETCH": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1"}
        r = subprocess.run(["opencode", "run", "--pure", "--format", "json", "--model", f"{pid}/bugfinder:32k",
                            "--title", "t", "hello"], cwd=tmp_path / "empty", env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=90)
        assert r.returncode == 0 and '"type":"text"' in r.stdout, r.stdout + r.stderr
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_provider_whose_name_starts_with_a_digit_is_cleaned_up_too(pr, tmp_path):
    pid = pr.write_provider("4090 box", kind="local", label="x", base_url="http://gpu.test/v1")["opencode_provider_id"]
    pr.set_model("4090 box", "a")
    pr.remove_model("4090 box", "a")
    assert oc(tmp_path)[pid]["models"] == {}
    pr.delete_provider("4090 box")
    assert pid not in oc(tmp_path)


def test_similar_names_and_shared_addresses_get_their_own_entry(pr, tmp_path):
    a = pr.write_provider("Ollama del portatil A", kind="local", label="A", base_url="http://a.test/v1")
    b = pr.write_provider("Ollama del portatil B", kind="local", label="B", base_url="http://b.test/v1")
    c = pr.write_provider("Account", kind="local", label="C", base_url="http://a.test/v1", has_api_key=True)
    ids = [x["opencode_provider_id"] for x in (a, b, c)]
    assert len(set(ids)) == 3
    assert [oc(tmp_path)[i]["options"]["baseURL"] for i in ids] == ["http://a.test/v1", "http://b.test/v1", "http://a.test/v1"]
    again = pr.write_provider("Ollama del portatil B", kind="local", label="B2", base_url="http://b.test/v1")
    assert again["opencode_provider_id"] == ids[1]


def test_entries_shared_by_an_older_version_are_separated_at_start(pr, tmp_path):
    pr.write_provider("One", kind="local", label="One", base_url="http://one.test/v1")
    pr.write_provider("Two", kind="local", label="Two", base_url="http://two.test/v1")
    data = json.loads((tmp_path / "providers.json").read_text())
    data["providers"]["Two"]["opencode_provider_id"] = data["providers"]["One"]["opencode_provider_id"]
    (tmp_path / "providers.json").write_text(json.dumps(data))
    pr.normalize_ids()
    got = {p["id"]: p["opencode_provider_id"] for p in pr.admin_view()["providers"] if p["kind"] == "local"}
    assert got["One"] != got["Two"]
    assert {k: oc(tmp_path)[v]["options"]["baseURL"] for k, v in got.items()} == {
        "One": "http://one.test/v1", "Two": "http://two.test/v1"}


def test_removing_a_key_keeps_the_provider_and_drops_the_reference(pr, tmp_path):
    pid = lab(pr, has_api_key=True)
    pr.set_model("Lab", "m1")
    pr.forget_api_key("Lab")
    assert "apiKey" not in oc(tmp_path)[pid]["options"] and "m1" in oc(tmp_path)[pid]["models"]
    assert next(p for p in pr.admin_view()["providers"] if p["id"] == "Lab")["has_api_key"] is False


def test_models_that_lived_in_profiles_json_become_visible_assignments(pr, tmp_path):
    pid = lab(pr)
    pr.set_model("Lab", "m1")
    (tmp_path / "profiles.json").write_text(json.dumps({"default": "mock", "profiles": {
        "mock": {"env": {"CODECOME_MODEL": "test/mockmodel", "MOCKLLM_PORT": "1"}},
        "api": {"env": {"CODECOME_MODEL": "anthropic/not-in-settings"},
                "phase_env": {"4": {"CODECOME_MODEL": f"{pid}/m1"}}}}}))
    profiles = Profiles(tmp_path / "profiles.json", providers=pr)
    assert profiles.adopt_env_models() == [f"mock: {k}" for k in "123456"] + ["api: 4"]
    d = profiles.base()["profiles"]
    assert d["mock"]["phase_models"] == {k: "mock/mockmodel" for k in "123456"}
    assert d["mock"]["env"] == {"MOCKLLM_PORT": "1"}
    assert d["api"]["phase_models"] == {"4": "Lab/m1"} and d["api"]["phase_env"] == {}
    assert profiles.missing_phases(d["api"]["phase_models"]) == ["1", "2", "3", "5", "6"]
    assert profiles.adopt_env_models() == []
