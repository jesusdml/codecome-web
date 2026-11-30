# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""app/discovery.py: model listing against a Provider's own endpoint. Uses a real local HTTP
server (loopback only) instead of mocking urllib, so the actual wire format is exercised."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.discovery import DiscoveryError, list_anthropic_models, list_local_models


def serve(handler_cls):
    srv = HTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def stop(srv):
    srv.shutdown()
    srv.server_close()


def test_lists_local_openai_compatible_models():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/models"
            body = json.dumps({"data": [{"id": "llama3.1:8b"}, {"id": "qwen3:8b"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv, base = serve(H)
    try:
        models = list_local_models(base + "/v1")
        assert models == [{"id": "llama3.1:8b", "label": "llama3.1:8b"}, {"id": "qwen3:8b", "label": "qwen3:8b"}]
    finally:
        stop(srv)


def test_lists_anthropic_models_with_display_name():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.headers.get("Authorization") == "Bearer sk-ant-test"
            assert self.headers.get("x-api-key") == "sk-ant-test" and self.headers.get("anthropic-version")
            body = json.dumps({"data": [{"id": "claude-sonnet-5-5", "display_name": "Sonnet 5.5"}],
                               "has_more": False}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    from app import discovery
    srv, base = serve(H)
    old = discovery.ANTHROPIC_MODELS_URL
    discovery.ANTHROPIC_MODELS_URL = base + "/v1/models?limit=1000"
    try:
        models = list_anthropic_models("sk-ant-test")
        assert models == [{"id": "claude-sonnet-5-5", "label": "Sonnet 5.5"}]
    finally:
        discovery.ANTHROPIC_MODELS_URL = old
        stop(srv)


def test_unauthorized_is_a_clean_error():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(401)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv, base = serve(H)
    try:
        with pytest.raises(DiscoveryError) as e:
            list_local_models(base + "/v1")
        assert e.value.code == "discover_unauthorized"
    finally:
        stop(srv)


def test_unreachable_endpoint_is_a_clean_error():
    with pytest.raises(DiscoveryError) as e:
        list_local_models("http://127.0.0.1:1")
    assert e.value.code == "discover_unreachable"


def test_malformed_response_is_a_clean_error():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"not json"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv, base = serve(H)
    try:
        with pytest.raises(DiscoveryError) as e:
            list_local_models(base + "/v1")
        assert e.value.code == "discover_bad_response"
    finally:
        stop(srv)


def test_oversized_response_is_refused():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"data": [{"id": "x" * (3 * 1024 * 1024)}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv, base = serve(H)
    try:
        with pytest.raises(DiscoveryError) as e:
            list_local_models(base + "/v1")
        assert e.value.code == "discover_response_too_large"
    finally:
        stop(srv)
