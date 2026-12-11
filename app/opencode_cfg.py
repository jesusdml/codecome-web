# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The configuration `opencode` reads, written by the WORKER from what Settings recorded in
providers.json (AR-02). The web never writes it: a file the web could write is a file a compromised web
could use to run code as the worker. A "local" provider needs an entry of its own (npm
@ai-sdk/openai-compatible) before `opencode` knows the endpoint exists; Anthropic is built in.
"""
from __future__ import annotations

import copy
import errno
import json
import os
import re
import secrets
import stat
from pathlib import Path
from typing import Callable

MAX_CFG = 256 * 1024
DEFAULT_CONTEXT = 65536  # the minimum the web asks of a local model (Settings, README)
DEFAULT_OUTPUT = 4096
PROVIDER_ID_RE = re.compile(r"^ccw-[a-z0-9][a-z0-9_-]{0,23}$")  # "ccw-" marks it as managed by us,
# never collides with a hand-written provider id like "local-ollama"


class OpencodeCfgError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def provider_id_for(profile_name: str) -> str:
    return "ccw-" + profile_name


def limit_for(context: int, output: int | None = None) -> dict:
    """What opencode is told a model can hold and write in one go. The output is what the
    administrator set for the model (a long file is cut off at this size: step finished 'length'),
    else DEFAULT_OUTPUT; never more than half the context, which must also hold the prompt."""
    return {"context": context, "output": min(output or DEFAULT_OUTPUT, context // 2)}  # opencode wants both


# ===================================================================== the generator (AR-02)
# The web only records DATA (providers.json). The worker turns it into the file opencode reads, in a
# directory the web cannot write, from a closed list of fields: whatever else the web might have put
# in a configuration file (an MCP server, a plugin, an address of its own for a native provider) never
# gets there. docs/DISENO-AR02.md has the whole design.

NPM_OPENAI_COMPAT = "@ai-sdk/openai-compatible"
RESERVED_IDS = frozenset({"test"})  # only the fixed base defines these
LOCAL_DEFAULT = Path("/etc/codecome-web/opencode.local.json")  # the administrator's own entries (root's)
EFFECTIVE_DIR = ".codecome-web"  # under the worker's HOME
EFFECTIVE_NAME = "opencode.json"
MANUAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
URL_RE = re.compile(r"^https?://[^\s{}]{1,250}$")
ENV_REF_RE = re.compile(r"^\{env:[A-Z][A-Z0-9_]{0,63}\}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\/-]{0,79}$")  # app/providers.py MODEL_NAME_RE
NAME_MAX = 60

# What the mock needs (it replaces config/opencode.example.json, which used to be a file the web could edit).
BASE = {
    "$schema": "https://opencode.ai/config.json",
    "provider": {
        "test": {
            "type": "openai",
            "options": {"baseURL": "http://127.0.0.1:{env:MOCKLLM_PORT}/v1", "apiKey": "sk-test"},
            "models": {"mockmodel": {}},
        }
    },
    "agent": {"test": {"temperature": 0, "top_p": 1}},
}

Log = Callable[[str], None]


def effective_path(home: Path | None = None) -> Path:
    """The file opencode is told to read: under the HOME the worker's unit fixes."""
    return Path(home or Path.home()) / EFFECTIVE_DIR / EFFECTIVE_NAME


def local_path(environ=None) -> Path:
    environ = os.environ if environ is None else environ
    return Path(environ.get("CODECOME_OPENCODE_LOCAL") or LOCAL_DEFAULT)


