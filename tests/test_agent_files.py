# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Files the AI agent would take as ORDERS never reach src/ from an uploaded archive."""
import io
import tarfile
import zipfile

import pytest

from app.safe_extract import ExtractError, extract, is_agent_file

BAD = ["AGENTS.md", "pkg/Agents.MD", "pkg/deep/CLAUDE.md", "CONTEXT.md", "opencode.json", "web/opencode.jsonc",
       ".opencode/plugin/x.js", "a/.Claude/settings.json"]
GOOD = ["app.py", "pkg/agents.py", "pkg/AGENTS.md.txt", "docs/context.rst", "my.opencode/x.py", "claude/api.py"]


def make(tmp_path, kind, names):
    path = tmp_path / f"code.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(path, "w") as z:
            for n in names:
                z.writestr("proj-main/" + n, "x")
    else:
        with tarfile.open(path, "w:gz") as t:
            for n in names:
                info = tarfile.TarInfo("proj-main/" + n)
                info.size = 1
                t.addfile(info, io.BytesIO(b"x"))
    return path


def files_in(dest):
    return sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())


@pytest.mark.parametrize("kind", ["zip", "tgz"])
def test_agent_files_are_left_out_and_reported(tmp_path, kind):
    dest = tmp_path / "src"
    rep = extract(make(tmp_path, kind, BAD + GOOD), dest, strip_root=True, skip=is_agent_file)
    assert files_in(dest) == sorted(GOOD)
    assert rep.skipped == sorted(BAD) and rep.files == len(GOOD)
    assert not (dest / ".opencode").exists() and not (dest / "a").exists()


def test_without_the_filter_nothing_changes(tmp_path):
    rep = extract(make(tmp_path, "zip", ["AGENTS.md"]), tmp_path / "src")
    assert rep.files == 1 and rep.skipped == []


def test_a_skipped_name_is_still_checked(tmp_path):
    with pytest.raises(ExtractError):
        extract(make(tmp_path, "tgz", [".opencode/../../evil"]), tmp_path / "src", skip=is_agent_file)
    assert not (tmp_path / "src").exists()
