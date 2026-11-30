# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""set_name() must rewrite an existing codecome.yml in place: a stage-then-rename would publish
a file created by the web/worker process, silently changing its owner/group/mode (the bug fixed
2026-11-29, docs/TODO.md 'BUG (found 2026-11-27)')."""
import os

import pytest

from app.project_cfg import EMPTY_MARKER, EMPTY_SKELETON, ProjectNameError, clean_name, read_name, set_empty, set_name


def test_creates_when_missing(tmp_path):
    p = tmp_path / "codecome.yml"
    assert set_name(p, "My Audit") is True
    assert read_name(p.read_text()) == "My Audit"


def test_no_change_returns_false(tmp_path):
    p = tmp_path / "codecome.yml"
    p.write_text("project:\n  name: \"same\"\nagents:\n  a: 1\n")
    assert set_name(p, "same") is False


def test_existing_file_keeps_its_inode_and_mode(tmp_path):
    # The property that matters: rewriting in place never creates a new inode, so whatever
    # owner/group/mode the file had (set outside this process, e.g. by the uploader) survives.
    p = tmp_path / "codecome.yml"
    p.write_text("project:\n  name: \"old\"\nagents:\n  write: [tools/]\n")
    p.chmod(0o640)
    before = p.stat()
    assert set_name(p, "a brand new much longer name than before") is True
    after = p.stat()
    assert after.st_ino == before.st_ino  # same file, not a replacement
    assert oct(after.st_mode & 0o777) == oct(0o640)  # mode untouched
    assert read_name(p.read_text()) == "a brand new much longer name than before"
    assert "agents:" in p.read_text() and "write: [tools/]" in p.read_text()  # rest preserved


def test_shrinking_the_name_truncates_correctly(tmp_path):
    p = tmp_path / "codecome.yml"
    p.write_text('project:\n  name: "a much longer original name here"\n')
    assert set_name(p, "short") is True
    text = p.read_text()
    assert read_name(text) == "short"
    assert "longer original" not in text  # old bytes beyond the new length are gone


def test_symlink_target_refused(tmp_path):
    real = tmp_path / "real.yml"
    real.write_text("project:\n  name: \"x\"\n")
    link = tmp_path / "codecome.yml"
    link.symlink_to(real)
    with pytest.raises(ProjectNameError):
        set_name(link, "y")


@pytest.mark.parametrize("bad", ["", "   ", "a" * 81, "x/y", "..", "name.", EMPTY_MARKER])
def test_bad_names_rejected(bad):
    with pytest.raises(ProjectNameError):
        clean_name(bad)


def test_set_empty_resets_to_the_blank_skeleton(tmp_path):
    # 2026-11-30: a deleted audit must leave NO trace, not just its name - SEEN FOR REAL: a fresh
    # upload still showed the PREVIOUS audit's scope/agents, because the old set_empty() only
    # ever touched the name line. archive/reset call this instead of set_name() once the
    # workspace is empty.
    p = tmp_path / "codecome.yml"
    p.write_text('project:\n  name: "Prueba de Cartón piedra"\n'
                 'audit:\n  scope:\n    include: ["src/**"]\n'
                 'agents:\n  recon:\n    model: llama3.1:8b\n')
    before = p.stat()
    assert set_empty(p) is True
    after = p.stat()
    assert after.st_ino == before.st_ino  # same inode/owner/mode, same as set_name()
    assert p.read_text() == EMPTY_SKELETON
    assert read_name(p.read_text()) == EMPTY_MARKER
    assert "src/**" not in p.read_text()  # the previous audit's scope is gone
    assert "llama3.1" not in p.read_text()  # and its agent model pins
    assert set_empty(p) is False  # already empty: no-op, not an error


def test_set_empty_creates_the_skeleton_when_missing(tmp_path):
    p = tmp_path / "codecome.yml"
    assert set_empty(p) is True
    assert p.read_text() == EMPTY_SKELETON
