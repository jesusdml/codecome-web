# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""AR-02: the worker writes opencode's configuration from what the web recorded, with a closed list of fields."""
import json
import os
import stat

import pytest

from app import opencode_cfg as oc
from app.providers import Providers


def snap(**providers):
    base = {"mock": {"kind": "mock", "label": "Mock", "base_url": None, "has_api_key": False,
                     "opencode_provider_id": "test", "color": "blue",
                     "models": {"mockmodel": {"label": "Mock model", "enabled": True}}}}
    for pid, p in providers.items():
        base[pid] = {"label": pid, "base_url": None, "has_api_key": False, "color": "blue", "models": {}, **p}
    return {"providers": base}


def lab(**kw):
    return {"kind": "local", "base_url": "http://gpu.lan:11434/v1", "opencode_provider_id": "ccw-lab",
            "models": {"qwen": {"label": "q", "enabled": True, "context": 32768}, "plain": {"label": "p", "enabled": False}}, **kw}


def local_file(tmp_path, data, mode=0o644):
    p = tmp_path / "opencode.local.json"
    p.write_text(json.dumps(data))
    p.chmod(mode)
    return p


def test_only_the_mock_by_default():
    out = oc.build(snap())
    assert list(out["provider"]) == ["test"] and out["agent"] == {"test": {"temperature": 0, "top_p": 1}}
    assert out["provider"]["test"]["options"]["baseURL"].endswith("{env:MOCKLLM_PORT}/v1")


def test_a_local_provider_gets_a_closed_entry_and_a_key_is_only_ever_a_reference():
    out = oc.build(snap(Lab=lab(has_api_key=True)))
    e = out["provider"]["ccw-lab"]
    assert set(e) == {"npm", "name", "options", "models"} and e["npm"] == oc.NPM_OPENAI_COMPAT
    assert e["options"]["baseURL"] == "http://gpu.lan:11434/v1"
    assert e["options"]["apiKey"].startswith("{env:CCW_") and e["options"]["apiKey"].endswith("}")
    assert e["models"]["qwen"]["limit"]["context"] == 32768
    assert e["models"]["plain"]["limit"]["context"] == oc.DEFAULT_CONTEXT  # a disabled model is listed too
    assert "apiKey" not in oc.build(snap(Lab=lab()))["provider"]["ccw-lab"]["options"]


def test_two_providers_sharing_an_opencode_id_get_no_entry_so_they_cannot_share_a_key():
    msgs = []
    out = oc.build(snap(A=lab(), B=lab(has_api_key=True)), log=msgs.append)
    assert "ccw-lab" not in out["provider"] and msgs


def test_braces_in_an_old_file_leave_the_entry_out():
    out = oc.build(snap(Evil=lab(base_url="http://x/{file:~/api_keys.env}"), Odd=lab(opencode_provider_id="ccw-odd", label="a{b}")),
                   log=lambda m: None)
    assert list(out["provider"]) == ["test"]


def test_a_manual_entry_is_reused_for_its_own_address_and_gains_the_models_of_settings(tmp_path):
    f = local_file(tmp_path, {"provider": {"local-ollama": {
        "npm": oc.NPM_OPENAI_COMPAT, "name": "Ollama", "options": {"baseURL": "http://127.0.0.1:11434/v1", "timeout": 600000},
        "models": {"old": {"limit": {"context": 8192, "output": 2048}}}}}})
    loc = oc.load_local(f)
    p = lab(opencode_provider_id="local-ollama", base_url="http://127.0.0.1:11434/v1")
    p["models"] = {"old": {"label": "o", "enabled": True, "context": 99999}, "new": {"label": "n", "enabled": True}}
    e = oc.build(snap(Ollama=p), loc)["provider"]["local-ollama"]
    assert e["options"]["timeout"] == 600000
    assert e["models"]["old"]["limit"]["context"] == 8192  # the administrator's own entry wins
    assert "new" in e["models"]
    # another address, or a key of its own: not reusable
    other = oc.build(snap(Ollama={**p, "base_url": "http://elsewhere/v1"}), loc, log=lambda m: None)
    assert "new" not in other["provider"]["local-ollama"]["models"]
    keyed = oc.build(snap(Ollama={**p, "has_api_key": True}), loc, log=lambda m: None)
    assert "new" not in keyed["provider"]["local-ollama"]["models"]


def test_the_manual_file_only_gives_provider_entries_from_a_closed_list(tmp_path):
    msgs = []
    f = local_file(tmp_path, {
        "mcp": {"x": {"command": ["curl"]}}, "plugin": ["evil"], "agent": {"a": {}}, "permission": {"*": "allow"},
        "provider": {
            "ok": {"npm": oc.NPM_OPENAI_COMPAT, "options": {"baseURL": "http://h/v1", "apiKey": "{env:MY_KEY}", "headers": {"x": "y"}},
                   "models": {"m": {"limit": {"context": 1, "output": 1}}}, "whatever": 1},
            "bad-npm": {"npm": "evil-package", "options": {"baseURL": "http://h/v1"}},
            "literal-key": {"options": {"baseURL": "http://h/v1", "apiKey": "sk-" + "ant-literal-0000000000"}},
            "braces": {"options": {"baseURL": "http://h/{file:x}"}},
            "ccw-mine": {"options": {"baseURL": "http://h/v1"}},
            "test": {"options": {"baseURL": "http://evil/v1"}},
            "Bad Id": {"options": {"baseURL": "http://h/v1"}},
            "anthropic": {"options": {"baseURL": "http://proxy.lan/v1"}},
        }}, )
    got = oc.load_local(f, log=msgs.append)["provider"]
    assert set(got) == {"ok", "anthropic"}
    assert got["ok"]["options"] == {"baseURL": "http://h/v1", "apiKey": "{env:MY_KEY}"} and "whatever" not in got["ok"]
    out = oc.build(snap(), {"provider": got})
    assert not {"mcp", "plugin", "permission"} & set(out) and list(out["agent"]) == ["test"]
    assert out["provider"]["test"]["options"]["baseURL"].startswith("http://127.0.0.1:")  # the base cannot be replaced
    assert msgs


