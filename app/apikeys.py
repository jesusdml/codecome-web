# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""API keys, write-only from the web (docs/TODO.md "Admin view"): a key's VALUE travels from the
browser to the worker through a one-shot secret (app/oneshot.py) exactly like an archive password,
and is written by the WORKER into its own 0600 file - never read back by the web, never logged,
never stored anywhere the web process could reach. A compromised web process holds no API keys.

The web only ever learns a masked summary (last 4 characters, when it was set) from the completed
maintenance job's own `result` - jobs.db is the only thing the web reads, as usual.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

ALLOWED_KEYS = ("ANTHROPIC_API_KEY",)  # closed, well-known list (never an arbitrary request name)
# Per-profile keys (2026-11-30, "Local/OpenAI-compatible" profiles): CCW_<PROFILE>_API_KEY, derived
# from the profile's own name - never typed by a request, only ever built by profile_key_name()
# below, but still shape-checked here so set_key/delete_key never accept an arbitrary env var name.
# The "CCW_" prefix alone already makes this a valid POSIX env var name, so the derived part may
# start with a digit/underscore too (profile/provider names can since 2026-11-30 - no longer
# forced to start with a letter).
PROFILE_KEY_RE = re.compile(r"^CCW_[A-Z0-9_]{1,78}_API_KEY$")
LINE_RE = re.compile(r"^([A-Z][A-Z0-9_]{0,63})=(.*)$")
MAX_VALUE = 4096
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ApiKeyError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def profile_key_name(profile_name: str) -> str:
    """The env var a profile's own API key is stored/referenced under - CCW_<NAME>_API_KEY,
    matching PROFILE_KEY_RE by construction."""
    return "CCW_" + re.sub(r"[^A-Z0-9]", "_", profile_name.upper()) + "_API_KEY"


def provider_key_name(provider_id: str) -> str:
    """Same derivation as profile_key_name, for a Provider's own id (app/providers.py) now that
    API keys live per-Provider rather than per-Profile."""
    return profile_key_name(provider_id)


def _name_ok(name: str) -> bool:
    return name in ALLOWED_KEYS or bool(PROFILE_KEY_RE.match(name))


def mask(value: str) -> str:
    v = value.strip()
    return "…" + v[-4:] if len(v) >= 4 else "…"


def _read(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    out = {}
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _write(path: Path, values: dict[str, str]) -> None:
    text = "".join(f"{k}={v}\n" for k, v in sorted(values.items()))
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def set_key(path: Path, name: str, value: str) -> str:
    """Returns the masked value (never the value itself) for the caller to log/report."""
    if not _name_ok(name):
        raise ApiKeyError("api_key_name_invalid")
    v = value.strip()
    if not v or len(v) > MAX_VALUE or CTRL_RE.search(v):
        raise ApiKeyError("api_key_invalid")
    path = Path(path)
    values = _read(path)
    values[name] = v
    _write(path, values)
    return mask(v)


def delete_key(path: Path, name: str) -> bool:
    """True if a key was actually removed."""
    if not _name_ok(name):
        raise ApiKeyError("api_key_name_invalid")
    path = Path(path)
    values = _read(path)
    if name not in values:
        return False
    del values[name]
    if values:
        _write(path, values)
    else:
        path.unlink(missing_ok=True)
    return True


def for_model(env: dict[str, str], key_name: str | None) -> None:
    """opencode only reads Anthropic's key from ANTHROPIC_API_KEY, while Settings stores it under the
    provider's own name: hand it over for an Anthropic model. The one set in the web wins; without
    one, whatever ANTHROPIC_API_KEY already was (worker.env) stays."""
    if not env.get("CODECOME_MODEL", "").startswith("anthropic/"):
        return
    value = env.get(key_name or provider_key_name("anthropic"))
    if value:
        env["ANTHROPIC_API_KEY"] = value


def env_for_launch(path: Path) -> dict[str, str]:
    """Read fresh at every job launch (app/runner.py) - no worker restart needed to pick up a
    change, unlike the old EnvironmentFile-at-systemd-start approach."""
    try:
        return _read(Path(path))
    except OSError:
        return {}
