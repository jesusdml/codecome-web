# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The version Settings shows comes from the running code, and must match what gets released."""
import tomllib
from pathlib import Path

from app import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_code_version_matches_pyproject():
    # tools/release.py tags from pyproject.toml; Settings shows app.__version__: they must not drift.
    assert tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"] == __version__
