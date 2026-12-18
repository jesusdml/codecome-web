# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Providers (docs/TODO.md "Provider/Profile/Mock design", 2026-11-30): a connection - kind,
label, base URL (local only), whether it has an API key - plus its OWN list of models, each with
an enable/disable toggle. Supersedes "kind" living on a Profile: a Profile is now just a name and
a per-phase pick of "<provider_id>/<model_name>" combos (app/profiles.py), never its own
connection config.

Multiple providers of the same kind are normal (e.g. two different Ollama endpoints, or two
Anthropic accounts with different keys) - each gets its own id and its own model list.

The "mock" provider is fixed and built in: never created, renamed, or deleted through this
module's write paths, so a demo always has one.

Lives in config/providers.json, a sibling of profiles.json. This module only records DATA: for a "local"
provider `opencode` needs an entry of its own before it knows the endpoint exists, and the worker (not
the web) writes that file from this one, right before each phase (app/opencode_cfg.py generate, AR-02).
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .jobs import CodedError

# Free-form, like project_cfg.py's own project-name field (user, 2026-11-30: no reason this can't
# start with a capital letter - it's a display name/storage key, not a slug). What opencode.json
# actually needs (always a safe ASCII slug) is derived separately below (_opencode_slug) - never
# this value directly.
ID_RE = re.compile(r"^[\w][\w .\-]{0,59}$")
MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\/-]{0,79}$")
LABEL_RE_MAX = 60
KINDS = ("local", "anthropic", "mock")
BASE_URL_RE = re.compile(r"^https?://[^\s]{1,250}$")
MOCK_ID = "mock"
MODELS_MAX = 300  # models per provider a new one may be added to (an existing file with more still loads)
CONTEXT_MIN, CONTEXT_MAX = 1024, 2_000_000  # what a local model may be told it can hold (ProviderModelBody)
OUTPUT_MIN, OUTPUT_MAX = 256, 200_000  # what a local model may be told it can write in one step
# opencode keeps these two ids for itself: a local provider is never recorded under them
RESERVED_OPENCODE_IDS = ("anthropic", "test")
# A provider's own colour (user, 2026-11-30: picked at creation, not hashed from the id - with
# only a handful of real providers a hash collides, defeating the whole point of a quick visual
# read). Closed list, not a free hex value: matches the `.ptint-<colour>` classes in style.css,
# each already defined for both themes via color-mix() against an existing token - no new palette.
COLORS = ("blue", "green", "orange", "red", "navy")
# opencode's own provider id for a launch's CODECOME_MODEL=<providerID>/<modelID> (confirmed
# against CodeCome's own source, tools/codecome/session.py create_session() - a plain "/" split,
# no guessing): Anthropic is opencode's built-in provider, id "anthropic" (CodeCome's own
# README.md: "CODECOME_MODEL=<id> # e.g. anthropic/claude-opus-4-7") - never written to
# opencode.json. The mock provider reuses the hand-written "test" provider already in the real
# opencode.json (the MOCKLLM harness's own endpoint).
ANTHROPIC_OPENCODE_PROVIDER_ID = "anthropic"
MOCK_OPENCODE_PROVIDER_ID = "test"

DEFAULT = {"providers": {
    MOCK_ID: {"kind": "mock", "label": "Mock", "base_url": None, "has_api_key": False,
              "opencode_provider_id": MOCK_OPENCODE_PROVIDER_ID, "color": COLORS[0],
              "models": {"mockmodel": {"label": "Mock model", "enabled": True}}},  # the id opencode's "test" provider defines
}}


def _private_host(url: str | None) -> bool:
    host = urlsplit(url or "").hostname or ""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".lan", ".localdomain", ".home.arpa")))


class ProviderError(CodedError):
    pass