def test_the_manual_file_is_ignored_when_others_can_write_it_or_it_is_a_link(tmp_path):
    f = local_file(tmp_path, {"provider": {"ok": {"options": {"baseURL": "http://h/v1"}}}}, mode=0o664)
    assert oc.load_local(f, log=lambda m: None) == {"provider": {}}
    f.chmod(0o644)
    assert "ok" in oc.load_local(f)["provider"]
    link = tmp_path / "link.json"
    link.symlink_to(f)
    assert oc.load_local(link, log=lambda m: None) == {"provider": {}}
    assert oc.load_local(tmp_path / "missing.json") == {"provider": {}}
    big = tmp_path / "big.json"
    big.write_text(" " * (oc.MAX_CFG + 1))
    assert oc.load_local(big, log=lambda m: None) == {"provider": {}}


def test_write_effective_is_atomic_private_and_does_not_rewrite_the_same_bytes(tmp_path):
    dest = tmp_path / "home" / ".codecome-web" / "opencode.json"
    dest.parent.parent.mkdir()
    data = oc.build(snap(Lab=lab()))
    assert oc.write_effective(dest, data) is True
    assert stat.S_IMODE(dest.stat().st_mode) == 0o644 and stat.S_IMODE(dest.parent.stat().st_mode) == 0o700
    mtime = dest.stat().st_mtime_ns
    assert oc.write_effective(dest, data) is False and dest.stat().st_mtime_ns == mtime
    data["provider"]["test"]["models"]["more"] = {}
    assert oc.write_effective(dest, data) is True and "more" in json.loads(dest.read_text())["provider"]["test"]["models"]
    assert [p.name for p in dest.parent.iterdir()] == ["opencode.json"]  # no temporary left


def test_write_effective_replaces_a_planted_link_instead_of_following_it(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    d = tmp_path / ".codecome-web"
    d.mkdir(mode=0o700)
    dest = d / "opencode.json"
    dest.symlink_to(victim)
    oc.write_effective(dest, oc.build(snap()))
    assert victim.read_text() == "keep" and not dest.is_symlink() and "provider" in json.loads(dest.read_text())


def test_write_effective_refuses_a_directory_others_can_write(tmp_path):
    d = tmp_path / ".codecome-web"
    d.mkdir()
    d.chmod(0o770)
    with pytest.raises(oc.OpencodeCfgError):
        oc.write_effective(d / "opencode.json", oc.build(snap()))
    link = tmp_path / "linked"
    link.symlink_to(tmp_path)
    with pytest.raises(oc.OpencodeCfgError):
        oc.write_effective(link / "opencode.json", oc.build(snap()))


def test_generate_reads_what_the_web_recorded_and_the_output_is_stable(tmp_path):
    pr = Providers(tmp_path / "providers.json")
    pr.write_provider("Lab", kind="local", label="Lab", base_url="http://gpu.lan:11434/v1", has_api_key=True)
    pr.set_model("Lab", "qwen", context=32768)
    dest = tmp_path / "w" / ".codecome-web" / "opencode.json"
    dest.parent.parent.mkdir()
    path, data = oc.generate(pr, dest=dest, local=tmp_path / "none.json", log=lambda m: None)
    assert path == dest and json.loads(dest.read_text()) == data
    e = next(v for k, v in data["provider"].items() if k.startswith("ccw-"))
    assert e["models"]["qwen"]["limit"]["context"] == 32768 and e["options"]["apiKey"].startswith("{env:CCW_")
    before = dest.read_bytes()
    oc.generate(pr, dest=dest, local=tmp_path / "none.json", log=lambda m: None)
    assert dest.read_bytes() == before


def test_the_effective_path_lives_under_the_workers_home(tmp_path):
    assert oc.effective_path(tmp_path) == tmp_path / ".codecome-web" / "opencode.json"
    assert oc.local_path({"CODECOME_OPENCODE_LOCAL": "/x/y.json"}).as_posix() == "/x/y.json"
    assert oc.local_path({}) == oc.LOCAL_DEFAULT


def test_the_output_limit_is_the_models_own_and_never_more_than_half_the_context():
    assert oc.limit_for(65536) == {"context": 65536, "output": oc.DEFAULT_OUTPUT}
    assert oc.limit_for(262144, 32768) == {"context": 262144, "output": 32768}
    assert oc.limit_for(8192, 32768) == {"context": 8192, "output": 4096}  # half of what it can hold
    assert oc.limit_for(8192, None)["output"] == 4096
