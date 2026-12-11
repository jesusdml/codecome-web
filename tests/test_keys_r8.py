# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""R8: which key reaches what. AR-04: no key in what gets written. (docs/DISENO-R8-AR04.md)"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.runner import fs_clock
from app import apikeys, opencode_cfg, redact

REPO = Path(__file__).resolve().parent.parent
# Made up, and split so the release's leak scan stays strict.
LAB = "lab-" + "K" * 20 + "0123456789abcdef"
ANT = "sk-" + "ant-made-up-" + "Z9y8X7w6" * 6
OTHER = {"CCW_OTHER_API_KEY": "other-" + "q" * 20, "GROQ_API_KEY": "groq-" + "w" * 20}
REF = {"options": {"apiKey": "{env:CCW_LAB_API_KEY}"}}


def plan(kind="local", entry=None, has=False, stored=None, environ=None, auth=None, provider="Lab", oid=None):
    return apikeys.plan(provider=provider, kind=kind, opencode_id=oid or ("anthropic" if kind == "anthropic" else "ccw-lab"),
                        entry=entry or {}, has_api_key=has, stored={**(stored or {})}, environ=environ or {},
                        auth=auth or {}, profile_env={})


SOURCES = {"settings": ({"CCW_LAB_API_KEY": ANT + "1"}, {}, {}),
           "system": ({"ANTHROPIC_API_KEY": ANT + "2"}, {}, {}),
           "worker.env": ({}, {"ANTHROPIC_API_KEY": ANT + "3"}, {}),
           "auth.json": ({}, {}, {"anthropic": {"type": "api", "key": ANT + "4"}})}


@pytest.mark.parametrize("first", list(SOURCES))
@pytest.mark.parametrize("second", list(SOURCES))
def test_anthropic_takes_the_first_source_that_has_a_key(first, second):
    stored, environ, auth = {}, {**OTHER}, {}
    for name in (first, second):
        s, e, a = SOURCES[name]
        stored.update(s), environ.update(e), auth.update(a)
    p = plan("anthropic", stored=stored, environ=environ, auth=auth)
    winner = min((first, second), key=list(SOURCES).index)
    assert p.source == winner
    if winner == "auth.json":
        assert p.env == {} and not p.anthropic_ref and p.auth_entry["key"] == ANT + "4"
    else:
        n = list(SOURCES).index(winner) + 1
        assert p.env == {"ANTHROPIC_API_KEY": ANT + str(n)} and p.anthropic_ref


def test_a_local_provider_gets_its_own_key_and_nothing_else():
    p = plan(entry=REF, has=True, stored={"CCW_LAB_API_KEY": LAB, **OTHER, "ANTHROPIC_API_KEY": ANT}, environ=OTHER)
    assert p.env == {"CCW_LAB_API_KEY": LAB} and p.source == "settings" and LAB not in p.describe()


def test_a_manual_entry_takes_its_variable_from_worker_env_too():
    entry = {"options": {"apiKey": "{env:GROQ_API_KEY}"}}
    assert plan(entry=entry, environ=OTHER).env == {"GROQ_API_KEY": OTHER["GROQ_API_KEY"]}
    assert plan(entry=entry, stored={"GROQ_API_KEY": LAB}, environ=OTHER).env == {"GROQ_API_KEY": LAB}


@pytest.mark.parametrize("kw,variable", [
    (dict(entry=REF, has=True), "CCW_LAB_API_KEY"),
    (dict(has=True), "CCW_LAB_API_KEY"),
    (dict(entry={"options": {"apiKey": "{env:GROQ_API_KEY}"}}), "GROQ_API_KEY"),
    (dict(kind="anthropic", environ=OTHER), "CCW_LAB_API_KEY"),
])
def test_a_missing_key_is_said_before_anything_runs(kw, variable):
    with pytest.raises(apikeys.KeyMissing) as e:
        plan(**kw)
    assert e.value.params == {"provider": "Lab", "variable": variable}


def test_a_server_without_a_key_and_the_mock_get_nothing():
    assert plan(stored={**OTHER}, environ=OTHER).env == {}
    assert plan("mock", entry={"options": {"baseURL": "{env:MOCKLLM_PORT}"}}, environ=OTHER).env == {}
    assert plan(auth={"ccw-lab": {"type": "api", "key": LAB}}).source == "auth.json"


