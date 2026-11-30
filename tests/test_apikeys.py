# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""API keys, write-only from the web (docs/TODO.md 'Admin view'): the worker is the only process
that ever sees a value in clear, writes it to its own 0600 file, and reads it fresh at every job
launch (no restart needed to pick up a change)."""
import stat

import pytest

from app.apikeys import ALLOWED_KEYS, ApiKeyError, delete_key, env_for_launch, mask, set_key


def test_mask_shows_only_the_last_four_characters():
    assert mask("sk-ant-abcdef1234") == "…1234"
    assert mask("ab") == "…"  # too short to show anything meaningful


def test_set_key_creates_a_0600_file(tmp_path):
    p = tmp_path / "api_keys.env"
    masked = set_key(p, "ANTHROPIC_API_KEY", "sk-ant-abcd1234")
    assert masked == "…1234"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert env_for_launch(p) == {"ANTHROPIC_API_KEY": "sk-ant-abcd1234"}


def test_set_key_overwrites_without_touching_other_keys(tmp_path, monkeypatch):
    monkeypatch.setattr("app.apikeys.ALLOWED_KEYS", ("ANTHROPIC_API_KEY", "OTHER_KEY"))
    p = tmp_path / "api_keys.env"
    set_key(p, "ANTHROPIC_API_KEY", "first-value")
    set_key(p, "OTHER_KEY", "second-value")
    set_key(p, "ANTHROPIC_API_KEY", "replaced-value")
    assert env_for_launch(p) == {"ANTHROPIC_API_KEY": "replaced-value", "OTHER_KEY": "second-value"}


def test_delete_key_removes_only_that_one(tmp_path, monkeypatch):
    monkeypatch.setattr("app.apikeys.ALLOWED_KEYS", ("ANTHROPIC_API_KEY", "OTHER_KEY"))
    p = tmp_path / "api_keys.env"
    set_key(p, "ANTHROPIC_API_KEY", "a-value")
    set_key(p, "OTHER_KEY", "b-value")
    assert delete_key(p, "ANTHROPIC_API_KEY") is True
    assert env_for_launch(p) == {"OTHER_KEY": "b-value"}
    assert delete_key(p, "ANTHROPIC_API_KEY") is False  # already gone: no error, just nothing to do


def test_delete_key_removes_the_file_once_empty(tmp_path):
    p = tmp_path / "api_keys.env"
    set_key(p, "ANTHROPIC_API_KEY", "a-value")
    delete_key(p, "ANTHROPIC_API_KEY")
    assert not p.exists()


def test_unknown_key_name_refused(tmp_path):
    p = tmp_path / "api_keys.env"
    with pytest.raises(ApiKeyError):
        set_key(p, "PATH", "anything")
    with pytest.raises(ApiKeyError):
        delete_key(p, "PATH")


@pytest.mark.parametrize("bad", ["", "   ", "a\nb", "a\x00b"])
def test_bad_values_refused(tmp_path, bad):
    p = tmp_path / "api_keys.env"
    with pytest.raises(ApiKeyError):
        set_key(p, "ANTHROPIC_API_KEY", bad)


def test_env_for_launch_on_a_missing_file_is_just_empty(tmp_path):
    assert env_for_launch(tmp_path / "does-not-exist.env") == {}


def test_allowed_keys_is_a_closed_list():
    assert ALLOWED_KEYS == ("ANTHROPIC_API_KEY",)


def test_profile_key_name_is_derived_deterministically():
    from app.apikeys import profile_key_name
    assert profile_key_name("my-cloud") == "CCW_MY_CLOUD_API_KEY"
    assert profile_key_name("x") == "CCW_X_API_KEY"


def test_profile_key_name_handles_a_name_starting_with_a_digit_or_space(tmp_path):
    # Profile/Provider names can start with a digit or contain spaces/accents since 2026-11-30 (no
    # longer forced to start with a lowercase letter) - the derived env var name (always prefixed
    # "CCW_", itself a valid POSIX identifier regardless of what follows) must still be accepted.
    from app.apikeys import profile_key_name
    p = tmp_path / "api_keys.env"
    name = profile_key_name("7 Café")
    assert name == "CCW_7_CAF__API_KEY"
    assert set_key(p, name, "sk-xyz-1234") == "…1234"


def test_profile_derived_keys_are_accepted_arbitrary_ones_are_not(tmp_path):
    from app.apikeys import profile_key_name
    p = tmp_path / "api_keys.env"
    name = profile_key_name("my-cloud")
    assert set_key(p, name, "sk-xyz-1234") == "…1234"
    with pytest.raises(ApiKeyError):
        set_key(p, "PATH", "anything")
    with pytest.raises(ApiKeyError):
        set_key(p, "CCW_API_KEY", "anything")  # doesn't match the <NAME>_API_KEY shape
