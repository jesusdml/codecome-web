# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""tools/adduser.py: a person who mistypes is asked again; a script gets an error."""
import getpass
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "adduser.py"
GOOD = "x" * 12


def run_typed(monkeypatch, users, answers):
    feed = iter(answers)

    def fake_getpass(prompt=""):
        a = next(feed)
        if isinstance(a, BaseException):
            raise a
        return a

    monkeypatch.setenv("CODECOME_USERS", str(users))
    monkeypatch.setattr(getpass, "getpass", fake_getpass)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "ana"])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    assert next(feed, None) is None  # every answer was asked for


def test_short_or_mismatched_password_is_asked_again(tmp_path, monkeypatch, capsys):
    users = tmp_path / "users.json"
    run_typed(monkeypatch, users, ["short", "", GOOD, "y" * 12, GOOD, GOOD])
    assert list(json.loads(users.read_text())) == ["ana"]
    err = capsys.readouterr().err
    assert err.count("At least 12 characters") == 2
    assert "do not match" in err


@pytest.mark.parametrize("stop", [KeyboardInterrupt(), EOFError()])
def test_cancelling_saves_nothing(tmp_path, monkeypatch, stop):
    users = tmp_path / "users.json"
    with pytest.raises(SystemExit) as e:
        run_typed(monkeypatch, users, ["short", stop])
    assert "no user was saved" in str(e.value)
    assert not users.exists()


def test_stdin_mode_still_fails_at_once(tmp_path):
    users = tmp_path / "users.json"
    r = subprocess.run([sys.executable, str(SCRIPT), "--password-stdin", "ana"], input="short\n",
                       capture_output=True, text=True, env={"CODECOME_USERS": str(users)})
    assert r.returncode != 0 and "At least 12" in r.stderr
    assert not users.exists()