def test_opencodes_credentials_are_only_read_from_a_plain_file(tmp_path):
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"anthropic": {"key": ANT}, "junk": "x"}))
    assert apikeys.read_auth(path) == {"anthropic": {"key": ANT}}
    (tmp_path / "link").symlink_to(path)
    assert apikeys.read_auth(tmp_path / "link") == {}
    path.write_text("[1]")
    assert apikeys.read_auth(path) == {}
    path.write_text("x" * (apikeys.AUTH_MAX + 1))
    assert apikeys.read_auth(path) == {}
    assert apikeys.auth_path({"XDG_DATA_HOME": "/d"}).as_posix() == "/d/opencode/auth.json"


def test_every_known_key_is_listed_for_redaction():
    got = apikeys.known_secrets({"CCW_LAB_API_KEY": LAB}, {**OTHER, "PATH": "/bin:/usr/bin", "MYVAR": "referenced-v"},
                                {"openai": {"access": ANT, "refresh": ANT + "r"}}, referenced=["MYVAR"])
    assert set(got.values()) == {LAB, *OTHER.values(), "referenced-v", ANT, ANT + "r"}


def test_the_generator_names_anthropics_variable_only_when_asked(tmp_path):
    pr = type("P", (), {"snapshot": lambda self: {"providers": {}}})()
    _, plain = opencode_cfg.generate(pr, dest=tmp_path / "d" / "oc.json", local=tmp_path / "none", log=lambda m: None)
    assert "anthropic" not in plain["provider"]
    _, named = opencode_cfg.generate(pr, dest=tmp_path / "d" / "oc.json", local=tmp_path / "none", log=lambda m: None,
                                     anthropic_key_ref=True)
    assert named["provider"]["anthropic"] == {"options": {"apiKey": "{env:ANTHROPIC_API_KEY}"}}


# ---------- redaction ----------

R = redact.Redactor({"LAB": LAB, "ANT": ANT, "SHORT": "abc1234", "EIGHT": "abcd1234"})


def test_whole_values_are_replaced_and_the_rest_is_untouched():
    assert R.text(f"a {LAB} b {ANT}{LAB}") == "a [redacted:LAB] b [redacted:ANT][redacted:LAB]"
    clean = "nothing here: sk-" + "ant-someone-elses-key-in-the-audited-code abc1234"
    assert R.text(clean) == clean
    assert R.text("x abcd1234 y") == "x [redacted:EIGHT] y"


def test_a_key_broken_by_line_wrapping_is_still_hidden():
    for cut in range(len(ANT) + 1):
        out = R.text(f"│ {ANT[:cut]} │\n│ {ANT[cut:]} │")
        for piece in (ANT[:cut], ANT[cut:]):
            assert len(piece) < 16 or piece not in out, cut


def test_ten_megabytes_are_quick():
    r = redact.Redactor({f"K{i}": f"key-{i}-" + "abcdefgh" * 12 for i in range(10)})
    text = ("some ordinary output line of a phase, nothing secret\n" * 200_000)
    start = time.monotonic()
    assert r.text(text) == text
    assert time.monotonic() - start < 3


def test_the_pump_writes_the_output_without_the_keys(tmp_path):
    read, write = os.pipe()
    log = os.open(tmp_path / "log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    pump = redact.LogPump(read, log, R)
    pump.start()
    for byte in f"\x1b[31mkey={LAB}\x1b[0m\nlast without newline {ANT}".encode():
        os.write(write, bytes([byte]))
    os.close(write)
    pump.join(5)
    os.close(log)
    assert (tmp_path / "log").read_text() == "key=[redacted:LAB]\nlast without newline [redacted:ANT]"


def test_what_a_phase_wrote_is_cleaned_without_following_links(tmp_path):
    root = tmp_path / "ws"
    def write(rel):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"\xff " + LAB.encode())

    write("itemdb/notes/old.md")
    time.sleep(0.05)
    since = fs_clock(root)
    for rel in ("itemdb/notes/new.md", "tmp/t.jsonl", "src/code.py"):
        write(rel)
    outside = tmp_path / "outside"
    outside.write_text(LAB)
    (root / "runs").mkdir()
    (root / "runs" / "link").symlink_to(outside)
    os.link(outside, root / "runs" / "hard")
    said = []
    assert redact.scrub_tree(root, ("tmp", "itemdb", "runs"), since, R, log=said.append) == 2
    assert (root / "itemdb/notes/new.md").read_bytes() == b"\xff [redacted:LAB]"
    assert outside.read_text() == LAB and LAB in (root / "itemdb/notes/old.md").read_text(errors="replace")
    assert LAB in (root / "src/code.py").read_text(errors="replace")
    assert any("not checked" in m for m in said)