def _opencode_slug(provider_id: str) -> str:
    """A safe ASCII slug for config/opencode.json (an external tool's own config, app/opencode_cfg.py
    PROVIDER_ID_RE) - derived from, but never the same object as, the provider's own free-form id
    (which may now contain spaces, accents or uppercase, user, 2026-11-30). Capped short to leave
    room for opencode_cfg's own de-duplication suffix."""
    s = re.sub(r"[^a-z0-9]+", "-", provider_id.lower()).strip("-")[:18]
    return s or "provider"


PRICE_KEYS = ("input", "output", "cache_read", "cache_write")  # USD per million tokens
PRICE_MAX = 1000
_KEEP = object()


def _price(value) -> dict | None:
    """The four figures, or None. A cache figure left empty is charged as input: no discount is invented."""
    if not isinstance(value, dict) or set(value) - set(PRICE_KEYS):
        return None
    ok = lambda v: type(v) in (int, float) and 0 <= v <= PRICE_MAX  # NaN fails too
    if not (ok(value.get("input")) and ok(value.get("output"))):
        return None
    out = {"input": float(value["input"]), "output": float(value["output"])}
    for key in ("cache_read", "cache_write"):
        if value.get(key) is None:
            continue
        if not ok(value[key]):
            return None
        out[key] = float(value[key])
    return out


def _check_model(name, m, *, kind: str) -> dict:
    if not MODEL_NAME_RE.fullmatch(str(name)) or not isinstance(m, dict):
        raise ProviderError("providers_invalid", reason="model_name", name=str(name))
    label = m.get("label", str(name)[:LABEL_RE_MAX])  # a model name may be longer than a label
    if not isinstance(label, str) or len(label) > LABEL_RE_MAX:
        raise ProviderError("providers_invalid", reason="model_label", name=str(name))
    out = {"label": label, "enabled": bool(m.get("enabled", True))}
    ctx = m.get("context")  # only local models have one; a bad value in the file is left out, not an error
    if kind == "local" and type(ctx) is int and CONTEXT_MIN <= ctx <= CONTEXT_MAX:
        out["context"] = ctx
    outp = m.get("output")  # same rule as the context: a bad value in the file is left out
    if kind == "local" and type(outp) is int and OUTPUT_MIN <= outp <= OUTPUT_MAX:
        out["output"] = outp
    if kind != "mock" and (price := _price(m.get("price"))):  # every write goes through here: keep it
        out["price"] = price
    return out


def _validate(data) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
        raise ProviderError("providers_invalid", reason="structure")
    out = {}
    for pid, p in data["providers"].items():
        if not ID_RE.fullmatch(str(pid)) or not isinstance(p, dict):
            raise ProviderError("providers_invalid", reason="id", name=str(pid))
        kind = p.get("kind")
        if kind not in KINDS:
            raise ProviderError("providers_invalid", reason="kind", name=str(pid))
        label = p.get("label", pid)
        if not isinstance(label, str) or not label or len(label) > LABEL_RE_MAX:
            raise ProviderError("providers_invalid", reason="label", name=str(pid))
        base_url = p.get("base_url")
        if base_url is not None and (not isinstance(base_url, str) or not BASE_URL_RE.match(base_url)):
            raise ProviderError("providers_invalid", reason="base_url", name=str(pid))
        if kind != "local" and base_url is not None:
            raise ProviderError("providers_invalid", reason="base_url_kind", name=str(pid))
        models_raw = p.get("models", {})
        if not isinstance(models_raw, dict):
            raise ProviderError("providers_invalid", reason="models", name=str(pid))
        models = {mname: _check_model(mname, m, kind=kind) for mname, m in models_raw.items()}
        # Anthropic is built into opencode: its id never depends on the provider having been saved.
        opencode_provider_id = ANTHROPIC_OPENCODE_PROVIDER_ID if kind == "anthropic" else p.get("opencode_provider_id")
        if opencode_provider_id is not None and not isinstance(opencode_provider_id, str):
            raise ProviderError("providers_invalid", reason="opencode_provider_id", name=str(pid))
        if kind == "mock":
            opencode_provider_id = MOCK_OPENCODE_PROVIDER_ID  # the mock is always opencode's "test"
        elif kind == "local" and opencode_provider_id in RESERVED_OPENCODE_IDS:
            opencode_provider_id = None  # a local provider cannot pose as another one in the cost ledger
        color = p.get("color")
        if color not in COLORS:
            color = COLORS[0]  # never-set/invalid: a sane default, not an error (backward compat)
        out[pid] = {"kind": kind, "label": label, "base_url": base_url,
                    "has_api_key": bool(p.get("has_api_key", False)), "models": models,
                    "opencode_provider_id": opencode_provider_id, "color": color}
    if MOCK_ID not in out:
        out[MOCK_ID] = json.loads(json.dumps(DEFAULT["providers"][MOCK_ID]))
    elif out[MOCK_ID]["kind"] != "mock":
        raise ProviderError("providers_invalid", reason="mock_kind")
    else:  # its one model is fixed: an older file said "mock", which opencode's "test" provider does not know
        out[MOCK_ID]["models"] = json.loads(json.dumps(DEFAULT["providers"][MOCK_ID]["models"]))
    return {"providers": out}


