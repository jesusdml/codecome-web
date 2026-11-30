# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Settings editable from the web (the Settings page).

Only choices among things the server already defines: the active profile and the default UI
language. Model ids, provider connections and environment variables stay in config/providers.json
and config/profiles.json (server-side files, with their own admin CRUD); the browser never writes
them through this overlay (docs/TODO.md "Provider/Profile/Mock design", superseding the old
"models"/"profile_models" overlay keys, which lived here only because the model catalog itself
used to be a flat, profile-independent list).

Stored in data/settings.json (the web writes it, the worker reads it), replaced atomically.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

EMPTY = {"default_lang": None, "active_profile": None}


class SettingsError(ValueError):
    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


def validate(data, *, profiles: set[str], langs: tuple[str, ...]) -> dict:
    """Everything is checked against closed lists; unknown keys are an error, not ignored."""
    if not isinstance(data, dict) or set(data) - {"default_lang", "active_profile"}:
        raise SettingsError("settings_invalid", reason="structure")
    out = {"default_lang": None, "active_profile": None}
    ap = data.get("active_profile")
    if ap is not None:
        if ap not in profiles:
            raise SettingsError("settings_invalid", reason="active_profile")
        out["active_profile"] = ap
    lang = data.get("default_lang")
    if lang is not None:
        if lang not in langs:
            raise SettingsError("settings_invalid", reason="lang")
        out["default_lang"] = lang
    return out


class Settings:
    def __init__(self, path: Path):
        self.path = Path(path)

    def read_raw(self) -> dict:
        """Unvalidated on purpose: the catalog may have changed since it was saved. Profiles applies
        only what still makes sense (see Profiles._overlay)."""
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else dict(EMPTY)
        except (OSError, ValueError):
            return dict(EMPTY)

    def write(self, data: dict, user: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(data, updated_by=user, updated_at=time.time())
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=1, ensure_ascii=False)
            os.chmod(tmp, 0o660)  # the worker (another user, same group) must read it
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
