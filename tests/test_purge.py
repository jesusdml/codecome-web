# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Emptying "for good" also removes the copies of the audited code outside the workspace."""
import sqlite3

from app import purge

MARK = "SECRET-AUDITED-LINE-9187"


def fake_opencode(base, root, other):
    base.mkdir(parents=True)
    c = sqlite3.connect(base / "opencode.db", isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
        CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT);
        CREATE TABLE part (id TEXT, session_id TEXT REFERENCES session(id) ON DELETE CASCADE, data TEXT);
        CREATE TABLE event_sequence (aggregate_id TEXT PRIMARY KEY);
        CREATE TABLE event (aggregate_id TEXT REFERENCES event_sequence(aggregate_id) ON DELETE CASCADE, data TEXT);
    """)
    for sid, folder, text in (("mine", str(root), MARK), ("theirs", str(other), "OTHER-PROJECT-KEPT")):
        c.execute("INSERT INTO session VALUES (?,?)", (sid, folder))
        c.execute("INSERT INTO part VALUES ('p',?,?)", (sid, text * 50 + f" see {base}/tool-output/tool_{sid}"))
        (base / "tool-output").mkdir(exist_ok=True)
        (base / "tool-output" / f"tool_{sid}").write_text(text)
        c.execute("INSERT INTO event_sequence VALUES (?)", (sid,))
        c.execute("INSERT INTO event VALUES (?,?)", (sid, text))
    c.close()
    for name, folder in (("a", root), ("b", other)):
        d = base / "snapshot" / "proj" / name
        d.mkdir(parents=True)
        (d / "config").write_text(f"[core]\n\tworktree = {folder}\n")


def holding(top, text):
    return [p for p in top.rglob("*") if p.is_file() and text.encode() in p.read_bytes()]


def test_only_this_checkouts_copies_are_removed(tmp_path):
    root, other, data, base = tmp_path / "CodeCome", tmp_path / "elsewhere", tmp_path / "data", tmp_path / "oc"
    (root / "tmp" / "sub").mkdir(parents=True)
    (root / "tmp" / ".gitkeep").touch()
    (root / "tmp" / "last-phase-1.jsonl").write_text(MARK)
    (root / "tmp" / "sub" / "x").write_text(MARK)
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "3.log").write_text(MARK)
    (data / "logs" / "9.log").write_text("another audit")
    fake_opencode(base, root, other)
    said = []
    purge.scratch(root, said.append)
    purge.opencode(root, said.append, base=base)
    purge.job_outputs(data, [3], said.append)
    assert [p.name for p in (root / "tmp").iterdir()] == [".gitkeep"]
    assert not holding(tmp_path, MARK)
    assert holding(base, "OTHER-PROJECT-KEPT")
    assert [p.name for p in (data / "logs").iterdir()] == ["9.log"]
    assert [p.name for p in (base / "snapshot" / "proj").iterdir()] == ["b"]
    assert [p.name for p in (base / "tool-output").iterdir()] == ["tool_theirs"]
    assert not any("warning" in s for s in said), said


def test_an_unknown_opencode_database_is_reported_not_fatal(tmp_path):
    base = tmp_path / "oc"
    base.mkdir()
    (base / "opencode.db").write_text("not a database")
    said = []
    purge.opencode(tmp_path, said.append, base=base)
    assert any("could not be deleted" in s for s in said)
