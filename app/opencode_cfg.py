# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""CodeCome's OWN config file (config/opencode.json, read by the `opencode` CLI the worker
launches - a sibling of profiles.json, not CodeCome's own repo): the second, independent place
that keeps a model/provider registry (docs/TODO.md "Model configuration as a real web screen" -
this was the exact double-registry gap LYNX-ALPHA's context fix ran into by hand).

Only touched for "Local / OpenAI-compatible" profiles pointing at a genuinely new endpoint - a
custom OpenAI-compatible provider needs an entry here (npm @ai-sdk/openai-compatible) before
`opencode` even knows it exists; Anthropic is a provider `opencode` already knows about, so those
profiles never need this file at all.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

MAX_CFG = 256 * 1024
PROVIDER_ID_RE = re.compile(r"^ccw-[a-z][a-z0-9_-]{0,23}$")  # "ccw-" marks it as managed by us,
# never collides with a hand-written provider id like "local-ollama"


class OpencodeCfgError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _read(path: Path) -> dict:
    path = Path(path)
    try:
        if path.is_symlink() or path.stat().st_size > MAX_CFG:
            raise OpencodeCfgError("opencode_cfg_invalid")
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"$schema": "https://opencode.ai/config.json", "provider": {}}
    except (OSError, ValueError):
        raise OpencodeCfgError("opencode_cfg_invalid")
    if not isinstance(data, dict):
        raise OpencodeCfgError("opencode_cfg_invalid")
    data.setdefault("provider", {})
    if not isinstance(data["provider"], dict):
        raise OpencodeCfgError("opencode_cfg_invalid")
    return data


def _write(path: Path, data: dict) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o664)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def provider_id_for(profile_name: str) -> str:
    return "ccw-" + profile_name


def write_provider(path: Path, profile_name: str, *, base_url: str, label: str,
                   api_key_env: str | None) -> str:
    """Upsert the provider entry for an OpenAI-compatible profile. Reuses an EXISTING provider
    (any id, ours or hand-written) if one already points at the same base_url, instead of ever
    creating a duplicate - returns the provider id that ended up owning that base_url."""
    data = _read(path)
    providers = data["provider"]
    for pid, p in providers.items():
        if isinstance(p, dict) and (p.get("options") or {}).get("baseURL") == base_url:
            return pid
    pid = provider_id_for(profile_name)
    options = {"baseURL": base_url}
    if api_key_env:
        options["apiKey"] = f"{{env:{api_key_env}}}"
    providers[pid] = {"npm": "@ai-sdk/openai-compatible", "name": label, "options": options, "models": {}}
    _write(path, data)
    return pid


def remove_provider(path: Path, provider_id: str) -> bool:
    """Only ever removes a `ccw-`-prefixed (our own) provider id - never a hand-written one that
    happens to share a name, even if asked to."""
    if not PROVIDER_ID_RE.match(provider_id):
        return False
    data = _read(path)
    if provider_id not in data["provider"]:
        return False
    del data["provider"][provider_id]
    _write(path, data)
    return True
