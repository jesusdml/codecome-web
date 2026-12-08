# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""API keys, write-only from the web (docs/TODO.md "Admin view"): a key's VALUE travels from the
browser to the worker through a one-shot secret (app/oneshot.py) exactly like an archive password,
and is written by the WORKER into its own 0600 file - never read back by the web, never logged,
never stored anywhere the web process could reach through the application. (The worker user's files
are another matter: see SECURITY.md, "Known limits", for what a compromised host user can still reach.)

The web only ever learns a masked summary (last 4 characters, when it was set) from the completed
maintenance job's own `result` - jobs.db is the only thing the web reads, as usual.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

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


def read_stored(path: Path) -> dict[str, str]:
    """The worker's own key file, read fresh at every job - a change needs no restart."""
    try:
        return _read(Path(path))
    except OSError:
        return {}


# ---------- which key goes to which process (R8, docs/DISENO-R8-AR04.md) ----------

# Names that look like a credential: never inherited by a phase, always redacted from what it writes.
SECRET_NAME_RE = re.compile(r"(?:^|_)(?:API_?KEY|KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|AUTH_CONTENT)$")
REF_RE = re.compile(r"\{env:([A-Z][A-Z0-9_]{0,95})\}")
AUTH_MAX = 64 * 1024


class KeyMissing(Exception):
    """The provider needs a key and no source has it: the job must not start."""

    def __init__(self, provider: str, variable: str):
        super().__init__("api_key_missing")
        self.code = "api_key_missing"
        self.params = {"provider": provider, "variable": variable}


def auth_path(environ: Mapping[str, str] | None = None) -> Path:
    """Where `opencode auth login` keeps its credentials for this user."""
    environ = os.environ if environ is None else environ
    base = environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "opencode" / "auth.json"


def read_auth(path: Path) -> dict[str, dict]:
    """opencode's own credentials; {} for anything that is not a plain, small file of ours. Never raises."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_size > AUTH_MAX:
                return {}
            data = json.loads(f.read(AUTH_MAX + 1).decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


@dataclass(frozen=True)
class KeyPlan:
    provider: str                 # the Settings id, for messages
    opencode_id: str
    env: dict = field(default_factory=dict)  # exactly what the job adds to its base environment
    source: str = "none"          # settings | system | worker.env | auth.json | none
    anthropic_ref: bool = False   # the configuration must name ANTHROPIC_API_KEY, or auth.json would win
    auth_entry: dict | None = None  # the auth.json entry opencode will use

    def describe(self) -> str:
        """For the job log: names only, never a value."""
        names = ", ".join(sorted(self.env))
        what = f"from {self.source}" + (f" ({names})" if names else "") if self.source != "none" else "none needed"
        return f"{self.provider} ({self.opencode_id}): key {what}"


def plan(*, provider: str, kind: str, opencode_id: str, entry: dict, has_api_key: bool,
         stored: Mapping[str, str], environ: Mapping[str, str], auth: Mapping[str, dict],
         profile_env: Mapping[str, str]) -> KeyPlan:
    """Pure. Order: Settings, the old "System" key, worker.env, opencode's auth.json."""
    if kind == "mock":
        return KeyPlan(provider, opencode_id)
    refs = sorted(set(REF_RE.findall(json.dumps(entry or {}))))
    own = provider_key_name(provider)
    if kind == "anthropic":
        for value, source in ((stored.get(own), "settings"), (stored.get("ANTHROPIC_API_KEY"), "system"),
                              (environ.get("ANTHROPIC_API_KEY"), "worker.env")):
            if value:
                env = {"ANTHROPIC_API_KEY": value}
                if environ.get("ANTHROPIC_BASE_URL"):
                    env["ANTHROPIC_BASE_URL"] = environ["ANTHROPIC_BASE_URL"]
                return KeyPlan(provider, opencode_id, env, source, anthropic_ref=True)
        if not refs:
            if auth.get("anthropic"):
                return KeyPlan(provider, opencode_id, source="auth.json", auth_entry=auth["anthropic"])
            raise KeyMissing(provider, own)
    elif has_api_key and not refs:
        raise KeyMissing(provider, own)  # better a clear failure than a request without a key
    env, source = {}, "none"
    for name in refs:
        value = profile_env.get(name) or stored.get(name) or environ.get(name)
        if not value:
            raise KeyMissing(provider, name)
        env[name] = value
        source = "settings" if name in stored else "worker.env"
    if not refs and opencode_id in auth:
        return KeyPlan(provider, opencode_id, source="auth.json", auth_entry=auth[opencode_id])
    return KeyPlan(provider, opencode_id, env, source)


def known_secrets(stored: Mapping[str, str], environ: Mapping[str, str], auth: Mapping[str, dict],
                  referenced: Iterable[str] = ()) -> dict[str, str]:
    """Every value this worker knows to be a key, under a name for the redaction mark."""
    out = {name: value for name, value in stored.items() if value}
    wanted = set(referenced)
    for name, value in environ.items():
        if value and (SECRET_NAME_RE.search(name) or name in wanted) and name != "MOCKLLM_PORT":
            out.setdefault(name if out.get(name) in (None, value) else f"worker.env:{name}", value)
    for oid, entry in auth.items():
        for part in ("key", "access", "refresh"):
            if isinstance(entry.get(part), str) and entry[part]:
                out[f"AUTH_{oid.upper()}_{part.upper()}"] = entry[part]
    return out
