# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Copies of the audited code that live outside src/, itemdb/ and runs/ (worker side): CodeCome's
transcripts in tmp/, what opencode keeps about the sessions run in this checkout, and the output of
the jobs. Emptying the workspace is only "for good" when these go too.

Only what belongs to this CodeCome checkout is touched: the worker may be an account that also uses
opencode for other things."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Callable

KEEP = (".gitkeep", ".keep")
TOOL_OUTPUT_RE = re.compile(r"tool-output/([A-Za-z0-9_-]+)")  # outputs too long to keep inline


def _remove(p: Path) -> int:
    """1 if it could not be removed."""
    try:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
    except OSError:
        return 1
    return 0


def scratch(root: Path, log: Callable[[str], None]) -> None:
    tmp = Path(root) / "tmp"
    if tmp.is_symlink() or not tmp.is_dir():
        return
    failed = sum(_remove(p) for p in tmp.iterdir() if p.name not in KEEP)
    if failed:
        log(f"warning: {failed} entries of CodeCome's tmp/ could not be removed")


def job_outputs(data: Path, job_ids, log: Callable[[str], None]) -> None:
    failed = sum(_remove(Path(data) / "logs" / f"{int(i)}.log") for i in job_ids)
    if failed:
        log(f"warning: {failed} job outputs could not be removed")


def _opencode_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "opencode"


def opencode(root: Path, log: Callable[[str], None], base: Path | None = None) -> None:
    """Delete the sessions opencode ran in `root` (messages, tool outputs and events with them), its
    snapshots of that folder and the long tool outputs those sessions saved."""
    base = Path(base) if base else _opencode_dir()
    root = os.path.realpath(root)
    mine = lambda d: bool(d) and (os.path.realpath(d) == root or os.path.realpath(d).startswith(root + os.sep))
    db = base / "opencode.db"
    saved: set[str] = set()
    if db.is_file():
        try:
            c = sqlite3.connect(db, timeout=15, isolation_level=None)
            try:
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA secure_delete=ON")
                ids = [i for i, d in c.execute("SELECT id, directory FROM session") if mine(d)]
                have_events = c.execute("SELECT 1 FROM sqlite_master WHERE name='event_sequence'").fetchone()
                if c.execute("SELECT 1 FROM sqlite_master WHERE name='part'").fetchone():
                    for i in ids:
                        for (text,) in c.execute("SELECT data FROM part WHERE session_id=?", (i,)):
                            saved.update(TOOL_OUTPUT_RE.findall(str(text)))
                c.execute("BEGIN IMMEDIATE")
                for i in ids:
                    c.execute("DELETE FROM session WHERE id=?", (i,))
                    if have_events:
                        c.execute("DELETE FROM event_sequence WHERE aggregate_id=?", (i,))
                c.execute("COMMIT")
                c.execute("VACUUM")  # deleted rows would otherwise stay readable in the file
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                c.close()
            log(f"opencode history of this checkout deleted: {len(ids)} sessions")
        except sqlite3.Error as e:
            log(f"warning: opencode's history could not be deleted ({e}): it still holds parts of the code")
    for config in base.glob("snapshot/*/*/config"):
        try:
            lines = config.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        if any(mine(ln.partition("=")[2].strip()) for ln in lines if ln.strip().startswith("worktree")):
            _remove(config.parent)
    for name in saved:
        _remove(base / "tool-output" / name)


def audit_copies(root: Path, data: Path | None, job_ids, log: Callable[[str], None]) -> None:
    """Never fails the archive or reset that asked: what cannot be removed is said in the job's output."""
    scratch(root, log)
    opencode(root, log)
    if data is not None:
        job_outputs(data, job_ids, log)
