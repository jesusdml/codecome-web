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
DEFAULT_CONTEXT = 65536  # the minimum the web asks of a local model (Settings, README)
DEFAULT_OUTPUT = 4096
PROVIDER_ID_RE = re.compile(r"^ccw-[a-z0-9][a-z0-9_-]{0,23}$")  # "ccw-" marks it as managed by us,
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
    pid = provider_id_for(profile_name)
    for other, p in providers.items():
        # A hand-written entry for the same address is reused as is, unless this provider brings a key of
        # its own (it would be ignored). Ours are never shared: each has its own name and key.
        if (not api_key_env and not other.startswith("ccw-") and isinstance(p, dict)
                and (p.get("options") or {}).get("baseURL") == base_url):
            return other
    previous = providers.get(pid) if isinstance(providers.get(pid), dict) else {}
    options = {**(previous.get("options") or {}), "baseURL": base_url}  # e.g. hand-added timeouts stay
    if api_key_env:
        options["apiKey"] = f"{{env:{api_key_env}}}"
    elif str(options.get("apiKey", "")).startswith("{env:CCW_"):
        del options["apiKey"]  # our own reference to a key that is no longer there
    models = previous.get("models")  # re-writing our entry keeps the models it already lists
    providers[pid] = {"npm": "@ai-sdk/openai-compatible", "name": label, "options": options,
                      "models": models if isinstance(models, dict) else {}}
    _write(path, data)
    return pid


def limit_for(context: int) -> dict:
    return {"context": context, "output": min(DEFAULT_OUTPUT, context // 2)}  # opencode wants both


def add_model(path: Path, provider_id: str, model: str, context: int | None = None) -> bool:
    """List `model` under an existing provider entry. opencode keeps its own list of models per
    custom provider and refuses any other ("Unexpected server error"), whatever the endpoint serves.

    Without `context` an entry that is already there is left exactly as it is (it may have been
    tuned by hand); with it, only its limit is changed. True if the file was written."""
    data = _read(path)
    prov = data["provider"].get(provider_id)
    if not isinstance(prov, dict):
        return False  # a native provider, or one defined elsewhere (e.g. in CodeCome's own file)
    models = prov.setdefault("models", {})
    if not isinstance(models, dict):
        raise OpencodeCfgError("opencode_cfg_invalid")
    entry = models.get(model)
    if entry is None:
        models[model] = {"limit": limit_for(context or DEFAULT_CONTEXT)}
    elif context is not None and isinstance(entry, dict) and (entry.get("limit") or {}).get("context") != context:
        entry["limit"] = limit_for(context)
    else:
        return False
    _write(path, data)
    return True


def remove_model(path: Path, provider_id: str, model: str) -> bool:
    """Only from the providers we created: a hand-written entry stays as its author left it."""
    if not PROVIDER_ID_RE.match(provider_id):
        return False
    data = _read(path)
    prov = data["provider"].get(provider_id)
    if not isinstance(prov, dict) or model not in (prov.get("models") or {}):
        return False
    del prov["models"][model]
    _write(path, data)
    return True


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
