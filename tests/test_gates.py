# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app import gates as gates_mod
from app import main
from app.auth import Auth, hash_password
from app.gates import (BLOCKING, EVIDENCE_TEMPLATE_MARKERS, NOTES_FOR_2, README_MAX, GateResult, GateRunner,
                       launch_reasons, workspace_extras)
from app.itemdb import ItemDB
from app.jobs import JobDB
from tests.conftest import complete_profiles
from tests.test_api import FIX, PW
from tests.test_audit import finding, phase1a, phase1b, phase1c, put


class Fake:
    """Injected gate: no subprocess."""
    def __init__(self, ok=True, detail=""):
        self.res, self.calls = GateResult(ok, detail), []

    def check(self, key, finding=None, max_age=None):
        self.calls.append((key, finding))
        return self.res


# ---------- the verdict (AR-03: computed here, nothing from CodeCome's tree runs) ----------

def gate(root, key, finding_id=None):
    return GateRunner(root, ttl=0).check(key, finding_id)


def write(root, rel, text="x"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_gate_1_needs_a_real_source_file(tmp_path):
    assert gate(tmp_path, "1").check == "src_no_files"
    write(tmp_path, "src/.gitkeep")
    (tmp_path / "src" / "empty").mkdir()
    assert gate(tmp_path, "1").check == "src_no_files"
    (tmp_path / "src" / "link").symlink_to("/etc/hostname")
    assert not gate(tmp_path, "1").ok
    write(tmp_path, "src/a/b/c.c")
    assert gate(tmp_path, "1").ok


def test_gate_1_does_not_follow_a_linked_src(tmp_path):
    write(tmp_path, "elsewhere/a.c")
    (tmp_path / "src").symlink_to(tmp_path / "elsewhere")
    assert not gate(tmp_path, "1").ok


def test_gate_2_needs_the_three_notes_as_plain_files(tmp_path):
    r = gate(tmp_path, "2")
    assert r.check == "notes_missing" and all(n in r.detail for n in NOTES_FOR_2)
    for n in NOTES_FOR_2[:2]:
        write(tmp_path, f"itemdb/notes/{n}")
    r = gate(tmp_path, "2")
    assert NOTES_FOR_2[2] in r.detail and NOTES_FOR_2[0] not in r.detail
    (tmp_path / "itemdb" / "notes" / NOTES_FOR_2[2]).symlink_to("/etc/hostname")
    assert not gate(tmp_path, "2").ok
    (tmp_path / "itemdb" / "notes" / NOTES_FOR_2[2]).unlink()
    write(tmp_path, f"itemdb/notes/{NOTES_FOR_2[2]}")
    assert gate(tmp_path, "2").ok


def test_gate_3_and_6(tmp_path):
    assert gate(tmp_path, "3").ok
    assert gate(tmp_path, "6").check == "no_findings"
    put(tmp_path, "itemdb/findings/REJECTED/CC-0001-x.md", "---\nid: CC-0001\n---\nbody\n")
    assert gate(tmp_path, "6").ok


def confirmed(root, header="validation:\n  status: CONFIRMED\n", status="CONFIRMED", name="CC-0001-x.md", fid="CC-0001"):
    write(root, f"itemdb/findings/{status}/{name}", f"---\nid: {fid}\n{header}---\nbody\n")


def test_gate_4_wants_the_finding_pending(tmp_path):
    assert gate(tmp_path, "4", "CC-0001").check == "finding_not_found"
    confirmed(tmp_path)
    assert gate(tmp_path, "4", "CC-0001").check == "finding_wrong_state"
    confirmed(tmp_path, status="PENDING", name="CC-0002-y.md", fid="CC-0002")
    assert gate(tmp_path, "4", "CC-0002").ok


def test_gate_5_wants_confirmation_and_real_evidence(tmp_path):
    confirmed(tmp_path, header="validation:\n  status: PENDING\n")
    assert gate(tmp_path, "5", "CC-0001").check == "validation_not_confirmed"
    confirmed(tmp_path, header="validation: yes\n")
    assert gate(tmp_path, "5", "CC-0001").check == "validation_not_confirmed"
    confirmed(tmp_path)
    assert gate(tmp_path, "5", "CC-0001").check == "no_evidence"
    for marker in EVIDENCE_TEMPLATE_MARKERS:
        write(tmp_path, "itemdb/evidence/CC-0001/README.md", f"# Evidence\n{marker}\n")
        assert gate(tmp_path, "5", "CC-0001").check == "no_evidence", marker
    write(tmp_path, "itemdb/evidence/CC-0001/sub/README.md")
    (tmp_path / "itemdb/evidence/CC-0001/link").symlink_to("/etc/hostname")
    assert not gate(tmp_path, "5", "CC-0001").ok
    write(tmp_path, "itemdb/evidence/CC-0001/sub/log.txt")
    assert gate(tmp_path, "5", "CC-0001").ok


def test_gate_5_readme_alone(tmp_path):
    confirmed(tmp_path)
    readme = write(tmp_path, "itemdb/evidence/CC-0001/README.md", "The request returned another user's row.\n")
    assert gate(tmp_path, "5", "CC-0001").ok
    readme.write_bytes(b"\xff\xfe\x00bad")
    assert not gate(tmp_path, "5", "CC-0001").ok
    readme.write_text("é" * README_MAX)  # the cap cuts a character in two: still text
    assert gate(tmp_path, "5", "CC-0001").ok
    readme.unlink()
    os.mkfifo(readme)  # must not hang
    assert not gate(tmp_path, "5", "CC-0001").ok


def test_gate_5_never_builds_a_path_from_the_header(tmp_path):
    confirmed(tmp_path, name="CC-0007-x.md", fid="../../outside")
    write(tmp_path, "outside/log.txt")
    assert gate(tmp_path, "5", "CC-0007").check == "no_evidence"
    write(tmp_path, "itemdb/evidence/CC-0007/log.txt")
    assert gate(tmp_path, "5", "CC-0007").ok


def test_walks_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(gates_mod, "WALK_MAX", 50)
    for i in range(60):
        (tmp_path / "src" / f"d{i}").mkdir(parents=True)
    r = gate(tmp_path, "1")
    assert r.check == "too_many_entries" and r.ok is False and r.error is None


def broken_itemdb(root):
    raise PermissionError(13, "no")


def test_what_cannot_be_read_closes_the_gate(tmp_path):
    r = GateRunner(tmp_path, ttl=0, itemdb_factory=broken_itemdb).check("6")
    assert r.ok is False and r.error == "failed_to_run"


def test_nothing_from_the_codecome_tree_runs(tmp_path, monkeypatch):
    """AR-03: whatever an agent plants under tools/, the web neither executes nor imports it."""
    mark = tmp_path / "ran"
    evil = f"open({str(mark)!r}, 'w').close()\n"
    for rel in ("tools/gate-check.py", "tools/json.py", "tools/phases/__init__.py", "tools/phases/gates.py"):
        write(tmp_path, rel, evil)

    def forbidden(*a, **k):
        raise AssertionError("the web started a process")
    for mod, name in ((subprocess, "Popen"), (os, "posix_spawn"), (os, "execv"), (os, "execve"), (os, "system")):
        monkeypatch.setattr(mod, name, forbidden)
    confirmed(tmp_path)
    for key in "123456":
        gate(tmp_path, key, "CC-0001" if key in "45" else None)
    assert not mark.exists()
    assert not [m for m in sys.modules.values() if str(getattr(m, "__file__", "") or "").startswith(str(tmp_path))]


def test_verdicts_are_cached_briefly(tmp_path):
    calls, now = [], [0.0]
    def factory(root):
        calls.append(root)
        return ItemDB(root)
    g = GateRunner(tmp_path, itemdb_factory=factory, ttl=2.0, clock=lambda: now[0])
    g.check("1"); g.check("1"); g.check("1", None)
    assert len(calls) == 1
    g.check("1", max_age=10.0)
    now[0] = 3.0
    g.check("1", max_age=10.0)
    assert len(calls) == 1
    g.check("1")
    assert len(calls) == 2
    g.check("4", "CC-0001")
    assert len(calls) == 3


# ---------- reasons ----------

def reasons(action, finding, root, jobs=(), itemdb=None, gates=None):
    return launch_reasons(action, finding, root=root, jobs=list(jobs), itemdb=itemdb or ItemDB(root),
                          gates=gates or Fake())


def test_phase1_goes_straight_to_the_gate(tmp_path):
    g = Fake(False, "[FAIL] src/ is empty")
    r = reasons("phase-1", None, tmp_path, gates=g)
    assert r == [{"code": "gate_failed", "params": {"phase": "1", "check": None, "detail": "[FAIL] src/ is empty"}}]
    assert reasons("phase-1", None, tmp_path, gates=Fake(True)) == []


def test_needs_phase_blocks_before_running_the_gate(tmp_path):
    phase1a(tmp_path)
    g = Fake()
    assert reasons("phase-2", None, tmp_path, gates=g) == [{"code": "needs_phase", "params": {"phase": "1c"}}]
    assert g.calls == []  # the structural reason already explains it
    phase1b(tmp_path); phase1c(tmp_path)
    assert reasons("phase-2", None, tmp_path, gates=g) == [] and g.calls == [("2", None)]


def test_gate_unavailable_fails_closed(tmp_path):
    r = reasons("phase-1", None, tmp_path, gates=GateRunner(tmp_path, itemdb_factory=broken_itemdb))
    assert r[0]["code"] == "gate_unavailable" and r[0]["params"]["reason"] == "failed_to_run"
    r = reasons("phase-1", None, tmp_path, gates=GateRunner(tmp_path))
    assert r[0]["params"]["check"] == "src_no_files"


def test_finding_reasons_and_job_active(tmp_path):
    finding(tmp_path, "PENDING", "CC-0001")
    finding(tmp_path, "CONFIRMED", "CC-0002")
    g = Fake()
    assert reasons("phase-4", "CC-0001", tmp_path, gates=g) == [] and g.calls == [("4", "CC-0001")]
    assert reasons("phase-4", "CC-0002", tmp_path, gates=g)[0] == {
        "code": "finding_wrong_state", "params": {"action": "phase-4", "needs": "PENDING"}}
    assert reasons("phase-5", "CC-0009", tmp_path, gates=g)[0]["code"] == "finding_not_found"
    busy = [{"id": 7, "action": "phase-4", "finding": "CC-0001", "status": "running"}]
    assert reasons("phase-4", "CC-0001", tmp_path, jobs=busy, gates=g)[0] == {"code": "job_active", "params": {"id": 7}}
    assert len(g.calls) == 1  # no more gate runs once something else explained the block


def test_no_phase_is_stacked_on_a_finding_with_an_active_job(tmp_path):
    # CodeCome promotes the finding to CONFIRMED before the phase-4 job ends: phase 5 must wait.
    finding(tmp_path, "CONFIRMED", "CC-0001")
    g = Fake()
    busy = [{"id": 16, "action": "phase-4", "finding": "CC-0001", "status": "running"}]
    r = reasons("phase-5", "CC-0001", tmp_path, jobs=busy, gates=g)
    assert r == [{"code": "finding_busy", "params": {"id": 16, "action": "phase-4"}}] and g.calls == []
    assert "finding_busy" in BLOCKING
    done = [dict(busy[0], status="done")]
    assert reasons("phase-5", "CC-0001", tmp_path, jobs=done, gates=g) == []


# ---------- API ----------

@pytest.fixture()
def api(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setattr(main, "CODECOME_ROOT", root)
    monkeypatch.setattr(main, "db", ItemDB(root))
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "jobs", JobDB(tmp_path / "jobs.db"))
    monkeypatch.setattr(main, "profiles", complete_profiles(tmp_path))
    c = TestClient(main.app)
    assert c.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    return c, root


def test_post_blocked_by_gate_returns_409_with_reasons_and_enqueues_nothing(api, monkeypatch):
    c, root = api
    monkeypatch.setattr(main, "gates", Fake(False, "[FAIL] no sources"))
    r = c.post("/api/jobs", json={"action": "phase-1"})
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["code"] == "launch_blocked"
    assert d["params"]["reasons"] == [{"code": "gate_failed", "params": {"phase": "1", "check": None, "detail": "[FAIL] no sources"}}]
    assert main.jobs.list_jobs(None) == []


def test_post_passes_when_the_gate_passes(api, monkeypatch):
    c, _ = api
    monkeypatch.setattr(main, "gates", Fake(True))
    assert c.post("/api/jobs", json={"action": "phase-1"}).status_code == 201


def test_post_needs_phase_blocks_in_both_directions(api, monkeypatch):
    c, root = api
    monkeypatch.setattr(main, "gates", Fake(True))
    r = c.post("/api/jobs", json={"action": "phase-2"})
    assert r.status_code == 409 and r.json()["detail"]["params"]["reasons"][0]["code"] == "needs_phase"
    phase1a(root); phase1b(root); phase1c(root)
    assert c.post("/api/jobs", json={"action": "phase-2"}).status_code == 201


def test_existing_errors_keep_their_codes(api, monkeypatch):
    c, root = api
    gates = Fake(False, "x")  # a failing gate must not mask these
    monkeypatch.setattr(main, "gates", gates)
    finding(root, "CONFIRMED", "CC-0002")
    assert c.post("/api/jobs", json={"action": "phase-4", "finding": "CC-1;ls"}).status_code == 400
    assert c.post("/api/jobs", json={"action": "rm -rf /"}).status_code == 400
    r = c.post("/api/jobs", json={"action": "phase-4", "finding": "CC-0002"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "finding_wrong_state"
    assert gates.calls == []
    monkeypatch.setattr(main, "gates", Fake(True))
    assert c.post("/api/jobs", json={"action": "phase-1"}).status_code == 201
    r = c.post("/api/jobs", json={"action": "phase-1"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_job"


def test_post_without_session_is_401(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "auth", Auth({"ana": "x"}, b"k" * 32))
    assert TestClient(main.app).post("/api/jobs", json={"action": "phase-1"}).status_code == 401


def test_workspace_extras_finds_leftover_source_folders(tmp_path):
    for n in ("src.old-project", "src-copy", "archive-mock-1", "itemdb.bak", "notes.orig"):
        (tmp_path / n).mkdir()
    assert workspace_extras(tmp_path) == ["archive-mock-1", "itemdb.bak", "notes.orig", "src-copy", "src.old-project"]


def test_workspace_extras_ignores_codecome_entries_and_symlinks(tmp_path):
    for n in ("src", "itemdb", "runs", "sandbox", "archive", "tools"):
        (tmp_path / n).mkdir()
    (tmp_path / "src.txt").write_text("a file, not a folder")
    (tmp_path / "src.link").symlink_to(tmp_path / "tools")
    assert workspace_extras(tmp_path) == []
    assert workspace_extras(tmp_path / "missing") == []
