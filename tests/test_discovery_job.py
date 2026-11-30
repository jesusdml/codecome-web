# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The "discover_models" maintenance job (app/maintenance.py make_discover_handler), end to end
through app.runner.Runner - a real local HTTP server stands in for the provider's own endpoint."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.jobs import JobDB
from app.maintenance import make_discover_handler
from app.providers import Providers
from app.runner import Runner


def serve(handler_cls):
    srv = HTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


class Models(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"data": [{"id": "llama3.1:8b"}, {"id": "qwen3:8b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def run_discover(tmp_path, provider_id, *, providers=None, api_keys=None):
    db = JobDB(tmp_path / "jobs.db")
    if providers is None:
        providers = Providers(tmp_path / "providers.json")
    jid = db.enqueue_maintenance("discover_models", "ana", params={"provider_id": provider_id})
    handlers = {"discover_models": make_discover_handler(api_keys or tmp_path / "api_keys.env", providers)}
    Runner(db, tmp_path, maintenance=handlers).run(db.claim_next(tmp_path / "logs"))
    return db.get(jid)


def test_discovers_a_local_providers_models(tmp_path):
    srv, base = serve(Models)
    try:
        providers = Providers(tmp_path / "providers.json")
        providers.write_provider("laptop", kind="local", label="Laptop", base_url=base + "/v1")
        job = run_discover(tmp_path, "laptop", providers=providers)
        assert job["status"] == "done"
        assert job["result"] == {"provider_id": "laptop",
                                 "models": [{"id": "llama3.1:8b", "label": "llama3.1:8b"},
                                            {"id": "qwen3:8b", "label": "qwen3:8b"}]}
    finally:
        srv.shutdown(); srv.server_close()


def test_discovers_anthropic_models_using_the_stored_key(tmp_path, monkeypatch):
    srv, base = serve(Models)
    try:
        import app.discovery as discovery
        monkeypatch.setattr(discovery, "ANTHROPIC_MODELS_URL", base + "/v1/models")
        providers = Providers(tmp_path / "providers.json")
        providers.write_provider("anthropic", kind="anthropic", label="Anthropic", base_url=None)
        keys_path = tmp_path / "api_keys.env"
        keys_path.write_text("CCW_ANTHROPIC_API_KEY=sk-ant-test\n")
        job = run_discover(tmp_path, "anthropic", providers=providers, api_keys=keys_path)
        assert job["status"] == "done" and len(job["result"]["models"]) == 2
    finally:
        srv.shutdown(); srv.server_close()


def test_anthropic_falls_back_to_the_plain_anthropic_api_key_env_var(tmp_path):
    srv, base = serve(Models)
    try:
        import app.discovery as discovery
        old = discovery.ANTHROPIC_MODELS_URL
        discovery.ANTHROPIC_MODELS_URL = base + "/v1/models"
        try:
            providers = Providers(tmp_path / "providers.json")
            providers.write_provider("anthropic", kind="anthropic", label="Anthropic", base_url=None)
            keys_path = tmp_path / "api_keys.env"
            keys_path.write_text("ANTHROPIC_API_KEY=sk-ant-system\n")  # no per-provider key, just the plain one
            job = run_discover(tmp_path, "anthropic", providers=providers, api_keys=keys_path)
            assert job["status"] == "done"
        finally:
            discovery.ANTHROPIC_MODELS_URL = old
    finally:
        srv.shutdown(); srv.server_close()


def test_anthropic_without_any_key_fails_cleanly(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("anthropic", kind="anthropic", label="Anthropic", base_url=None)
    job = run_discover(tmp_path, "anthropic", providers=providers)
    assert job["status"] == "failed" and job["error"]["code"] == "discover_key_required"


def test_local_provider_with_no_base_url_is_not_launchable(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url=None)
    job = run_discover(tmp_path, "laptop", providers=providers)
    assert job["status"] == "failed" and job["error"]["code"] == "provider_not_launchable"


def test_unknown_provider_fails_cleanly(tmp_path):
    job = run_discover(tmp_path, "nope")
    assert job["status"] == "failed" and job["error"]["code"] == "provider_not_found"


def test_mock_provider_is_not_launchable_for_discovery(tmp_path):
    job = run_discover(tmp_path, "mock")
    assert job["status"] == "failed" and job["error"]["code"] == "provider_not_launchable"
