# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""A phase launched while opencode is still setting itself up waits for it (app/warmup_lock.py)."""
import fcntl
import threading
import time
from pathlib import Path

from app import warmup_lock
from tests.test_runner import setup


def hold(path: Path):
    f = open(path, "a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def test_busy_only_while_held(tmp_path):
    p = tmp_path / "lock"
    assert not warmup_lock.busy(p)  # never warmed up
    f = hold(p)
    assert warmup_lock.busy(p)
    f.close()
    assert not warmup_lock.busy(p)


def test_a_phase_waits_for_the_setup_and_says_so(tmp_path):
    f = hold(tmp_path / "lock")
    db, runner, jid, job = setup(tmp_path, "ok", warmup_path=tmp_path / "lock")
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    time.sleep(0.6)
    log = Path(job["log_path"])
    assert "first-time setup" in log.read_text() and "phase start" not in log.read_text()
    f.close()
    t.join(30)
    assert db.get(jid)["status"] == "done" and "phase start" in log.read_text()


def test_a_waiting_phase_can_be_stopped(tmp_path):
    f = hold(tmp_path / "lock")
    db, runner, jid, job = setup(tmp_path, "ok", warmup_path=tmp_path / "lock")
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    time.sleep(0.3)
    assert db.request_cancel(jid)
    t.join(10)
    f.close()
    assert db.get(jid)["status"] == "cancelled"
    assert "phase start" not in Path(job["log_path"]).read_text()
