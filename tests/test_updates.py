# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The "check_update" job against a local stand-in for GitHub, and what the notes may carry."""
import json
from http.server import BaseHTTPRequestHandler

import pytest
from fastapi.testclient import TestClient

from app import main, updates
from app.auth import Auth, hash_password
from app.jobs import JobDB
from app.maintenance import make_handlers
from app.runner import Runner
from tests.test_api import PW
from tests.test_discovery_job import serve


def github(body: bytes, status: int = 200):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    return H


def check(tmp_path, monkeypatch, body, status=200):
    srv, base = serve(github(body, status))
    monkeypatch.setattr(updates, "LATEST_URL", base + "/latest")
    try:
        db = JobDB(tmp_path / "jobs.db")
        jid = db.enqueue_maintenance("check_update", "ana")
        Runner(db, tmp_path, maintenance=make_handlers(tmp_path, tmp_path, db=db)).run(db.claim_next(tmp_path / "logs"))
        return db, db.get(jid)
    finally:
        srv.shutdown(); srv.server_close()


def release(**over):
    return json.dumps({"tag_name": "v9.8.7", "published_at": "2026-12-09T10:00:00Z", "body": "## New\r\n\r\n- one", **over}).encode()


def test_keeps_the_latest_release_and_its_notes_as_a_safe_tree(tmp_path, monkeypatch):
    db, job = check(tmp_path, monkeypatch, release(body="## New\n\n<script>x()</script> [bad](javascript:x) [ok](https://example.org)"))
    assert job["status"] == "done"
    assert job["result"]["latest"] == "9.8.7" and job["result"]["published"] == "2026-12-09"
    tree = json.dumps(job["result"]["tree"])
    assert '"t": "h2"' in tree and "https://example.org" in tree
    assert '"t": "script"' not in tree and '"href": "javascript:' not in tree
    assert db.last_result("check_update")[0] == job["result"]


@pytest.mark.parametrize("body,status,code", [
    (b"not json", 200, "update_bad_response"),
    (release(tag_name="nightly"), 200, "update_bad_response"),
    (release(body=7), 200, "update_bad_response"),
    (b"{}", 404, "update_check_failed"),
    (b" " * (updates.MAX_BODY + 2), 200, "update_bad_response"),
])
def test_a_bad_answer_is_a_clean_failure(tmp_path, monkeypatch, body, status, code):
    db, job = check(tmp_path, monkeypatch, body, status)
    assert job["status"] == "failed" and code in json.dumps(job["error"])
    assert db.last_result("check_update") is None


@pytest.mark.parametrize("latest,installed,newer", [
    ("1.2.3", "1.2.2", True), ("1.10.0", "1.9.9", True), ("1.2.2", "1.2.2", False),
    ("1.2.1", "1.2.2", False), ("junk", "1.2.2", False),
])
def test_versions_compare_as_numbers(latest, installed, newer):
    assert updates.is_newer(latest, installed) is newer

def test_the_api_is_for_admins_and_forgets_the_notice_after_upgrading(monkeypatch, tmp_path):
    db = JobDB(tmp_path / "jobs.db")
    monkeypatch.setattr(main, "jobs", db)
    monkeypatch.setattr(main, "auth", Auth({"ana": hash_password(PW)}, b"k" * 32))
    monkeypatch.setattr(main, "LOG_DIR", tmp_path / "logs")
    cl = TestClient(main.app)
    assert cl.post("/api/login", json={"username": "ana", "password": PW}).status_code == 200
    assert cl.get("/api/settings/update").json()["latest"] is None  # nothing looked up by itself
    assert db.list_jobs(None) == []

    jid = cl.post("/api/settings/update/check", json={}).json()["id"]
    db.claim_next(tmp_path / "logs")
    db.set_result(jid, {"latest": "999.0.0", "published": "2026-12-09", "tree": [{"t": "p", "c": ["new"]}]})
    db.finish(jid, "done", exit_code=0)
    d = cl.get("/api/settings/update").json()
    assert d["newer"] is True and d["latest"] == "999.0.0" and d["tree"]

    monkeypatch.setattr(main, "__version__", "999.0.0")
    d = cl.get("/api/settings/update").json()
    assert d["newer"] is False and d["tree"] == []

    monkeypatch.setattr(main, "ADMINS", {"root"})
    assert cl.get("/api/settings/update").status_code == 403
    assert cl.post("/api/settings/update/check", json={}).status_code == 403
