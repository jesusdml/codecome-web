# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""End-to-end bench: the real web, worker, CodeCome and opencode against a fake model endpoint that
records which model and which key every request arrives with. Nothing is spent and nothing leaves
the machine.

Needs CODECOME_E2E=<a CodeCome checkout> and `opencode` in PATH. Run it with no network at all:

    CODECOME_E2E=/path/to/CodeCome unshare -rn sh -c \
        "ip link set lo up; .venv/bin/python -m pytest -q tests/test_e2e_models.py"

The only changes made to the copy of CodeCome: no `opencode-websearch` plugin (it would be fetched
from the internet), CodeQL switched off, a one-file target and a venv. The only change to the web's
configuration: opencode's built-in Anthropic provider is pointed at the fake endpoint.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parent.parent
ACTIVE = ("queued", "running")


class FakeModel(BaseHTTPRequestHandler):
    """Answers OpenAI-compatible and Anthropic requests with one short text."""

    def log_message(self, *_):
        pass

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _key(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        return auth.removeprefix("Bearer ") if auth else self.headers.get("x-api-key")

    def do_GET(self):
        self.server.seen.append({"path": self.path, "model": None, "key": self._key()})
        self._send(json.dumps({"data": [{"id": "fake-model"}]}).encode(), "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        model = body.get("model")
        ran_tool = any(m.get("role") == "tool" for m in body.get("messages", []) if isinstance(m, dict))
        self.server.seen.append({"path": self.path, "model": model, "key": self._key(), "tool_result": ran_tool,
                                 "body": raw.decode("utf-8", "replace")})
        time.sleep(self.server.delay)
        if self.server.refusal:
            status, error = self.server.refusal
            out = json.dumps({"type": "error", "error": error}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            return self.wfile.write(out)
        if self.server.command and body.get("tools") and not ran_tool and not self.path.endswith("/messages"):
            base = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model}
            call = {"index": 0, "id": "call_1", "type": "function", "function": {
                "name": "bash", "arguments": json.dumps({"command": self.server.command, "description": "look"})}}
            chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [call]}, "finish_reason": None}]},
                      {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]
            out = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
            return self._send(out.encode(), "text/event-stream")
        if self.path.endswith("/messages"):
            usage = {"input_tokens": 10, "output_tokens": 2}
            events = [
                ("message_start", {"message": {"id": "msg_1", "type": "message", "role": "assistant", "model": model,
                                               "content": [], "stop_reason": None, "usage": usage}}),
                ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "done"}}),
                ("content_block_stop", {"index": 0}),
                ("message_delta", {"delta": {"stop_reason": "end_turn"}, "usage": usage}),
                ("message_stop", {}),
            ]
            out = "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n" for n, d in events)
        else:
            base = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model}
            chunks = [
                {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "done"}, "finish_reason": None}]},
                {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": self.server.finish}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}},
            ]
            out = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self._send(out.encode(), "text/event-stream")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bench:
    def __init__(self, base: Path, codecome: Path, extra_env: dict | None = None):
        self.base = Path(base)
        self.root = self.base / "CodeCome"
        self.cfg = self.base / "config"
        self.data = self.base / "data"
        self.keys = self.base / "api_keys.env"
        self.procs: dict[str, subprocess.Popen] = {}
        self._prepare_codecome(Path(codecome))
        self.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        self.fake.seen = []
        self.fake.command = None  # a shell command the model asks opencode to run, once
        self.fake.finish = "stop"  # "content_filter": the provider blocks the answer
        self.fake.refusal = None  # (status, error object): the provider rejects every request
        self.fake.delay = 0.0  # raised by a test that needs a phase to stay running
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.fake_url = f"http://127.0.0.1:{self.fake.server_address[1]}/v1"
        # A different address for Anthropic: the web reuses any entry that already has a provider's URL.
        self.anthropic_url = f"http://127.0.0.1:{self.fake.server_address[1]}/anthropic/v1"
        self._prepare_config()
        (self.base / "archives").mkdir()  # the installer creates it
        self.port = _free_port()
        self.env = {**self._env(), **(extra_env or {})}
        self._start()

    # ---------- setup ----------
    def _prepare_codecome(self, source: Path) -> None:
        shutil.copytree(source, self.root, symlinks=True, ignore=shutil.ignore_patterns(".venv", "node_modules"))
        oc = self.root / "opencode.json"
        data = json.loads(oc.read_text())
        data["plugin"] = [p for p in data.get("plugin", []) if p.startswith("./")]
        oc.write_text(json.dumps(data, indent=2))
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--system-site-packages",
                        str(self.root / ".venv")], check=True)
        (self.root / ".tools" / "codeql").mkdir(parents=True, exist_ok=True)
        (self.root / ".tools" / "codeql" / ".disabled").touch()
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src" / "app.py").write_text("import os\nos.system(input())\n")

    def _prepare_config(self) -> None:
        """As the installer leaves it: the example files, untouched. What opencode reads is written by the
        worker (AR-02); the only manual entry is the bench's own: Anthropic's built-in provider pointed at the fake."""
        self.cfg.mkdir(parents=True)
        for name in ("providers", "profiles"):
            shutil.copy(REPO / "config" / f"{name}.example.json", self.cfg / f"{name}.json")
        local = self.cfg / "opencode.local.json"
        local.write_text(json.dumps({"provider": {"anthropic": {"options": {"baseURL": self.anthropic_url}}}}, indent=2))
        local.chmod(0o644)  # bench only

    def _env(self) -> dict:
        home = self.base / "home"
        home.mkdir()
        return {
            "PATH": os.environ["PATH"], "HOME": str(home), "LANG": "C.UTF-8",
            "CODECOME_ROOT": str(self.root), "CODECOME_DATA": str(self.data),
            "CODECOME_USERS": str(self.data / "users.json"),
            "CODECOME_PROVIDERS": str(self.cfg / "providers.json"),
            "CODECOME_PROFILES": str(self.cfg / "profiles.json"),
            "CODECOME_API_KEYS": str(self.keys),
            "CODECOME_ARCHIVES": str(self.base / "archives"),
            "CODECOME_COOKIE_SECURE": "0",
            "CODECOME_ALLOW_NO_SANDBOX": "1",
            "CODECOME_OPENCODE_LOCAL": str(self.cfg / "opencode.local.json"),
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_PURE": "1",  # no external plugins: their dependencies would be fetched
            "NO_PROXY": "127.0.0.1,localhost",
        }

    def _spawn(self, name: str, argv: list[str]) -> None:
        log = open(self.base / f"{name}.log", "ab")
        self.procs[name] = subprocess.Popen(argv, cwd=REPO, env=self.env, stdout=log, stderr=subprocess.STDOUT,
                                            start_new_session=True)

    def _start(self) -> None:
        password = secrets.token_urlsafe(18)
        subprocess.run([sys.executable, "tools/adduser.py", "--password-stdin", "bench"], cwd=REPO, env=self.env,
                       input=password + "\n", text=True, check=True, capture_output=True)
        self._spawn("web", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                            "--port", str(self.port)])
        self._spawn("worker", [sys.executable, "worker.py"])
        origin = f"http://127.0.0.1:{self.port}"
        self.http = httpx.Client(base_url=origin, headers={"Origin": origin}, timeout=20, trust_env=False)
        self.wait(lambda: self._up(), 30, "the web does not answer")
        r = self.http.post("/api/login", json={"username": "bench", "password": password})
        r.raise_for_status()

    def _up(self) -> bool:
        try:
            return self.http.get("/api/health").status_code == 200
        except httpx.HTTPError:
            return False

    def stop(self) -> None:
        for p in self.procs.values():
            try:
                os.killpg(p.pid, 15)
                p.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
        self.fake.shutdown()

    # ---------- driving ----------
    @staticmethod
    def wait(done, seconds: float, what: str):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            got = done()
            if got:
                return got
            time.sleep(0.25)
        raise AssertionError(what)

    def call(self, method: str, path: str, **json_body) -> httpx.Response:
        return self.http.request(method, "/api" + path, json=json_body or None)

    def ok(self, method: str, path: str, **json_body) -> dict:
        r = self.call(method, path, **json_body)
        assert r.status_code < 300, f"{method} {path}: {r.status_code} {r.text}"
        return r.json()

    def idle(self) -> None:
        self.wait(lambda: not [j for j in self.ok("GET", "/jobs")["jobs"] if j["status"] in ACTIVE], 120,
                  "jobs still active")

    def job(self, job_id: int) -> dict:
        return self.ok("GET", f"/jobs/{job_id}")["job"]

    def launch(self, profile: str | None = None, *, seconds: float = 90, **body) -> tuple[dict, list[dict]]:
        """Launch phase 1 and stop it as soon as the model has been asked. Returns (job, requests)."""
        self.idle()
        before = len(self.fake.seen)
        job_id = self.ok("POST", "/jobs", action="phase-1", profile=profile, **body)["id"]

        def asked_or_over():
            return [s for s in self.fake.seen[before:] if s["model"]] or self.job(job_id)["status"] not in ACTIVE

        try:
            self.wait(asked_or_over, seconds, "no request reached the fake model and the job did not end")
        finally:
            self._stop_job(job_id)
        return self.job(job_id), [s for s in self.fake.seen[before:] if s["model"]]

    def _stop_job(self, job_id: int) -> None:
        if self.job(job_id)["status"] in ACTIVE:
            names = json.loads((REPO / "app" / "locales" / "en.json").read_text(encoding="utf-8"))
            day = names[f"day.{datetime.now().isoweekday() % 7}"]  # the server's own confirmation question
            self.call("POST", f"/jobs/{job_id}/cancel", challenge=day)
        try:
            self.wait(lambda: self.job(job_id)["status"] not in ACTIVE, 40, f"job {job_id} would not end")
        except AssertionError:
            pass  # the test that follows sees it still running

    def log_of(self, job: dict) -> str:
        p = job.get("log_path")
        return Path(p).read_text(errors="replace") if p and Path(p).exists() else ""
