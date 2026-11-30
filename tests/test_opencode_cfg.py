# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""config/opencode.json: CodeCome's OWN, second provider registry (docs/TODO.md 'Model
configuration as a real web screen') - a custom OpenAI-compatible profile needs an entry here
before `opencode` can even see the endpoint exists."""
import json

import pytest

from app.opencode_cfg import OpencodeCfgError, provider_id_for, remove_provider, write_provider


def test_creates_the_file_when_missing(tmp_path):
    p = tmp_path / "opencode.json"
    pid = write_provider(p, "newlocal", base_url="http://localhost:11434", label="New local", api_key_env=None)
    assert pid == "ccw-newlocal" == provider_id_for("newlocal")
    data = json.loads(p.read_text())
    assert data["provider"]["ccw-newlocal"]["options"]["baseURL"] == "http://localhost:11434"
    assert data["provider"]["ccw-newlocal"]["npm"] == "@ai-sdk/openai-compatible"
    assert "apiKey" not in data["provider"]["ccw-newlocal"]["options"]


def test_api_key_is_referenced_as_an_env_placeholder_never_the_value(tmp_path):
    p = tmp_path / "opencode.json"
    write_provider(p, "cloud1", base_url="https://api.example.com/v1", label="Cloud 1",
                   api_key_env="CCW_CLOUD1_API_KEY")
    data = json.loads(p.read_text())
    assert data["provider"]["ccw-cloud1"]["options"]["apiKey"] == "{env:CCW_CLOUD1_API_KEY}"


def test_reuses_an_existing_provider_with_the_same_base_url_never_duplicates(tmp_path):
    p = tmp_path / "opencode.json"
    p.write_text(json.dumps({"provider": {"local-ollama": {"npm": "@ai-sdk/openai-compatible",
                                                           "options": {"baseURL": "http://127.0.0.1:11434/v1"}}}}))
    pid = write_provider(p, "myprofile", base_url="http://127.0.0.1:11434/v1", label="x", api_key_env=None)
    assert pid == "local-ollama"  # the pre-existing, hand-written one - not a new "ccw-myprofile"
    data = json.loads(p.read_text())
    assert "ccw-myprofile" not in data["provider"]


def test_editing_a_profile_updates_its_own_provider_in_place(tmp_path):
    p = tmp_path / "opencode.json"
    write_provider(p, "x", base_url="http://localhost:1111", label="X", api_key_env=None)
    write_provider(p, "x", base_url="http://localhost:2222", label="X", api_key_env=None)
    data = json.loads(p.read_text())
    assert len(data["provider"]) == 1 and data["provider"]["ccw-x"]["options"]["baseURL"] == "http://localhost:2222"


def test_remove_provider_only_removes_our_own_ccw_prefixed_ids(tmp_path):
    p = tmp_path / "opencode.json"
    p.write_text(json.dumps({"provider": {"local-ollama": {"a": 1}, "ccw-mine": {"b": 2}}}))
    assert remove_provider(p, "local-ollama") is False  # refuses to touch a hand-written provider
    assert json.loads(p.read_text())["provider"]["local-ollama"] == {"a": 1}
    assert remove_provider(p, "ccw-mine") is True
    assert "ccw-mine" not in json.loads(p.read_text())["provider"]
    assert remove_provider(p, "ccw-gone-already") is False


def test_oversized_or_malformed_file_is_refused(tmp_path):
    p = tmp_path / "opencode.json"
    p.write_text("not json")
    with pytest.raises(OpencodeCfgError):
        write_provider(p, "x", base_url="http://localhost:1", label="x", api_key_env=None)
