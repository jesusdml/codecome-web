# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Keys out of everything the web shows or archives (AR-04, docs/DISENO-R8-AR04.md).

Done by the WORKER as things are written: it is the only one that knows the values. Only values it
knows to be keys: a generic pattern would also hide secrets of the audited code, which are findings.

A long value is looked for by fragments, so a key broken in two by line wrapping is still hidden: any
piece of 16 characters or more at its start or end, or of 23 or more from its middle.
"""
from __future__ import annotations

import codecs
import os
import select
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Mapping

from .monitor import ANSI_RE

MIN_LEN = 8      # shorter values would hit ordinary words
ANCHOR = 16
STRIDE = 8
IDLE_FLUSH = 1.0
LINE_MAX = 64 * 1024
FILE_MAX = 16 << 20
FILES_MAX = 2000


class Redactor:
    def __init__(self, secrets: Mapping[str, str]):
        self._anchors: list[tuple[str, int, str, str]] = []  # (fragment, its offset, value, name)
        seen = set()
        for name, value in secrets.items():
            if len(value) < MIN_LEN or value in seen:
                continue
            seen.add(value)
            if len(value) <= ANCHOR:
                starts, size = [0], len(value)
            else:
                size = ANCHOR
                starts = sorted(set(range(0, len(value) - ANCHOR + 1, STRIDE)) | {len(value) - ANCHOR})
            self._anchors.extend((value[i:i + size], i, value, name) for i in starts)

    def __bool__(self) -> bool:
        return bool(self._anchors)

    def text(self, s: str) -> str:
        spans = []
        for fragment, offset, value, name in self._anchors:
            pos = s.find(fragment)
            while pos != -1:
                start, a = pos, offset
                while start > 0 and a > 0 and s[start - 1] == value[a - 1]:
                    start, a = start - 1, a - 1
                end, b = pos + len(fragment), offset + len(fragment)
                while end < len(s) and b < len(value) and s[end] == value[b]:
                    end, b = end + 1, b + 1
                spans.append((start, end, name))
                pos = s.find(fragment, max(end, pos + 1))
        if not spans:
            return s
        spans.sort()
        merged = [list(spans[0])]
        for start, end, name in spans[1:]:
            if start < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end, name])
        out, last = [], 0
        for start, end, name in merged:
            out.append(s[last:start])
            out.append(f"[redacted:{name}]")
            last = end
        out.append(s[last:])
        return "".join(out)


class LogPump(threading.Thread):
    """A job's output, from its pipe to its log: no colour codes, no keys, line by line."""

    def __init__(self, source_fd: int, log_fd: int, redactor: Redactor):
        super().__init__(daemon=True)
        self.source, self.log, self.redactor = source_fd, log_fd, redactor

    def _put(self, line: str) -> None:
        try:
            line = self.redactor.text(ANSI_RE.sub("", line))
        except Exception:  # never write what could not be checked
            line = "[line dropped: redaction failed]\n"
        data = line.encode("utf-8", "replace")
        while data:
            data = data[os.write(self.log, data):]

    def run(self) -> None:
        decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        pending, since = "", time.monotonic()
        try:
            while True:
                ready, _, _ = select.select([self.source], [], [], IDLE_FLUSH / 4)
                if ready:
                    chunk = os.read(self.source, 65536)
                    if not chunk:
                        break
                    pending += decode(chunk)
                    since = time.monotonic()
                    *lines, pending = pending.split("\n")
                    for line in lines:
                        self._put(line + "\n")
                if pending and (len(pending) > LINE_MAX or time.monotonic() - since > IDLE_FLUSH):
                    self._put(pending)
                    pending = ""
            pending += decode(b"", True)
            if pending:
                self._put(pending)
        except OSError as e:
            print(f"log: {e.strerror}", file=sys.stderr, flush=True)
        finally:
            os.close(self.source)


def scrub_file(path: Path, r: Redactor, *, max_bytes: int = FILE_MAX) -> bool | None:
    """Rewrite a file of ours in place without the keys. True changed, False clean, None not checked."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1 or st.st_size > max_bytes:
            return None
        data = b""
        while len(data) < st.st_size:
            chunk = os.pread(fd, st.st_size - len(data), len(data))
            if not chunk:
                break
            data += chunk
        text = data.decode("utf-8", "surrogateescape")  # what is not touched stays byte for byte
        clean = r.text(text)
        if clean == text:
            return False
        new = clean.encode("utf-8", "surrogateescape")
        done = 0
        while done < len(new):
            done += os.pwrite(fd, new[done:], done)
        os.ftruncate(fd, len(new))
        return True
    except OSError:
        return None
    finally:
        os.close(fd)


def scrub_tree(root: Path, dirs: tuple[str, ...], since: float, r: Redactor, *,
               log: Callable[[str], None], max_files: int = FILES_MAX) -> int:
    """Files a job wrote under `dirs`. Symlinks are never followed. Returns how many were changed."""
    if not r:
        return 0
    changed = seen = skipped = 0
    for d in dirs:
        base = Path(root) / d
        if base.is_symlink():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [x for x in dirnames if not os.path.islink(os.path.join(dirpath, x))]
            for name in filenames:
                path = Path(dirpath) / name
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_ctime < since:
                    continue
                seen += 1
                done = None if seen > max_files else scrub_file(path, r)
                changed += done is True
                skipped += done is None
    if changed:
        log(f"keys redacted from {changed} file(s) the phase wrote")
    if skipped:
        log(f"{skipped} file(s) not checked for keys (too many, too large or not ours)")
    return changed


def redact_old_logs(log_dir: Path, r: Redactor, marker: Path, *, beat: Callable[[], None] = lambda: None) -> int:
    """Once, on upgrade: the job logs written before keys were redacted."""
    if marker.exists() or not r:
        return 0
    changed = 0
    for path in sorted(Path(log_dir).glob("*.log")):
        changed += scrub_file(path, r, max_bytes=64 << 20) is True
        beat()
    marker.touch()
    return changed
