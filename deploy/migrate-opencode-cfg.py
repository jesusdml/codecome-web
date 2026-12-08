#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""One-time move of config/opencode.json out of the web's reach (AR-02). Run by root from the installer.

Up to 1.2.5 the WEB wrote config/opencode.json, which every phase read: a compromised web could have put
an MCP server or a plugin in it and run code as the worker. From 1.3.0 the worker writes the file opencode
reads (in its own home) from providers.json, and the administrator's own entries live in a file only root
writes. This script carries over what is worth keeping:

  * each model's context window -> providers.json (where it lives now);
  * hand-written provider entries that are safe -> the administrator's file (opencode.local.json);

and moves the old file, untouched, to a root-only backup. Standard library only and no import of the app:
it runs as root, and the app's code may belong to another user.

    migrate-opencode-cfg.py --config DIR --local FILE --backup-dir DIR [--dry-run]

Idempotent: a second run finds nothing to do. Exit 0 (even with warnings); 1 only if it could not write.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import re
import secrets
import stat
import sys
import time

MAX_CFG = 256 * 1024
NPM = "@ai-sdk/openai-compatible"
CCW_RE = re.compile(r"^ccw-[a-z0-9][a-z0-9_-]{0,23}$")
MANUAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
URL_RE = re.compile(r"^https?://[^\s{}]{1,250}$")
ENV_REF_RE = re.compile(r"^\{env:[A-Z][A-Z0-9_]{0,63}\}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\/-]{0,79}$")
CONTEXT_MIN, CONTEXT_MAX = 1024, 2_000_000
BACKUP = "opencode.json.pre-ar02"


def say(msg: str) -> None:
    print(f"migrate-opencode: {msg}", flush=True)


def _braces(v) -> bool:
    if isinstance(v, str):
        return "{" in v or "}" in v
    if isinstance(v, dict):
        return any(_braces(k) or _braces(x) for k, x in v.items())
    if isinstance(v, list):
        return any(_braces(x) for x in v)
    return False


def _depth(v, n: int = 0) -> int:
    if isinstance(v, dict):
        return max([_depth(x, n + 1) for x in v.values()] + [n + 1])
    if isinstance(v, list):
        return max([_depth(x, n + 1) for x in v] + [n + 1])
    return n