class Providers:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self) -> dict:
        """Re-read on every use: editing the file needs no restart."""
        if not self.path.exists():
            return json.loads(json.dumps(DEFAULT))
        try:
            return _validate(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            if isinstance(e, ProviderError):
                raise
            raise ProviderError("providers_invalid", reason="unreadable")

    def snapshot(self) -> dict:
        """The validated file, as the worker needs it to write opencode's configuration."""
        return self._read()

    def admin_view(self) -> dict:
        """For the Settings page: every provider (enabled or not model-wise), id + models kept."""
        d = self._read()
        return {"providers": [{"id": pid, **p} for pid, p in d["providers"].items()]}

    def enabled_models(self) -> list[dict]:
        """Every enabled model from every provider, as "provider_id/model_name" combos - what a
        Profile's per-phase picker offers (docs/TODO.md: no more kind-scoping, no MIX type)."""
        d = self._read()
        out = []
        for pid, p in d["providers"].items():
            for mname, m in p["models"].items():
                if m["enabled"]:
                    out.append({"provider_id": pid, "provider_label": p["label"], "kind": p["kind"],
                               "model": mname, "label": m["label"], "color": p["color"],
                               "launchable": p["opencode_provider_id"] is not None})
        return out

    def opencode_models(self) -> list[dict]:
        """Enabled models with the provider id opencode knows them by."""
        d = self._read()
        return [{"provider_id": pid, "model": name, "opencode": p["opencode_provider_id"]}
                for pid, p in d["providers"].items() if p["opencode_provider_id"]
                for name, m in p["models"].items() if m["enabled"]]

    def opencode_names(self) -> dict[str, str]:
        """opencode's provider id -> the id Settings shows for it."""
        return {p["opencode_provider_id"]: pid for pid, p in self._read()["providers"].items() if p["opencode_provider_id"]}

    def combo_name(self, provider: str | None, model: str) -> str:
        """"provider/model" as Settings names it, from what opencode reported it ran."""
        return f"{self.opencode_names().get(provider, provider)}/{model}" if provider else model

    def kind(self, provider_id: str) -> str | None:
        return (self._read()["providers"].get(provider_id) or {}).get("kind")

    def local_ids(self) -> set[str]:
        """opencode ids of the providers whose address is on this machine or network: they cost no money.
        An "OpenAI-compatible" provider out on the internet may well be a paid one: not included."""
        try:
            providers = self._read()["providers"]
        except ProviderError:
            return set()
        return {p["opencode_provider_id"] for p in providers.values()
                if p["kind"] == "local" and p["opencode_provider_id"] and _private_host(p["base_url"])}

    def model_id(self, provider_id: str, model: str) -> str:
        """The exact string a phase launch's CODECOME_MODEL must carry -
        "<opencode providerID>/<modelID>" (CodeCome's own tools/codecome/session.py splits on the
        first "/" to build {"providerID": ..., "id": ...} - never a guess, checked against that
        source and its README's own example)."""
        d = self._read()
        p = d["providers"].get(provider_id)
        if p is None:
            raise ProviderError("provider_not_found", name=provider_id)
        if model not in p["models"] or not p["models"][model]["enabled"]:
            raise ProviderError("model_not_found", name=model)
        if not p["opencode_provider_id"]:
            raise ProviderError("provider_not_launchable", name=provider_id)
        return f"{p['opencode_provider_id']}/{model}"

    @staticmethod
    def check_provider(provider_id: str, *, kind: str, label: str, base_url: str | None,
                       color: str | None = None) -> None:
        """The checks on what the admin typed, for a caller that must know before it changes anything."""
        if provider_id == MOCK_ID:
            raise ProviderError("providers_invalid", reason="mock_readonly", name=provider_id)
        if not ID_RE.fullmatch(provider_id) or provider_id.endswith((" ", ".")):
            # A dedicated code, not the generic "providers_invalid" (file corruption) - this is
            # user input.
            raise ProviderError("provider_id_invalid", name=provider_id)
        if kind not in KINDS or kind == "mock":
            raise ProviderError("providers_invalid", reason="kind", name=provider_id)
        if kind == "local" and base_url is not None and not BASE_URL_RE.match(base_url):
            raise ProviderError("providers_invalid", reason="base_url", name=provider_id)
        # opencode replaces {env:X} and {file:X} wherever they appear in its configuration: a name or an
        # address carrying braces could read a file into a URL (AR-02). Refused when written; the
        # worker leaves such an entry out if an old file has one.
        if kind == "local" and re.search("[{}]", base_url or ""):
            raise ProviderError("providers_invalid", reason="base_url", name=provider_id)
        if re.search("[{}]", label or ""):
            raise ProviderError("providers_invalid", reason="label", name=provider_id)
        if color is not None and color not in COLORS:
            raise ProviderError("providers_invalid", reason="color", name=provider_id)

    def write_provider(self, provider_id: str, *, kind: str, label: str, base_url: str | None,
                       has_api_key: bool = False, color: str | None = None) -> dict:
        """Add or edit a provider's own identity (never its models - see set_model/remove_model).
        Refuses to touch the fixed "mock" provider. `color` is picked by the admin (closed
        palette, COLORS) - omit it to keep whatever the provider already had (or the default, for
        a new one)."""
        self.check_provider(provider_id, kind=kind, label=label, base_url=base_url, color=color)
        d = self._read()
        if provider_id not in d["providers"]:
            from . import apikeys
            mine = apikeys.provider_key_name(provider_id)
            other = next((pid for pid in d["providers"] if apikeys.provider_key_name(pid) == mine), None)
            if other:  # "Mi PC" and "mi-pc" would store their keys under one name
                raise ProviderError("provider_id_clash", name=provider_id, other=other)
        existing = d["providers"].get(provider_id, {"models": {}, "color": COLORS[0]})
        # A blank key field when editing keeps the key already stored (the form says so).
        has_api_key = has_api_key or bool(existing.get("has_api_key"))
        if kind == "anthropic":
            opencode_provider_id = ANTHROPIC_OPENCODE_PROVIDER_ID  # opencode's built-in provider
        elif kind == "local" and base_url:
            opencode_provider_id = self._register(d, provider_id, base_url=base_url, label=label,
                                                  has_api_key=has_api_key)
        else:
            opencode_provider_id = None  # a "local" provider with no base_url yet: not launchable
        d["providers"][provider_id] = {**existing, "kind": kind, "label": label,
                                       "base_url": base_url if kind == "local" else None,
                                       "has_api_key": has_api_key, "opencode_provider_id": opencode_provider_id,
                                       "color": color if color is not None else existing.get("color", COLORS[0])}
        self._write(_validate(d))
        return {"opencode_provider_id": opencode_provider_id}

    def _register(self, d: dict, provider_id: str, *, base_url: str, label: str, has_api_key: bool) -> str:
        """The id a local provider has in opencode's file (the worker writes the entry, see opencode_cfg). It is
        never one another provider uses: two similar names must not share an address or a key. A manual entry
        of the administrator for the very same address is reused, unless this provider brings a key of its own."""
        from . import opencode_cfg
        if not has_api_key:
            local = opencode_cfg.load_local(opencode_cfg.local_path(), log=lambda _m: None)["provider"]
            for oid, entry in local.items():
                if (entry.get("options") or {}).get("baseURL") == base_url and oid not in RESERVED_OPENCODE_IDS:
                    return oid
        taken = {p.get("opencode_provider_id") for pid, p in d["providers"].items() if pid != provider_id}
        own = (d["providers"].get(provider_id) or {}).get("opencode_provider_id") or ""
        if opencode_cfg.PROVIDER_ID_RE.match(own) and own not in taken:
            return own
        base = slug = _opencode_slug(provider_id)
        n = 1
        while opencode_cfg.provider_id_for(slug) in taken:
            n += 1
            slug = f"{base}-{n}"
        return opencode_cfg.provider_id_for(slug)

    def _unshare(self, d: dict) -> None:
        """Up to 1.2.3 two providers could end up with one entry of ours in opencode's file, so one of
        them talked to the other's address or with its key: give each its own again."""
        from . import opencode_cfg
        users: dict[str, list[str]] = {}
        for pid, p in d["providers"].items():
            if p["kind"] == "local" and p["base_url"] and opencode_cfg.PROVIDER_ID_RE.match(p["opencode_provider_id"] or ""):
                users.setdefault(p["opencode_provider_id"], []).append(pid)
        for pids in users.values():
            if len(pids) < 2:
                continue
            for pid in pids:  # the last one keeps the id and gets the entry re-written as its own
                p = d["providers"][pid]
                p["opencode_provider_id"] = self._register(d, pid, base_url=p["base_url"], label=p["label"],
                                                           has_api_key=p["has_api_key"])
            self._write(_validate(d))

    def forget_api_key(self, provider_id: str) -> None:
        """The provider stays, without a key of its own (the stored value is the worker's to delete)."""
        d = self._read()
        p = d["providers"].get(provider_id)
        if p is None or p["kind"] == "mock":
            raise ProviderError("provider_not_found", name=provider_id)
        p["has_api_key"] = False
        if p["kind"] == "local" and p["base_url"]:
            p["opencode_provider_id"] = self._register(d, provider_id, base_url=p["base_url"], label=p["label"],
                                                       has_api_key=False)
        self._write(_validate(d))

    def normalize_ids(self) -> list[str]:
        """Give every local provider that has an address and models, and no id yet, the id it will have in
        opencode's file, and give providers that ended up sharing one their own again (installations before
        1.2.4 could). Only writes this file, and only if something changed. Returns lines for the worker's log."""
        d = self._read()
        before = json.dumps(d, sort_keys=True)
        self._unshare(d)
        for pid, p in d["providers"].items():  # never saved from Settings (a sample): not registered yet
            if p["kind"] == "local" and p["base_url"] and not p["opencode_provider_id"] and p["models"]:
                p["opencode_provider_id"] = self._register(d, pid, base_url=p["base_url"], label=p["label"],
                                                           has_api_key=p["has_api_key"])
        if json.dumps(d, sort_keys=True) == before:
            return []
        self._write(_validate(d))
        return ["providers.json: opencode ids assigned"]

    def set_model(self, provider_id: str, model: str, *, label: str | None = None,
                 enabled: bool = True, context: int | None = None, output: int | None = None, price=_KEEP) -> None:
        """Add or edit one model entry under a provider (admin only, manual entry for now - auto
        discovery is a later step, docs/TODO.md)."""
        d = self._read()
        if provider_id not in d["providers"]:
            raise ProviderError("provider_not_found", name=provider_id)
        existing = d["providers"][provider_id]["models"].get(model, {})
        # Write-time cap, so "tick all" on a huge API cannot bloat the file. Editing one already there is always fine.
        if not existing and len(d["providers"][provider_id]["models"]) >= MODELS_MAX:
            raise ProviderError("provider_models_full", max=MODELS_MAX)
        if context is not None and not (type(context) is int and CONTEXT_MIN <= context <= CONTEXT_MAX):
            raise ProviderError("providers_invalid", reason="model_context", name=model)
        if output is not None and not (type(output) is int and OUTPUT_MIN <= output <= OUTPUT_MAX):
            raise ProviderError("providers_invalid", reason="model_output", name=model)
        entry = {
            "label": label if label is not None else existing.get("label", model[:LABEL_RE_MAX]),
            "enabled": enabled,
        }
        keep = context if context is not None else existing.get("context")  # omitted = keep what it had
        if keep is not None:
            entry["context"] = keep
        keep_out = output if output is not None else existing.get("output")  # omitted = keep
        if keep_out is not None:
            entry["output"] = keep_out
        if price is _KEEP:
            if "price" in existing:
                entry["price"] = existing["price"]
        elif price is not None:  # None removes it
            if d["providers"][provider_id]["kind"] == "mock":
                raise ProviderError("providers_invalid", reason="mock_readonly", name=provider_id)
            if (checked := _price(price)) is None:
                raise ProviderError("providers_invalid", reason="model_price", name=model)
            # The cost is worked out per opencode id and model: two accounts behind one id cannot differ.
            shared = d["providers"][provider_id].get("opencode_provider_id")
            for other_id, other in d["providers"].items():
                theirs = other["models"].get(model, {}).get("price")
                if other_id != provider_id and shared and other.get("opencode_provider_id") == shared \
                        and theirs and theirs != checked:
                    raise ProviderError("price_conflict", model=model, other=other_id)
            entry["price"] = checked
        d["providers"][provider_id]["models"][model] = entry
        clean = _validate(d)
        p = clean["providers"][provider_id]
        if p["kind"] == "local" and p["base_url"] and not p["opencode_provider_id"]:
            p["opencode_provider_id"] = self._register(clean, provider_id, base_url=p["base_url"],
                                                       label=p["label"], has_api_key=p["has_api_key"])
        self._write(clean)

    def prices(self) -> dict[tuple[str, str], dict]:
        """(opencode provider id, model) -> the four figures set in Settings."""
        out: dict[tuple[str, str], dict] = {}
        for _, p in sorted(self._read()["providers"].items()):
            ocid = p.get("opencode_provider_id")
            if not ocid or p["kind"] == "mock":
                continue
            for name, m in p["models"].items():
                if price := m.get("price"):
                    out.setdefault((ocid, name), {"cache_read": price["input"], "cache_write": price["input"], **price})
        return out

    def remove_model(self, provider_id: str, model: str) -> bool:
        d = self._read()
        if provider_id not in d["providers"]:
            raise ProviderError("provider_not_found", name=provider_id)
        if model not in d["providers"][provider_id]["models"]:
            return False
        del d["providers"][provider_id]["models"][model]
        self._write(_validate(d))
        return True

    def delete_provider(self, provider_id: str) -> None:
        if provider_id == MOCK_ID:
            raise ProviderError("providers_invalid", reason="mock_readonly", name=provider_id)
        d = self._read()
        if provider_id not in d["providers"]:
            raise ProviderError("provider_not_found", name=provider_id)
        del d["providers"][provider_id]
        self._write(_validate(d))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".providers-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            os.chmod(tmp, 0o660)  # the worker (another user, same group) must read it
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
