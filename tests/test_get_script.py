# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""get.sh, with GitHub and root faked: what it downloads, what it hands to install.sh, and that a
cut download does nothing."""
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "get.sh").read_text()


@pytest.fixture
def fake(tmp_path):
    """A PATH with a fake `id` (root) and `curl` (serves a tiny release, logs the URLs)."""
    src = tmp_path / "pkg" / "codecome-web-9.8.7"
    src.mkdir(parents=True)
    (src / "install.sh").write_text('echo "installer ran with: $*"\n')
    with tarfile.open(tmp_path / "rel.tar.gz", "w:gz") as tf:
        tf.add(src, arcname=src.name)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "id").write_text("#!/bin/sh\necho ${FAKE_UID:-0}\n")
    (bin_ / "curl").write_text(f'''#!/bin/bash
out=""; url=""
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; https://*) url=$1;; esac; shift; done
echo "$url" >> "{tmp_path}/urls"
case $url in
  */releases/latest) printf '{{\\n  "tag_name": "%s",\\n  "body": "x"\\n}}\\n' "${{FAKE_TAG:-v9.8.7}}" ;;
  */archive/*) cp "{tmp_path}/rel.tar.gz" "$out" ;;
  *) exit 22 ;;
esac
''')
    for f in bin_.iterdir():
        f.chmod(0o755)

    def run(*args, script=SCRIPT, **env):
        return subprocess.run(["bash", "-s", "--", *args], input=script, capture_output=True, text=True,
                              start_new_session=True,  # no controlling terminal
                              env={"PATH": f"{bin_}:{os.environ['PATH']}", **env})

    run.urls = lambda: (tmp_path / "urls").read_text().split() if (tmp_path / "urls").exists() else []
    return run


def test_installs_the_latest_release_and_passes_options_on(fake):
    r = fake("--yes", "--admin", "ana")
    assert r.returncode == 0, r.stderr
    assert "installer ran with: --yes --admin ana" in r.stdout
    assert fake.urls() == ["https://api.github.com/repos/jesusdml/codecome-web/releases/latest",
                           "https://github.com/jesusdml/codecome-web/archive/refs/tags/v9.8.7.tar.gz"]


def test_a_chosen_tag_skips_the_question(fake):
    r = fake("--tag", "v1.2.3")
    assert r.returncode == 0, r.stderr
    assert fake.urls() == ["https://github.com/jesusdml/codecome-web/archive/refs/tags/v1.2.3.tar.gz"]


@pytest.mark.parametrize("tag", ["main", "v1.2.3/../../x", "v1.2.3; echo no", ""])
def test_refuses_what_is_not_a_release_name(fake, tag):
    r = fake(FAKE_TAG=tag or " ")
    assert r.returncode != 0 and "installer ran" not in r.stdout
    assert not any("archive" in u for u in fake.urls())


def test_needs_root(fake):
    r = fake(FAKE_UID="1000")
    assert r.returncode != 0 and "root" in r.stderr and fake.urls() == []


def test_a_download_cut_short_runs_nothing(fake):
    for cut in (len(SCRIPT) // 3, len(SCRIPT) // 2, SCRIPT.rindex('main "$@"')):
        fake(script=SCRIPT[:cut])
        assert fake.urls() == []
