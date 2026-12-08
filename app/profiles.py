# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Run profiles: a name -> the environment variables a phase is launched with.

The browser only sends the NAME (and, admin-only, a per-phase model pick). The variables come
from a server-side file and only keys with known prefixes are accepted (never PATH, LD_PRELOAD...).
API keys do NOT go here: they live in the worker's EnvironmentFile.

Provider/Profile/Mock design (docs/TODO.md, 2026-11-30): a Profile is just a name, its own extra
env vars, and a per-phase pick of a Provider's model ("<provider_id>/<model>", app/providers.py) -
it no longer has its own `kind`/`base_url`/`provider_id`/model catalog, which now live on Provider.
"""

from __future__ import annotations

from dataclasses import dataclass

import json
import os
import tempfile
import re
from pathlib import Path

from .jobs import CodedError
from .providers import ID_RE, MODEL_NAME_RE

# Free-form, like project_cfg.py's own project-name field (user, 2026-11-30: "no reason a name
# can't start with a capital letter" - this is a display name/storage key, not a slug a human
# needs to type by a strict convention). Trailing space/dot is still refused below, same as there.
NAME_RE = re.compile(r"^[\w][\w .\-]{0,59}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
MOCK_PORT = "18080"  # codecome-mock.service listens here (deploy/templates)
ENV_PREFIXES = ("CODECOME_", "OPENCODE_", "MOCKLLM_", "OLLAMA_")
MAX_VALUE = 512
PHASE_KEYS = ("1", "2", "3", "4", "5", "6")
STALL_TIMEOUT = {"local": "1800", "anthropic": "600"}  # seconds without output, by kind of provider
# provider_id/model: exactly what app/providers.py accepts for each half (an id never contains "/").
COMBO_RE = re.compile(ID_RE.pattern.removesuffix("$") + "/" + MODEL_NAME_RE.pattern.removeprefix("^"))

DEFAULT = {"default": "default", "profiles": {"default": {"enabled": True, "env": {}, "phase_env": {}, "phase_models": {}}}}


class ProfileError(CodedError):
    pass


def _check_env(env, name: str) -> dict:
    if not isinstance(env, dict):
        raise ProfileError("profiles_invalid", reason="env", name=name)
    for k, v in env.items():
        if not ENV_KEY_RE.fullmatch(str(k)) or not str(k).startswith(ENV_PREFIXES):
            raise ProfileError("profiles_invalid", reason="env_key", name=name, key=str(k))
        if not isinstance(v, str) or len(v) > MAX_VALUE or any(c in v for c in "\0\n\r"):
            raise ProfileError("profiles_invalid", reason="env_value", name=name, key=str(k))
    return dict(env)


# What a profile may hand to a phase (AR-02). profiles.json is written by the web, and what it names
# here reaches processes that run as the worker: a name like OPENCODE_CONFIG_CONTENT or
# CODECOME_CODEQL_BIN would be code, and a MOCKLLM_PORT such as "1@host:80/x#" would turn the mock's
# address into another host. Whatever else a file holds is kept as it is but never passed on.
_PORT = r"(102[4-9]|10[3-9][0-9]|1[1-9][0-9]{2}|[2-9][0-9]{3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])"
PROFILE_ENV = {
    "CODECOME_BUSY_STALL_TIMEOUT": re.compile(r"[1-9][0-9]{0,5}"),
    "MOCKLLM_PORT": re.compile(_PORT),
}


def launch_env(env: dict) -> tuple[dict[str, str], list[str]]:
    """(what may be passed on, the names left out)."""
    ok, left = {}, []
    for k, v in env.items():
        if k in PROFILE_ENV and PROFILE_ENV[k].fullmatch(str(v)):
            ok[k] = v
        elif k != "CODECOME_MODEL":  # that one is the phase's own pick, handled apart
            left.append(k)
    return ok, left


LEGACY_COMBOS = {"mock/mock": "mock/mockmodel"}  # the mock's model id was wrong in 1.2 development builds


def _check_phase_models(pm, name: str) -> dict:
    if not isinstance(pm, dict) or any(k not in PHASE_KEYS for k in pm):
        raise ProfileError("profiles_invalid", reason="phase_models", name=name)
    out = {}
    for k, v in pm.items():
        if v is None:
            continue
        if not isinstance(v, str) or not COMBO_RE.fullmatch(v):
            raise ProfileError("profiles_invalid", reason="phase_model", name=name, key=k)
        out[k] = LEGACY_COMBOS.get(v, v)
    return out


def _validate(data) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict) or not data["profiles"]:
        raise ProfileError("profiles_invalid", reason="structure")
    out = {}
    for name, p in data["profiles"].items():
        if not NAME_RE.fullmatch(str(name)) or not isinstance(p, dict):
            raise ProfileError("profiles_invalid", reason="name", name=str(name))
        env = _check_env(p.get("env", {}), name)
        # Per-phase overrides on top of `env`, e.g. a stronger model only for the exploit phase.
        phase_env = p.get("phase_env", {})
        if not isinstance(phase_env, dict) or any(k not in PHASE_KEYS for k in phase_env):
            raise ProfileError("profiles_invalid", reason="phase_env", name=name)
        out[name] = {"enabled": bool(p.get("enabled", True)), "env": env,
                     "phase_env": {k: _check_env(v, name) for k, v in phase_env.items()},
                     "phase_models": _check_phase_models(p.get("phase_models", {}), name)}
    default = data.get("default")
    if default not in out:
        raise ProfileError("profiles_invalid", reason="default")
    return {"default": default, "profiles": out}


@dataclass(frozen=True)
class Pick:
    env: dict
    provider: str      # Settings id
    kind: str          # local | anthropic | mock
    opencode_id: str
    has_api_key: bool

class Profiles:
    def __init__(self, path: Path, settings=None, langs: tuple[str, ...] = ("en", "es"), providers=None):
        self.path = Path(path)
        self.settings = settings  # app.settings.Settings or None
        self.langs = langs
        self.providers = providers  # app.providers.Providers or None - resolves a phase's model pick

    def base(self) -> dict:
        """The server file alone, without the web settings."""
        if not self.path.exists():
            return json.loads(json.dumps(DEFAULT))
        try:
            return _validate(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            if isinstance(e, ProfileError):
                raise
            raise ProfileError("profiles_invalid", reason="unreadable")

    def _read(self) -> dict:
        """Re-read on every use: editing the file needs no restart."""
        d = self.base()
        if self.settings is not None:
            self._overlay(d, self.settings.read_raw())
        return d

    def _overlay(self, d: dict, raw: dict) -> None:
        # Web settings may only pick the active profile among the ones that already exist.
        from .settings import SettingsError, validate
        try:
            s = validate({k: raw[k] for k in ("default_lang", "active_profile") if k in raw}, profiles=set(d["profiles"]), langs=self.langs)
        except SettingsError:
            return  # a stale or broken settings file never breaks launches: the server file rules
        ap = s["active_profile"]
        if ap and d["profiles"][ap]["enabled"]:
            d["default"] = ap  # the profile every launch uses (chosen on the Settings page)

    def default_lang(self) -> str | None:
        if self.settings is None:
            return None
        lang = self.settings.read_raw().get("default_lang")
        return lang if lang in self.langs else None

    def public(self) -> dict:
        """What the browser sees: names, whether they can be used, and each phase's model pick."""
        d = self._read()
        return {"default": d["default"],
                "profiles": [{"name": n, "enabled": p["enabled"], "phase_models": dict(p["phase_models"])}
                            for n, p in d["profiles"].items()]}

    def admin_view(self) -> dict:
        """For the Settings page: the whole profile catalog (also disabled entries)."""
        pub = self.public()
        return {"profiles": pub["profiles"], "default_profile": pub["default"]}

    def _available(self, combo: str) -> bool:
        """That model exists, is switched on and its provider can be launched."""
        if self.providers is None:
            return True
        pid, _, mname = combo.partition("/")
        return any(m["provider_id"] == pid and m["model"] == mname and m.get("launchable", True)
                   for m in self.providers.enabled_models())

    def missing_phases(self, phase_models: dict) -> list[str]:
        """Phases with no model, or with one that is not available any more."""
        return [k for k in PHASE_KEYS if not phase_models.get(k) or not self._available(phase_models[k])]

    def write_profile(self, name: str, *, enabled: bool = True, phase_models: dict | None = None) -> None:
        """Add or edit a profile. It is only saved whole: every phase with a model that is available
        (user, 2026-12-04). `phase_models` omitted keeps the ones it has."""
        if not NAME_RE.fullmatch(name) or name.endswith((" ", ".")):
            # A dedicated code, not the generic "profiles_invalid" (file corruption) - this is
            # user input, and deserves a message that actually says what's wrong with it.
            raise ProfileError("profile_name_invalid", name=name)
        d = self.base()
        existing = d["profiles"].get(name, {"env": {}, "phase_env": {}, "phase_models": {}})
        picks = dict(existing.get("phase_models", {})) if phase_models is None else dict(phase_models)
        if any(k not in PHASE_KEYS for k in picks):
            raise ProfileError("profiles_invalid", reason="phase_models", name=name)
        picks = {k: LEGACY_COMBOS.get(v, v) for k, v in picks.items() if v}
        missing = self.missing_phases(picks)
        if missing:
            raise ProfileError("profile_incomplete", name=name, phases=", ".join(missing))
        d["profiles"][name] = {**existing, "enabled": enabled, "phase_models": picks}
        self._write(_validate(d))

    def set_phase_model(self, name: str, phase: str, combo: str) -> None:
        """Assign the "<provider_id>/<model>" a phase launches with under this profile (never
        cleared by hand: a phase always has one, unless its model is removed). Checked against the live Provider catalog when one is wired in - never lets
        a profile point at a disabled or nonexistent model."""
        if phase not in PHASE_KEYS:
            raise ProfileError("profiles_invalid", reason="phase", name=name)
        d = self.base()
        if name not in d["profiles"]:
            raise ProfileError("profile_not_found")
        if combo is None:
            raise ProfileError("phase_model_required", name=name, phases=phase)
        if not COMBO_RE.fullmatch(combo):
            raise ProfileError("profiles_invalid", reason="phase_model", name=name, key=phase)
        if not self._available(combo):
            raise ProfileError("model_not_found")
        pm = dict(d["profiles"][name].get("phase_models", {}))
        pm[phase] = combo
        d["profiles"][name] = {**d["profiles"][name], "phase_models": pm}
        self._write(_validate(d))

    def forget_models(self, provider_id: str, model: str | None = None) -> None:
        """A provider (or one of its models) was removed: clear every phase that picked it, so no
        profile keeps pointing at something that cannot be launched."""
        d = self.base()
        changed = False
        for p in d["profiles"].values():
            for phase, combo in list(p["phase_models"].items()):
                pid, _, mname = combo.partition("/")
                if pid == provider_id and model in (None, mname):
                    del p["phase_models"][phase]
                    changed = True
        if changed:
            self._write(_validate(d))

    def rename_profile(self, old_name: str, new_name: str, user: str = "system") -> None:
        """Rename a profile in place, keeping its env/phase_env/phase_models. Best-effort carries
        the rename into settings.json's overlay too (active_profile), since that references the
        profile by name and would otherwise silently point at nothing until the admin re-saves
        Settings (settings.validate() drops an unknown-profile reference rather than erroring)."""
        if old_name == new_name:
            return
        if not NAME_RE.fullmatch(new_name) or new_name.endswith((" ", ".")):
            raise ProfileError("profile_name_invalid", name=new_name)
        d = self.base()
        if old_name not in d["profiles"]:
            raise ProfileError("profile_not_found")
        if new_name in d["profiles"]:
            raise ProfileError("profile_exists", name=new_name)
        d["profiles"][new_name] = d["profiles"].pop(old_name)
        if d["default"] == old_name:
            d["default"] = new_name
        self._write(_validate(d))
        if self.settings is not None:
            raw = self.settings.read_raw()
            if raw.get("active_profile") == old_name:
                raw["active_profile"] = new_name
                self.settings.write(raw, user)

    def delete_profile(self, name: str) -> None:
        d = self.base()
        if name not in d["profiles"]:
            raise ProfileError("profile_not_found")
        if len(d["profiles"]) <= 1:
            raise ProfileError("profiles_invalid", reason="last_profile", name=name)
        if d["default"] == name:  # the file's fallback: another one may well be the active one
            active = self._read()["default"]
            if active == name:
                raise ProfileError("profile_active", name=name)
            d["default"] = active
        del d["profiles"][name]
        self._write(_validate(d))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".profiles-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            os.chmod(tmp, 0o660)  # the worker (another user, same group) must read it
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def resolve(self, name: str | None) -> str:
        d = self._read()
        name = name or d["default"]
        if name not in d["profiles"]:
            raise ProfileError("profile_not_found")
        if not d["profiles"][name]["enabled"]:
            raise ProfileError("profile_disabled", name=name)
        return name

    def check_model(self, model: str | None, action: str) -> str | None:
        if model is None:
            return None
        model = LEGACY_COMBOS.get(model, model)
        if not isinstance(model, str) or not COMBO_RE.fullmatch(model) or self.providers is None:
            raise ProfileError("model_not_found")
        pid, _, mname = model.partition("/")
        if not any(m["provider_id"] == pid and m["model"] == mname for m in self.providers.enabled_models()):
            raise ProfileError("model_not_found")
        return model

    def adopt_env_models(self) -> list[str]:
        """Up to 1.2.3 a profile could carry its model in CODECOME_MODEL, which Settings never showed.
        Move each one that names a model Settings knows into the phases, where it can be seen and
        changed; the rest stay unused and the phase asks for a model. Returns "profile: phase" moved."""
        if self.providers is None:
            return []
        d = self.base()
        known = {f"{m['opencode']}/{m['model']}": f"{m['provider_id']}/{m['model']}"
                 for m in self.providers.opencode_models()}
        moved = []
        for name, p in d["profiles"].items():
            used = set()
            for phase in PHASE_KEYS:
                raw = p["phase_env"].get(phase, {}).get("CODECOME_MODEL") or p["env"].get("CODECOME_MODEL")
                combo = known.get(raw)
                if combo and not p["phase_models"].get(phase):
                    p["phase_models"][phase] = combo
                    moved.append(f"{name}: {phase}")
                    used.add(raw)
            if used:
                for env in (p["env"], *p["phase_env"].values()):
                    if env.get("CODECOME_MODEL") in used:
                        del env["CODECOME_MODEL"]
                p["phase_env"] = {k: v for k, v in p["phase_env"].items() if v}
        if moved:
            self._write(_validate(d))
        return moved

    def ignored_env(self) -> list[str]:
        """'profile: NAME' for every variable a profile holds that is not passed on (for the worker's log)."""
        out = []
        for pname, p in self._read()["profiles"].items():
            seen = set()
            for env in (p["env"], *p["phase_env"].values()):
                seen.update(launch_env(env)[1])
            out.extend(f"{pname}: {k}" for k in sorted(seen))
        return out

    def env(self, name: str | None, action: str | None = None, model: str | None = None) -> dict[str, str]:
        return self.pick(name, action, model).env

    def pick(self, name: str | None, action: str | None = None, model: str | None = None) -> Pick:
        """What a job runs with: its variables, and the provider whose key it needs (apikeys.plan)."""
        d = self._read()
        p = d["profiles"][self.resolve(name)]
        out = launch_env(p["env"])[0]
        phase = (action or "").removeprefix("phase-")
        if phase:
            out.update(launch_env(p["phase_env"].get(phase, {}))[0])
        out.pop("CODECOME_MODEL", None)  # a model only ever comes from the phase's own assignment
        combo = model if model is not None else p["phase_models"].get(phase)
        if phase and combo is None:  # never let CodeCome pick one: it takes the last session's
            raise ProfileError("phase_without_model", name=name or d["default"], phases=phase)
        picked = ("", "", "", False)
        if combo is not None:  # the job's own pick wins over the profile's per-phase default
            combo = LEGACY_COMBOS.get(combo, combo)
            self.check_model(combo, action or "")
            pid, _, mname = combo.partition("/")
            out["CODECOME_MODEL"] = self.providers.model_id(pid, mname)
            kind = self.providers.kind(pid)
            if kind == "mock":  # no Docker is asked of the demo; for a real model that is the admin's call (worker.env)
                out["CODECOME_ALLOW_NO_SANDBOX"] = "1"
                out.setdefault("MOCKLLM_PORT", MOCK_PORT)  # profiles made in the web carry no variables
            if kind in STALL_TIMEOUT:  # CodeCome's own default (180 s) gives up on a slow model
                out.setdefault("CODECOME_BUSY_STALL_TIMEOUT", STALL_TIMEOUT[kind])
            has_key = bool(self.providers.snapshot()["providers"].get(pid, {}).get("has_api_key"))
            picked = (pid, kind, out["CODECOME_MODEL"].partition("/")[0], has_key)
        return Pick(out, *picked)