def test_backdated_file_is_still_scrubbed(tmp_path):
    since = fs_clock(tmp_path)
    (tmp_path / "tmp").mkdir()
    f = tmp_path / "tmp/t.jsonl"
    f.write_text(LAB)
    os.utime(f, (1, 1))  # `touch -d`: the modification date lies, the change time does not
    assert redact.scrub_tree(tmp_path, ("tmp",), since, R, log=lambda m: None) == 1
    assert LAB not in f.read_text()


def test_old_logs_are_cleaned_once(tmp_path):
    (tmp_path / "1.log").write_text(f"x {LAB}\n")
    assert redact.redact_old_logs(tmp_path, R, tmp_path / ".done") == 1
    assert LAB not in (tmp_path / "1.log").read_text()
    (tmp_path / "2.log").write_text(LAB)
    assert redact.redact_old_logs(tmp_path, R, tmp_path / ".done") == 0


# ---------- the other two that call a model's server ----------

def settings(tmp_path):
    from app.providers import Providers
    shutil.copy(REPO / "config" / "providers.example.json", tmp_path / "providers.json")
    pr = Providers(tmp_path / "providers.json")
    pr.write_provider("Claude", kind="anthropic", label="Claude", base_url=None)
    pr.set_model("Claude", "claude-sonnet-5-5")
    return pr


@pytest.mark.parametrize("source", ["worker.env", "auth.json"])
def test_discover_finds_the_key_where_a_phase_would(tmp_path, monkeypatch, source):
    from app import discovery
    from app.maintenance import make_discover_handler
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("CODECOME_OPENCODE_LOCAL", str(tmp_path / "none"))
    if source == "worker.env":
        monkeypatch.setenv("ANTHROPIC_API_KEY", ANT)
    else:
        auth = apikeys.auth_path()
        auth.parent.mkdir(parents=True)
        auth.write_text(json.dumps({"anthropic": {"type": "api", "key": ANT}}))
    used = []
    monkeypatch.setattr(discovery, "list_anthropic_models", lambda key: used.append(key) or ["m"])
    handler = make_discover_handler(tmp_path / "api_keys.env", settings(tmp_path))
    assert handler({"params": {"provider_id": "Claude"}}, None, lambda m: None)["models"] == ["m"]
    assert used == [ANT]


def test_key_plan_says_where_from_and_never_the_value(tmp_path):
    from app.profiles import Profiles
    pr = settings(tmp_path)
    Profiles(tmp_path / "profiles.json", providers=pr).write_profile(
        "p", phase_models={k: "Claude/claude-sonnet-5-5" for k in "123456"})
    data = json.loads((tmp_path / "profiles.json").read_text())
    data["default"] = "p"
    (tmp_path / "profiles.json").write_text(json.dumps(data))
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CODECOME_DATA": str(tmp_path / "data"),
           "CODECOME_PROFILES": str(tmp_path / "profiles.json"), "CODECOME_PROVIDERS": str(tmp_path / "providers.json"),
           "CODECOME_API_KEYS": str(tmp_path / "api_keys.env"), "CODECOME_OPENCODE_LOCAL": str(tmp_path / "none")}
    argv = [sys.executable, str(REPO / "worker.py"), "--key-plan"]
    missing = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
    assert missing.returncode == 2 and "Claude: NO KEY (CCW_CLAUDE_API_KEY)" in missing.stdout, missing.stderr
    found = subprocess.run(argv, env={**env, "ANTHROPIC_API_KEY": ANT}, capture_output=True, text=True, timeout=60)
    assert found.returncode == 0 and "key from worker.env" in found.stdout and ANT not in found.stdout
