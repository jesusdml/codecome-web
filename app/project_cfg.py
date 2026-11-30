# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The audit's name lives in CodeCome's own configuration, `codecome.yml` → `project.name`
(CodeCome prints it; the ledger and the archives are keyed by it).

`set_name()` changes ONLY that line, never re-dumping the YAML: the rest of the file (comments,
agents, scope) is CodeCome's and stays byte for byte - rescue (app/archive.py) relies on this to
tell "untouched since the archive" apart from "edited since", and upload uses it to rename an
audit already in progress.

`set_empty()` is different on purpose: it runs right after archive/reset empties the workspace,
and must leave NO trace of the audit that just left - not just the name (PII about what was
audited) but also whatever CodeCome itself wrote into `agents:`/`audit:` during that audit's
phases (SEEN FOR REAL, user, 2026-11-30: archiving one test audit and uploading another still
showed the OLD one's scope/agents, because only the name line was ever touched). So it replaces
the whole file with CodeCome's own blank skeleton, name included - the next upload's set_name()
then only ever edits a line on top of that clean slate.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml

NAME_RE = re.compile(r"^[\w][\w .\-]{0,79}$")  # letters (any language), digits, space, dot, dash, underscore
MAX_CFG = 64 * 1024
# Reserved: codecome.yml's project.name after an archive/reset leaves no active project (user,
# 2026-11-30: a deleted audit's name must not keep showing - it is PII about what was audited).
# Never a real audit's name: clean_name() refuses it from user input, below.
EMPTY_MARKER = "Empty"

# CodeCome's own blank skeleton (user, 2026-11-30): what a workspace with no active audit looks
# like, matching the agent phases codecome-web's own PHASE_KEYS ("1".."6") drive.
EMPTY_SKELETON = (
    'project:\n'
    f'  name: "{EMPTY_MARKER}"\n'
    '\n'
    'audit:\n'
    '  scope:\n'
    '    # sandbox can run the application for validation and exploits.\n'
    '    include:\n'
    '    exclude: \n'
    'agents:\n'
    '  recon:\n'
    '    model: \n'
    '  auditor:\n'
    '    model: \n'
    '  reviewer:\n'
    '    model: \n'
    '  validator:\n'
    '    model: \n'
    '  exploiter:\n'
    '    model: \n'
    '  reporter:\n'
    '    model:\n'
)


class ProjectNameError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def clean_name(name) -> str:
    n = name.strip() if isinstance(name, str) else ""
    if not NAME_RE.match(n) or n.endswith((" ", ".")) or n == EMPTY_MARKER:
        raise ProjectNameError("project_name_invalid")
    return n


def read_name(text: str) -> str | None:
    try:
        cfg = yaml.safe_load(text) or {}
        v = (cfg.get("project") or {}).get("name") if isinstance(cfg, dict) else None
        return str(v) if v is not None else None
    except (yaml.YAMLError, AttributeError):
        return None


def with_name(text: str, name: str) -> str:
    """`text` with project.name set to `name` (a JSON string is a valid YAML double-quoted scalar)."""
    value = json.dumps(name, ensure_ascii=False)
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if re.match(r"^project:\s*(#.*)?$", l)), None)
    if start is None:
        new = f"project:\n  name: {value}\n" + ("\n" if text.strip() else "") + text
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and not lines[i][0].isspace()), len(lines))
        idx = next((i for i in range(start + 1, end) if re.match(r"^\s+name\s*:", lines[i])), None)
        if idx is not None:
            indent = re.match(r"^(\s+)", lines[idx]).group(1)
            nl = "\n" if lines[idx].endswith("\n") else ""
            lines[idx] = f"{indent}name: {value}{nl}"
        else:
            lines.insert(start + 1, f"  name: {value}\n")
        new = "".join(lines)
    if read_name(new) != name:
        raise ProjectNameError("project_name_write_failed")
    return new


def _replace(path: Path, exists: bool, new: str) -> None:
    # Rewrite the existing inode in place: a stage-then-os.replace() here would publish a file
    # created by this process, silently changing codecome.yml's owner/group (whoever uploaded the
    # project loses write access to their own file). r+ keeps the inode, so owner, group and mode
    # are untouched - only the content and size change.
    if exists:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        with os.fdopen(fd, "r+", encoding="utf-8") as f:
            f.write(new)
            f.truncate()
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o664)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)


def set_name(path: Path, name: str) -> bool:
    """Write project.name into codecome.yml (created if missing). Returns True if it changed."""
    name = clean_name(name)
    path = Path(path)
    old = ""
    exists = path.exists()
    if exists:
        if path.is_symlink() or path.stat().st_size > MAX_CFG:
            raise ProjectNameError("project_name_write_failed")
        old = path.read_text(encoding="utf-8")
        if read_name(old) == name:
            return False
    new = with_name(old, name)
    _replace(path, exists, new)
    return True


def set_raw(path: Path, content: str) -> bool:
    """Replace codecome.yml with `content` verbatim, keeping the inode/owner/mode when the file
    already exists (same technique as set_name()/set_empty()). Used by rescue (app/archive.py) to
    restore the archived file wholesale when the live one is still the blank skeleton - i.e.
    nothing has happened since the archive worth protecting."""
    path = Path(path)
    exists = path.exists()
    if exists:
        if path.is_symlink() or path.stat().st_size > MAX_CFG:
            raise ProjectNameError("project_name_write_failed")
        if path.read_text(encoding="utf-8") == content:
            return False
    _replace(path, exists, content)
    return True


def set_empty(path: Path) -> bool:
    """Replace codecome.yml with CodeCome's own blank skeleton (EMPTY_SKELETON) - called right
    after an archive or reset empties the workspace, so NOTHING of the audit that just left keeps
    showing: not just its name (PII) but also whatever it wrote into `agents:`/`audit:`. The next
    upload's set_name() only ever edits a line on top of this clean slate."""
    path = Path(path)
    exists = path.exists()
    if exists:
        if path.is_symlink() or path.stat().st_size > MAX_CFG:
            raise ProjectNameError("project_name_write_failed")
        if path.read_text(encoding="utf-8") == EMPTY_SKELETON:
            return False
    _replace(path, exists, EMPTY_SKELETON)
    return True
