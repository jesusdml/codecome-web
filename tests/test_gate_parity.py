# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""AR-03: the web's gates against CodeCome's real ones (needs CODECOME_E2E=<a CodeCome checkout>)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.gates import EVIDENCE_TEMPLATE_MARKERS, NOTES_FOR_2, verdict
from app.itemdb import ItemDB
from tools import gate_parity

CHECKOUT = os.environ.get("CODECOME_E2E")
PINNED = Path(__file__).parent.parent / "app" / "codecome_gates.sha256"
needs_codecome = pytest.mark.skipif(not CHECKOUT, reason="CODECOME_E2E is not set")


def test_the_pinned_hashes_name_the_two_gate_files():
    rows = [line.split() for line in PINNED.read_text().splitlines()]
    assert [r[1] for r in rows] == ["tools/gate-check.py", "tools/phases/gates.py"]
    assert all(len(r[0]) == 64 and int(r[0], 16) >= 0 for r in rows)


def test_the_comparison_tool_refuses_root(monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("it ran something"))
    assert gate_parity.main(["/nonexistent"]) == 1
    assert "root" in capsys.readouterr().err


@needs_codecome
def test_the_checkout_is_the_one_the_hashes_were_taken_from():
    assert subprocess.run(["sha256sum", "--quiet", "-c", str(PINNED)], cwd=CHECKOUT).returncode == 0


def put(root, rel, text="x"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def finding(status, body="validation:\n  status: CONFIRMED\n"):
    return lambda r: put(r, f"itemdb/findings/{status}/CC-0001-x.md", f"---\nid: CC-0001\n{body}---\nbody\n")


def both(*steps):
    return lambda r: [s(r) for s in steps]


def files(*rels, text="x"):
    return lambda r: [put(r, rel, text) for rel in rels]


README = "itemdb/evidence/CC-0001/README.md"
STATES = [
    ("1", None, files()),
    ("1", None, files("src/.gitkeep")),
    ("1", None, files("src/a/b.c")),
    ("2", None, files()),
    ("2", None, files(*(f"itemdb/notes/{n}" for n in NOTES_FOR_2[:2]))),
    ("2", None, files(*(f"itemdb/notes/{n}" for n in NOTES_FOR_2))),
    ("3", None, files()),
    ("4", "CC-0001", files()),
    ("4", "CC-0001", finding("PENDING")),
    ("4", "CC-0001", finding("CONFIRMED")),
    ("5", "CC-0001", finding("PENDING")),
    ("5", "CC-0001", finding("CONFIRMED")),
    ("5", "CC-0001", both(finding("CONFIRMED", "validation:\n  status: PENDING\n"), files(README, text="real"))),
    ("5", "CC-0001", both(finding("CONFIRMED"), files(README, text=EVIDENCE_TEMPLATE_MARKERS[3]))),
    ("5", "CC-0001", both(finding("CONFIRMED"), files(README, text="It returned another user's row."))),
    ("5", "CC-0001", both(finding("CONFIRMED"), files("itemdb/evidence/CC-0001/log.txt"))),
    ("6", None, files()),
    ("6", None, finding("REJECTED")),
]


@needs_codecome
def test_same_verdicts_as_codecome(tmp_path):
    differ = []
    for i, (key, fid, build) in enumerate(STATES):
        root = tmp_path / str(i) / "CodeCome"
        shutil.copytree(Path(CHECKOUT) / "tools", root / "tools", symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(Path(CHECKOUT) / "codecome.yml", root / "codecome.yml")
        build(root)
        cc = gate_parity.theirs(root, sys.executable, str(tmp_path / "pyc"), key, fid)
        web = verdict(root, key, fid, ItemDB(root))
        if cc != web.ok:
            differ.append((i, key, cc, web.ok, web.check))
    assert not differ