def _braces(value) -> bool:
    if isinstance(value, str):
        return "{" in value or "}" in value
    if isinstance(value, dict):
        return any(_braces(k) or _braces(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_braces(v) for v in value)
    return False


def _depth(value, n: int = 0) -> int:
    if isinstance(value, dict):
        return max([_depth(v, n + 1) for v in value.values()] + [n + 1])
    if isinstance(value, list):
        return max([_depth(v, n + 1) for v in value] + [n + 1])
    return n


def _clean_manual(pid: str, p, log: Log) -> dict | None:
    """One hand-written provider entry, cut down to what is safe; None if it cannot be kept."""
    if not isinstance(p, dict):
        return None
    if p.get("npm", NPM_OPENAI_COMPAT) != NPM_OPENAI_COMPAT:
        log(f"manual entry {pid}: npm package not allowed, entry left out")
        return None
    out: dict = {}
    if p.get("npm"):
        out["npm"] = NPM_OPENAI_COMPAT
    name = p.get("name")
    if isinstance(name, str) and len(name) <= NAME_MAX and not _braces(name):
        out["name"] = name
    opts = p.get("options") or {}
    if not isinstance(opts, dict):
        return None
    options: dict = {}
    if "baseURL" in opts:
        if not isinstance(opts["baseURL"], str) or not URL_RE.match(opts["baseURL"]):
            log(f"manual entry {pid}: bad baseURL, entry left out")
            return None
        options["baseURL"] = opts["baseURL"]
    if "apiKey" in opts:
        if not isinstance(opts["apiKey"], str) or not ENV_REF_RE.match(opts["apiKey"]):
            log(f"manual entry {pid}: apiKey must be an {{env:NAME}} reference, entry left out")
            return None
        options["apiKey"] = opts["apiKey"]
    for tk in ("timeout", "chunkTimeout"):  # slow local models need both
        t = opts.get(tk)
        if tk in opts and (t is False or (type(t) is int and t >= 0)):
            options[tk] = t
    dropped = sorted(set(opts) - {"baseURL", "apiKey", "timeout", "chunkTimeout"})
    if dropped:
        log(f"manual entry {pid}: options {', '.join(map(str, dropped))} not allowed, ignored")
    out["options"] = options
    models = {}
    for m, v in (p.get("models") or {}).items() if isinstance(p.get("models") or {}, dict) else []:
        if MODEL_RE.match(str(m)) and isinstance(v, dict) and not _braces(v) and _depth(v) <= 4:
            models[m] = v
    out["models"] = models
    extra = sorted(set(p) - {"npm", "name", "options", "models"})
    if extra:
        log(f"manual entry {pid}: fields {', '.join(map(str, extra))} not allowed, ignored")
    return out


def load_local(path: Path | None = None, log: Log = print) -> dict:
    """The administrator's own provider entries ({"provider": {...}}), cut down to the closed list.
    Never raises: a file that is not the administrator's, or not valid, is ignored whole."""
    path = Path(path) if path is not None else local_path()
    empty: dict = {"provider": {}}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return empty
    except OSError as e:
        log(f"{path}: not read ({errno.errorcode.get(e.errno, e.errno)})")
        return empty
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CFG or st.st_uid not in (0, os.geteuid())
                or st.st_mode & 0o022):
            log(f"{path}: ignored (must be a regular file of root or of this user, not writable by others)")
            return empty
        raw = os.read(fd, MAX_CFG + 1)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        log(f"{path}: ignored (not valid JSON)")
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("provider", {}), dict):
        log(f"{path}: ignored (unexpected structure)")
        return empty
    for k in sorted(set(data) - {"provider", "$schema"}):
        log(f"{path}: top-level key {k!r} is not allowed here, ignored")
    out: dict = {}
    for pid, p in data.get("provider", {}).items():
        if not MANUAL_ID_RE.match(str(pid)) or str(pid).startswith("ccw-") or pid in RESERVED_IDS:
            log(f"manual entry {pid!r}: id not allowed, ignored")
            continue
        clean = _clean_manual(pid, p, log)
        if clean is not None:
            out[pid] = clean
    return {"provider": out}


