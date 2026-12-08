# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""What somebody who is not an administrator launches with: the audit profile an administrator gave
them. Without a usable one they can look, but neither upload nor launch. On the bundled sample
project they choose at each launch: Mock, so a first try costs nothing, or their profile."""

from __future__ import annotations

from pathlib import Path

from .gates import PLACEHOLDERS

CODEQL_LEFTOVER = "_codeql_detected_source_root"  # CodeCome may create it inside src/ (its Makefile removes it)
MOCK_MODEL = "mock/mockmodel"


def problem(profiles, name: str | None) -> str | None:
    """None if `name` can be launched with; else none / missing / disabled / incomplete."""
    if not name:
        return "none"
    entry = next((p for p in profiles.public()["profiles"] if p["name"] == name), None)
    if entry is None:
        return "missing"
    if not entry["enabled"]:
        return "disabled"
    return "incomplete" if profiles.missing_phases(entry["phase_models"]) else None


def is_sample(root: Path, sample_dir: Path) -> bool:
    """src/ holds exactly the bundled sample, byte for byte (a project name would prove nothing)."""
    src, sample_dir = Path(root) / "src", Path(sample_dir)
    try:
        want = {p.relative_to(sample_dir).as_posix(): p for p in sample_dir.rglob("*") if p.is_file()}
        if not want or src.is_symlink() or not src.is_dir():
            return False
        seen = set()
        for p in src.rglob("*"):
            rel = p.relative_to(src).as_posix()
            if rel.split("/")[0] == CODEQL_LEFTOVER:
                continue
            if rel in PLACEHOLDERS or (p.is_dir() and not p.is_symlink()):
                continue
            if rel not in want or p.is_symlink() or p.stat().st_size != want[rel].stat().st_size \
                    or p.read_bytes() != want[rel].read_bytes():
                return False
            seen.add(rel)
        return seen == set(want)
    except OSError:
        return False
