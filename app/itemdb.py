# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Read-only access to CodeCome's itemdb.

Findings are Markdown files with a YAML header, stored in
`<root>/itemdb/findings/<STATUS>/CC-XXXX*.md`. The real status is the folder.
"""

from __future__ import annotations

import math
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import owasp

STATUSES = ("PENDING", "CONFIRMED", "EXPLOITED", "REJECTED", "DUPLICATE")
ID_RE = re.compile(r"^CC-\d{1,6}$")
_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.DOTALL)
FINDING_MAX = 2 * 1024 * 1024  # CC-0004: a finding is tens of KB; refuse anything absurd


class _NoAliasLoader(yaml.SafeLoader):
    """CC-0004: YAML anchors/aliases let a few hundred bytes expand exponentially once
    FastAPI's (non-memoising) JSON encoder walks the shared nodes - refuse them outright."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.events.AliasEvent):
            raise yaml.YAMLError("aliases are not allowed")
        return super().compose_node(parent, index)


def _json_safe(v, *, max_len=500, _depth=0):
    """CC-0004: coerce a YAML-parsed value to something FastAPI's strict JSON renderer
    (allow_nan=False) can always serialise - never a bare NaN/Infinity, never unbounded.
    Aliases are already refused at parse time (_NoAliasLoader), so recursion depth here is
    bounded by the actual file content, capped at FINDING_MAX bytes."""
    if _depth > 20:
        return None
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {str(k)[:max_len]: _json_safe(x, max_len=max_len, _depth=_depth + 1)
                for k, x in list(v.items())[:200]}
    if isinstance(v, list):
        return [_json_safe(x, max_len=max_len, _depth=_depth + 1) for x in v[:200]]
    return str(v)[:max_len]


class FindingNotFound(Exception):
    pass


class InvalidFindingId(ValueError):
    pass


@dataclass(frozen=True)
class Finding:
    id: str
    status: str  # status given by the folder
    meta: dict
    body: str

    def summary(self) -> dict:
        files = self.meta.get("files")
        files = [_json_safe(x, max_len=300) for x in files[:200]] if isinstance(files, list) else []
        return {
            "id": self.id,
            "status": self.status,
            "title": _json_safe(self.meta.get("title", "")),
            "severity": _json_safe(self.meta.get("severity", "")),
            "confidence": _json_safe(self.meta.get("confidence", "")),
            "category": _json_safe(self.meta.get("category", "")),
            "owasp": owasp.categorize(self.meta.get("cwe")),
            "files": files,
            "updated_at": str(self.meta.get("updated_at", "")),
        }

    def detail(self) -> dict:
        # CC-0004: the raw meta can hold any YAML value (NaN, oversized ints/strings/nesting);
        # _json_safe makes it safe for FastAPI's strict (allow_nan=False) renderer while keeping
        # the structure (CVSS block, CWE list, etc.) that the report/detail view expects.
        return {**self.summary(), "meta": _json_safe(self.meta), "body": self.body}


def validate_id(finding_id: str) -> str:
    """The id comes from the user: only CC-<digits> is accepted."""
    if not ID_RE.fullmatch(finding_id):
        raise InvalidFindingId(finding_id)
    return finding_id


# The agent writes in itemdb/ and the web reads it: every level is opened without following links,
# so nothing it swaps in (even between listing and reading) can point the web at another file.
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_dir(name, parent: int | None = None) -> int | None:
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=parent)
    except OSError:
        return None


def _names(dir_fd: int) -> list[str]:
    try:
        with os.scandir(dir_fd) as it:
            return sorted(e.name for e in it if e.name.startswith("CC-") and e.name.endswith(".md"))
    except OSError:
        return []


def _read(name: str, dir_fd: int) -> bytes | None:
    """A regular file with one name and a sane size, or None."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > FINDING_MAX:
            return None
        chunks, left = [], FINDING_MAX + 1
        while left > 0:
            b = os.read(fd, min(65536, left))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        data = b"".join(chunks)
        return data if len(data) <= FINDING_MAX else None  # CC-0004: it can grow while read
    except OSError:
        return None
    finally:
        os.close(fd)


def _parse(name: str, data: bytes, status: str) -> Finding:
    text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    m = _FRONTMATTER_RE.match(text)
    if m:
        meta = yaml.load(m.group(1), Loader=_NoAliasLoader) or {}  # CC-0004: no YAML aliases
        body = m.group(2)
    else:
        meta, body = {}, text
    if not isinstance(meta, dict):
        meta = {}
    fid = str(meta.get("id") or name[:-len(".md")].split("_")[0].split("-slug")[0])
    # The file name's id wins when the header is malformed.
    name_id = re.match(r"(CC-\d+)", name)
    if name_id:
        fid = name_id.group(1)
    return Finding(id=fid, status=status, meta=meta, body=body)


class ItemDB:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _files(self):
        """(status, name, folder descriptor) of each candidate; read it before asking for the next."""
        top = _open_dir(self.root)
        itemdb = None if top is None else _open_dir("itemdb", top)
        findings = None if itemdb is None else _open_dir("findings", itemdb)
        try:
            if findings is None:
                return
            for status in STATUSES:
                d = _open_dir(status, findings)
                if d is None:
                    continue
                try:
                    for name in _names(d):
                        yield status, name, d
                finally:
                    os.close(d)
        finally:
            for fd in (findings, itemdb, top):
                if fd is not None:
                    os.close(fd)

    def list_findings(self, status: str | None = None) -> list[Finding]:
        out = []
        for st, name, d in self._files():
            if status and st != status:
                continue
            data = _read(name, d)
            if data is None:
                continue
            try:
                out.append(_parse(name, data, st))
            except (yaml.YAMLError, UnicodeDecodeError):
                continue  # one broken file does not break the list
        return out

    def get_finding(self, finding_id: str) -> Finding:
        validate_id(finding_id)
        for f in self.list_findings():
            if f.id == finding_id:
                return f
        raise FindingNotFound(finding_id)

    def raw_finding(self, finding_id: str) -> tuple[str, bytes]:
        """The finding's file exactly as on disk (name, bytes), for "Download .md". Same file the
        detail view shows: the first one whose name starts with the id, folders in STATUSES order."""
        validate_id(finding_id)
        for _, name, d in self._files():
            m = re.match(r"(CC-\d+)", name)
            if m and m.group(1) == finding_id:
                data = _read(name, d)
                if data is not None:
                    return name, data
        raise FindingNotFound(finding_id)

    def counts(self) -> dict[str, int]:
        c = {s: 0 for s in STATUSES}
        for f in self.list_findings():
            c[f.status] += 1
        return c
