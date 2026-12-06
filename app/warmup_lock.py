# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""opencode's first-time setup takes minutes and two of them at once trip over each other. Whoever
does it (tools/opencode_warmup.py, started by the installer in the background) holds this lock in the
worker's HOME; the worker waits for it before launching a phase."""
from __future__ import annotations

import fcntl
from pathlib import Path


def default_path() -> Path:
    return Path.home() / ".opencode-warmup.lock"


def busy(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except OSError:
        pass  # never warmed up here, or not ours to read: nothing to wait for
    return False