def build(providers: dict, local: dict | None = None, log: Log = print) -> dict:
    """The configuration opencode will read. Pure: `providers` is Providers.snapshot(), `local` is
    load_local()."""
    from . import apikeys  # here: apikeys needs nothing of ours, but keep this module importable alone
    local = local or {"provider": {}}
    out = copy.deepcopy(BASE)
    prov = out["provider"]
    for pid, entry in local["provider"].items():
        prov[pid] = copy.deepcopy(entry)
    users: dict[str, list[str]] = {}
    for sid, p in providers["providers"].items():
        if p["kind"] == "local" and p["base_url"] and p["opencode_provider_id"]:
            users.setdefault(p["opencode_provider_id"], []).append(sid)
    mine = {}
    for oid, sids in users.items():
        if len(sids) > 1:
            log(f"providers {', '.join(sids)} share the opencode id {oid}: none of them is written")
            continue
        sid = sids[0]
        p = providers["providers"][sid]
        models = {m: {"limit": limit_for(v.get("context") or DEFAULT_CONTEXT, v.get("output"))} for m, v in p["models"].items()}
        if PROVIDER_ID_RE.match(oid):
            if _braces(p["label"]) or _braces(p["base_url"]) or not URL_RE.match(p["base_url"]):
                log(f"provider {sid}: name or address not allowed, left out")
                continue
            options = {"baseURL": p["base_url"]}
            if p["has_api_key"]:
                options["apiKey"] = "{env:" + apikeys.provider_key_name(sid) + "}"
            mine[oid] = {"npm": NPM_OPENAI_COMPAT, "name": p["label"], "options": options, "models": models}
        elif oid in local["provider"] and local["provider"][oid].get("options", {}).get("baseURL") == p["base_url"] \
                and not p["has_api_key"]:
            tgt = prov[oid].setdefault("models", {})  # a manual entry gains the models Settings lists
            for m, v in models.items():
                tgt.setdefault(m, v)
        else:
            log(f"provider {sid}: opencode id {oid!r} is neither ours nor a manual entry for its address, left out")
    for oid in sorted(mine):
        prov[oid] = mine[oid]
    return out


def _same_bytes(dfd: int, name: str, data: bytes) -> bool:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
    except OSError:
        return False
    try:
        return os.read(fd, len(data) + 1) == data
    finally:
        os.close(fd)


def write_effective(path: Path, data: dict) -> bool:
    """Atomic, never through a link, in a directory that is ours alone. True if the content changed."""
    path = Path(path)
    d = path.parent
    try:
        os.mkdir(d, 0o700)
    except FileExistsError:
        pass
    except OSError:
        raise OpencodeCfgError("opencode_cfg_invalid")
    try:
        dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise OpencodeCfgError("opencode_cfg_invalid")
    try:
        st = os.fstat(dfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o022:
            raise OpencodeCfgError("opencode_cfg_invalid")
        raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        if _same_bytes(dfd, path.name, raw):
            return False
        tmp = f".{path.name}.{secrets.token_hex(8)}.tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dfd)
            try:
                os.write(fd, raw)
                os.fchmod(fd, 0o644)  # the unit's umask is 0002: say the mode out loud
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, path.name, src_dir_fd=dfd, dst_dir_fd=dfd)
            os.fsync(dfd)
        except OSError:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
            raise OpencodeCfgError("opencode_cfg_invalid")
        return True
    finally:
        os.close(dfd)


def generate(providers_obj, *, dest: Path | None = None, local: Path | None = None,
             log: Log = print, anthropic_key_ref: bool = False) -> tuple[Path, dict]:
    """Read what the web recorded, write what opencode will read. Returns (path, content)."""
    dest = Path(dest) if dest is not None else effective_path()
    data = build(providers_obj.snapshot(), load_local(local, log), log)
    if anthropic_key_ref:  # opencode prefers auth.json over the variable unless the configuration names it
        options = data["provider"].setdefault("anthropic", {}).setdefault("options", {})
        if options.get("apiKey") not in (None, "{env:ANTHROPIC_API_KEY}"):
            log("anthropic: a key from Settings or worker.env replaces the manual entry's reference")
        options["apiKey"] = "{env:ANTHROPIC_API_KEY}"
    write_effective(dest, data)
    return dest, data
