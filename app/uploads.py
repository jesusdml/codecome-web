# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Web side of "Upload code": the browser PUTs the raw archive, we stream it to
`<data>/uploads/<32 hex>.part` (0640, group shared with the worker) with a hard size cap and a
magic-byte check. Extraction is the worker's job (`app/maintenance.py`, `app/safe_extract.py`).
"""
from __future__ import annotations

import io
import os
import re
import secrets
import tarfile
import zipfile
from pathlib import Path
from typing import AsyncIterator

ID_RE = re.compile(r"^[0-9a-f]{32}$")
SUFFIX = ".part"
MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b")
MAX_AGE_S = 24 * 3600


class UploadError(Exception):
    def __init__(self, code: str, status: int = 400, **params):
        super().__init__(code)
        self.code, self.status, self.params = code, status, params


def path_of(base: Path, upload_id: str) -> Path:
    if not isinstance(upload_id, str) or not ID_RE.match(upload_id):
        raise UploadError("upload_not_found", 404)
    return Path(base) / (upload_id + SUFFIX)


def clear(base: Path, keep: str | None = None, max_age: float | None = None, now: float | None = None) -> int:
    """Remove pending uploads (all but `keep`, or only those older than `max_age`)."""
    import time
    now = now or time.time()
    n = 0
    try:
        names = os.listdir(base)
    except FileNotFoundError:
        return 0
    for name in names:
        if not name.endswith(SUFFIX) or not ID_RE.match(name[: -len(SUFFIX)]) or name[: -len(SUFFIX)] == keep:
            continue
        p = Path(base) / name
        try:
            if max_age is not None and now - os.lstat(p).st_mtime <= max_age:
                continue
            os.unlink(p)
            n += 1
        except FileNotFoundError:
            pass
    return n


async def receive(chunks: AsyncIterator[bytes], base: Path, max_bytes: int) -> tuple[str, int]:
    """Write the body to a new upload file; returns (id, size). Deleted again on any refusal."""
    base = Path(base)
    base.mkdir(mode=0o2770, parents=True, exist_ok=True)
    upload_id = secrets.token_hex(16)
    path = base / (upload_id + SUFFIX)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    size, head, ok = 0, b"", False
    try:
        os.fchmod(fd, 0o640)
        async for chunk in chunks:
            if not chunk:
                continue
            size += len(chunk)
            if size > max_bytes:
                raise UploadError("upload_too_large", 413, max_mb=max_bytes // (1024 * 1024))
            if len(head) < 4:
                head = (head + chunk)[:4]
            os.write(fd, chunk)
        if size == 0:
            raise UploadError("upload_empty")
        if not head.startswith(MAGIC):  # the type by content, never by the file name
            raise UploadError("not_archive")
        ok = True
        return upload_id, size
    finally:
        os.close(fd)
        if not ok:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass


# Goes only into the download. It is also what tells the two apart: an uploaded copy has one file more than
# the sample the button loads, so it is audited like anybody's own code, not with Mock (assigned.is_sample).
SAMPLE_NOTE = ("A tiny web service to try CodeCome Web with a real model.\n"
               "It has security flaws on purpose: read it, upload it, but never run it on a network.\n")


def sample_zip(sample_dir: Path) -> bytes:
    """The sample project to take away: read it first, then upload it as your own code."""
    sample_dir = Path(sample_dir)
    files = sorted(p for p in sample_dir.rglob("*") if p.is_file() and not p.is_symlink()) if sample_dir.is_dir() else []
    if not files:
        raise UploadError("sample_unavailable", 404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.writestr("sample-app/" + f.relative_to(sample_dir).as_posix(), f.read_bytes())
        zf.writestr("sample-app/ABOUT-THIS-SAMPLE.txt", SAMPLE_NOTE)
    return buf.getvalue()


def make_sample(sample_dir: Path, base: Path) -> tuple[str, int]:
    """The bundled sample project (config/mock/sample-src) as a pending upload: a .tar.gz built here
    from the directory's own files, so the worker extracts it through the very same path as any
    archive the user uploads (same checks, same naming). Returns (id, size)."""
    sample_dir, base = Path(sample_dir), Path(base)
    files = sorted(p for p in sample_dir.rglob("*") if p.is_file() and not p.is_symlink()) if sample_dir.is_dir() else []
    if not files:
        raise UploadError("sample_unavailable", 404)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for f in files:
            data = f.read_bytes()
            ti = tarfile.TarInfo("sample-app/" + f.relative_to(sample_dir).as_posix())
            ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
            tf.addfile(ti, io.BytesIO(data))
    raw = buf.getvalue()
    base.mkdir(mode=0o2770, parents=True, exist_ok=True)
    upload_id = secrets.token_hex(16)
    fd = os.open(base / (upload_id + SUFFIX), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
    try:
        os.fchmod(fd, 0o640)
        os.write(fd, raw)
    finally:
        os.close(fd)
    return upload_id, len(raw)