def read_plain(path: str, limit: int = MAX_CFG) -> bytes | None:
    """A regular file, never through a link, bounded. None if it is anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        return os.read(fd, limit + 1)
    finally:
        os.close(fd)


def write_atomic(path: str, data: bytes, mode: int, *, owner_of: str | None = None, root_owned: bool = False) -> None:
    """Temporary file beside it (never following a link), then rename. `owner_of`: copy that file's uid/gid
    and keep its mode instead (providers.json belongs to the web). `root_owned`: root:root when running as root."""
    d = os.path.dirname(path) or "."
    tmp = os.path.join(d, f".{os.path.basename(path)}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, data)
        if owner_of is not None:
            st = os.stat(owner_of)
            os.fchmod(fd, stat.S_IMODE(st.st_mode))
            if os.geteuid() == 0:
                os.fchown(fd, st.st_uid, st.st_gid)
        else:
            os.fchmod(fd, mode)
            if root_owned and os.geteuid() == 0:
                os.fchown(fd, 0, 0)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.close(fd)
    try:
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def clean_manual(pid: str, p, notes: list[str]) -> dict | None:
    """A hand-written entry, if it is entirely safe to keep as the administrator's own; else None (and why)."""
    if not isinstance(p, dict):
        notes.append(f"{pid}: not an object")
        return None
    if p.get("npm") != NPM:
        notes.append(f"{pid}: npm package is not {NPM}")
        return None
    opts = p.get("options") or {}
    if not isinstance(opts, dict):
        notes.append(f"{pid}: options are not an object")
        return None
    if not isinstance(opts.get("baseURL"), str) or not URL_RE.match(opts["baseURL"]):
        notes.append(f"{pid}: baseURL missing or not allowed")
        return None
    if "apiKey" in opts:
        notes.append(f"{pid}: has an apiKey (a file others can read must not carry one)")
        return None
    name = p.get("name")
    out: dict = {"npm": NPM}
    if isinstance(name, str) and len(name) <= 60 and not _braces(name):
        out["name"] = name
    options = {"baseURL": opts["baseURL"]}
    for tk in ("timeout", "chunkTimeout"):
        t = opts.get(tk)
        if tk in opts and (t is False or (type(t) is int and t >= 0)):
            options[tk] = t
    out["options"] = options
    models = {}
    raw = p.get("models") or {}
    for m, v in (raw.items() if isinstance(raw, dict) else []):
        if MODEL_RE.match(str(m)) and isinstance(v, dict) and not _braces(v) and _depth(v) <= 4:
            models[m] = v
    out["models"] = models
    extra = sorted(set(p) - {"npm", "name", "options", "models"}) + sorted(set(opts) - {"baseURL", "timeout", "chunkTimeout"})
    if extra:
        notes.append(f"{pid}: {', '.join(map(str, extra))} not carried over")
    return out


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def put_backup(old: str, dest: str, dry: bool) -> bool:
    """Move the old file to a root-only copy (rename, or copy across file systems)."""
    if dry:
        return True
    try:
        os.rename(old, dest)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        data = read_plain(old, MAX_CFG * 4)
        if data is None:
            return False
        write_atomic(dest, data, 0o600, root_owned=True)
        os.unlink(old)
        return True
    os.chmod(dest, 0o600)
    if os.geteuid() == 0:
        os.chown(dest, 0, 0)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--local", required=True)
    ap.add_argument("--backup-dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    dry = a.dry_run
    old = os.path.join(a.config, "opencode.json")
    bk = os.path.join(a.backup_dir, BACKUP)
    providers_path = os.path.join(a.config, "providers.json")
    pre = "would " if dry else ""
    try:
        if not os.path.lexists(a.local):
            say(f"{pre}create {a.local} (the administrator's own entries, empty)")
            if not dry:
                os.makedirs(os.path.dirname(a.local) or ".", exist_ok=True)
                write_atomic(a.local, b'{\n  "provider": {}\n}\n', 0o644, root_owned=True)
        if not os.path.lexists(old):
            say("nothing to migrate")
            return 0
        if os.path.islink(old) or read_plain(old) is None:
            dest = f"{bk}.{stamp()}.invalid"
            say(f"{old} is not a plain file of a sane size: {pre}moved to {dest} without reading it")
            return 0 if put_backup(old, dest, dry) else 1
        if os.path.lexists(bk):  # the migration was done before: this one was made by something else since
            dest = f"{bk}.{stamp()}"
            say(f"{old} appeared after a migration was done (an older version, or the web): not migrated, {pre}moved to {dest}")
            return 0 if put_backup(old, dest, dry) else 1
        try:
            data = json.loads(read_plain(old).decode("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("provider", {}), dict):
                raise ValueError
        except ValueError:
            dest = f"{bk}.{stamp()}.invalid"
            say(f"{old} is not valid: {pre}moved to {dest}")
            return 0 if put_backup(old, dest, dry) else 1
        old_providers = data.get("provider", {})

        # 1. each model's context -> providers.json
        raw = read_plain(providers_path)
        if raw is None:
            say(f"{providers_path} could not be read: contexts not carried over")
        else:
            try:
                prov = json.loads(raw.decode("utf-8"))
                changed = 0
                for sid, p in (prov.get("providers") or {}).items():
                    oid = p.get("opencode_provider_id") or ""
                    if p.get("kind") != "local" or not CCW_RE.match(oid) or oid not in old_providers:
                        continue
                    theirs = (old_providers[oid] or {}).get("models") or {}
                    for m, entry in (p.get("models") or {}).items():
                        ctx = ((theirs.get(m) or {}).get("limit") or {}).get("context") if isinstance(theirs, dict) else None
                        if (isinstance(entry, dict) and "context" not in entry and type(ctx) is int
                                and CONTEXT_MIN <= ctx <= CONTEXT_MAX):
                            entry["context"] = ctx
                            changed += 1
                if changed:
                    say(f"{pre}carry {changed} context window(s) to {providers_path}")
                    if not dry:
                        write_atomic(providers_path, (json.dumps(prov, indent=1, ensure_ascii=False) + "\n").encode(),
                                     0o660, owner_of=providers_path)
            except (ValueError, AttributeError):
                say(f"{providers_path} is not valid: contexts not carried over")

        # 2. safe hand-written entries -> the administrator's file
        loc_raw = read_plain(a.local)
        if loc_raw is None and dry and not os.path.lexists(a.local):
            loc_raw = b'{"provider": {}}'  # a dry run has not created it: show what would go in
        try:
            local = json.loads(loc_raw.decode("utf-8")) if loc_raw else {"provider": {}}
            if not isinstance(local.get("provider"), dict):
                local = {"provider": {}}
        except ValueError:
            local = {"provider": {}}
            say(f"{a.local} is not valid JSON: left as it is, entries not carried over")
            loc_raw = None
        review, moved = [], []
        for pid, p in old_providers.items():
            if pid == "test" or CCW_RE.match(str(pid)):
                if CCW_RE.match(str(pid)):
                    extras = []
                    if isinstance(p, dict):
                        extras = sorted(set(p.get("options") or {}) - {"baseURL", "apiKey"})
                    if extras:
                        review.append(f"{pid}: options {', '.join(extras)} are not kept (put them in a manual entry of {a.local})")
                continue
            if not MANUAL_ID_RE.match(str(pid)):
                review.append(f"{pid}: id not allowed")
                continue
            if pid in local["provider"]:
                continue  # root's entry stands
            notes: list[str] = []
            clean = clean_manual(pid, p, notes)
            if clean is None:
                review.extend(notes)
                continue
            review.extend(notes)
            local["provider"][pid] = clean
            moved.append(pid)
        extra_top = sorted(set(data) - {"$schema", "provider", "agent"})
        if extra_top:
            review.append(f"top-level keys {', '.join(extra_top)} are not carried over")
        if moved and loc_raw is not None:
            say(f"{pre}carry the hand-written entries {', '.join(moved)} to {a.local}")
            if not dry:
                write_atomic(a.local, (json.dumps(local, indent=2, ensure_ascii=False) + "\n").encode(), 0o644, root_owned=True)
        for line in review:
            say(f"review by hand (the old file is kept in {bk}): {line}")

        # 3. the old file, untouched, to a root-only backup
        say(f"{pre}move {old} to {bk} (root only)")
        if not dry:
            os.makedirs(a.backup_dir, exist_ok=True)
        return 0 if put_backup(old, bk, dry) else 1
    except OSError as e:
        say(f"could not finish: {errno.errorcode.get(e.errno, e.errno)} {e.filename or ''}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
