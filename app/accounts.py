# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The users file: reading, writing, roles. Shared by the web and tools/adduser.py.

Passwords stay as `name: hash` at the top level, exactly as in 1.2.x. Everything newer (role,
MFA) lives under the reserved key "#accounts", which can never be a user name, so an older
version still lets everybody in with their password. Keys this version does not know are kept.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

META = "#accounts"
NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
PASSWORD_MIN, PASSWORD_MAX = 12, 256
MAX_BYTES = 1 << 20
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class Untrusted(OSError):
    """The users file is not ours to believe: someone else's, or writable by others."""


class Refused(Exception):
    """A change the rules do not allow. `code` is the stable error code of the API."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Store:
    users: dict[str, str] = field(default_factory=dict)  # name -> password hash
    meta: dict[str, dict] = field(default_factory=dict)  # name -> role, totp, recovery
    managed: bool = False  # roles are kept in the file (before that: the unit's list only)
    malformed: bool = False  # "#accounts" unusable: passwords still work

    def totp(self, name: str) -> dict | None:
        t = self.meta.get(name, {}).get("totp")
        return t if isinstance(t, dict) and isinstance(t.get("secret"), str) else None

    def recovery(self, name: str) -> list[str]:
        r = self.meta.get(name, {}).get("recovery")
        return [x for x in r if isinstance(x, str)] if isinstance(r, list) else []

    def profile(self, name: str) -> str | None:
        """The audit profile an administrator assigned (not part of the fingerprint: no sign-out)."""
        p = self.meta.get(name, {}).get("profile")
        return p if isinstance(p, str) and p else None

    def fingerprint(self, name: str) -> str:
        """Changes with the password or the MFA secret: sessions are tied to it."""
        t = self.totp(name)
        raw = f"{self.users.get(name, '')}\0{t['secret'] if t else ''}"
        return hashlib.sha256(raw.encode()).hexdigest()


def name_ok(name: str) -> bool:
    return bool(NAME_RE.fullmatch(name))


def password_problem(password: str) -> str | None:
    if len(password) < PASSWORD_MIN:
        return "password_too_short"
    if len(password) > PASSWORD_MAX or _CTRL.search(password):
        return "password_invalid"
    return None


def _block(raw: dict) -> dict | None:
    """The "#accounts" block if it has the expected shape; None when it does not."""
    block = raw.get(META, {})
    if not isinstance(block, dict):
        return None
    users = block.get("users", {})
    if not isinstance(users, dict) or not all(isinstance(v, dict) for v in users.values()):
        return None
    if not isinstance(block.get("admins_managed", False), bool):
        return None
    return block


def parse(raw: dict) -> Store:
    users = {str(k): v for k, v in raw.items() if isinstance(v, str) and not str(k).startswith("#")}
    block = _block(raw)
    if block is None:
        return Store(users=users, malformed=True)
    meta = {n: m for n, m in block.get("users", {}).items() if n in users}
    return Store(users=users, meta=meta, managed=block.get("admins_managed", False))


def read_raw(path: Path) -> dict:
    """The file as it is. A missing file is empty; a file we cannot trust raises."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o022:
            raise Untrusted(f"{path}: must be a regular file owned by this user and not writable by others")
        if st.st_size > MAX_BYTES:
            raise Untrusted(f"{path}: too large to be a users file")
        data = json.loads(f.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a users file")
    return data


@contextmanager
def _locked(path: Path):
    fd = os.open(path.parent / f".{path.stem}.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def update(path: Path, mutate):
    """Read, change and replace the file under a lock. If `mutate` raises, nothing is written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        raw = read_raw(path)
        result = mutate(raw)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(raw, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return result


# --- roles ---------------------------------------------------------------------------------

def is_admin(store: Store, name: str, unit: set[str]) -> bool:
    if store.managed:
        return name in unit or store.meta.get(name, {}).get("admin") is True
    return not unit or name in unit


def admin_source(store: Store, name: str, unit: set[str]) -> str | None:
    if not is_admin(store, name, unit):
        return None
    if name in unit:
        return "unit"
    return "file" if store.managed else "legacy"


def admins(store: Store, unit: set[str]) -> list[str]:
    return [n for n in store.users if is_admin(store, n, unit)]


# --- changes (on the raw dict, inside update()) ----------------------------------------------

def set_profile(raw: dict, name: str, profile: str | None) -> None:
    if not isinstance(raw.get(name), str):
        raise Refused("user_not_found")
    meta = user_meta(raw, name)
    if profile:
        meta["profile"] = profile
    else:
        meta.pop("profile", None)


def rename_profile(raw: dict, old: str, new: str) -> None:
    """Whoever had the renamed profile keeps it."""
    for name in [n for n in raw if isinstance(raw.get(n), str)]:
        if parse(raw).profile(name) == old:
            user_meta(raw, name)["profile"] = new


def user_meta(raw: dict, name: str) -> dict:
    if _block(raw) is None:
        raise Refused("users_file_malformed")
    block = raw.setdefault(META, {})
    block.setdefault("format", 1)
    users = block.setdefault("users", {})
    for orphan in [n for n in users if not isinstance(raw.get(n), str)]:
        del users[orphan]  # removed by an older version or by hand
    return users.setdefault(name, {})


def manage_roles(raw: dict, unit: set[str]) -> None:
    """Move to roles in the file without changing anybody's: write down who is admin today."""
    store = parse(raw)
    if store.malformed:
        raise Refused("users_file_malformed")
    if store.managed:
        return
    for name in store.users:
        user_meta(raw, name)["admin"] = is_admin(store, name, unit)
    raw.setdefault(META, {"format": 1})["admins_managed"] = True


def _need_admin(raw: dict, unit: set[str]) -> None:
    if not admins(parse(raw), unit):
        raise Refused("last_admin")


def add_user(raw: dict, name: str, password_hash: str, admin: bool, unit: set[str]) -> None:
    if name in raw:
        raise Refused("user_exists")
    manage_roles(raw, unit)  # first: the newcomer must not inherit "everybody is admin"
    raw[name] = password_hash
    user_meta(raw, name)["admin"] = admin


def set_admin(raw: dict, name: str, admin: bool, unit: set[str]) -> None:
    if name not in parse(raw).users:
        raise Refused("user_not_found")
    if name in unit:
        raise Refused("admin_pinned")
    manage_roles(raw, unit)
    user_meta(raw, name)["admin"] = admin
    _need_admin(raw, unit)


def delete_user(raw: dict, name: str, unit: set[str]) -> None:
    if name not in parse(raw).users:
        raise Refused("user_not_found")
    if name in unit:
        raise Refused("admin_pinned")
    manage_roles(raw, unit)
    del raw[name]
    raw[META]["users"].pop(name, None)
    _need_admin(raw, unit)


def set_password(raw: dict, name: str, password_hash: str) -> None:
    if name not in parse(raw).users:
        raise Refused("user_not_found")
    raw[name] = password_hash


def reset_mfa(raw: dict, name: str) -> None:
    if name not in parse(raw).users:
        raise Refused("user_not_found")
    meta = user_meta(raw, name)
    meta.pop("totp", None)
    meta.pop("recovery", None)
