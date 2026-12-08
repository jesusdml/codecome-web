# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Asked of a running server, not of the functions: revoked sessions are refused."""
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PW, NEW = "a-long-password-1", "a-brand-new-password"


def tool(env, *args, password):
    subprocess.run([sys.executable, str(ROOT / "tools" / "adduser.py"), "--password-stdin", *args],
                   input=password + "\n", text=True, env=env, check=True, capture_output=True)


@contextmanager
def server(env, port):
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                          "--port", str(port)], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(200):
            try:
                httpx.get(url + "/api/health", timeout=1, trust_env=False)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        yield url
    finally:
        p.terminate()
        p.wait(10)


def test_a_running_server_refuses_revoked_sessions(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CODECOME_DATA": str(tmp_path / "data"), "CODECOME_ROOT": str(tmp_path / "workspace"),
           "CODECOME_USERS": str(tmp_path / "data" / "users.json"), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("CODECOME_COOKIE_SECURE", None)
    tool(env, "ana", password=PW)

    def sign_in(url, password=PW):
        r = httpx.post(url + "/api/login", json={"username": "ana", "password": password}, trust_env=False)
        assert r.status_code == 200, r.text
        return {"cc_session": r.cookies["cc_session"]}

    def me(url, cookie):
        header = "; ".join(f"{k}={v}" for k, v in cookie.items())
        return httpx.get(url + "/api/me", headers={"cookie": header}, trust_env=False).status_code

    with server(env, port) as url:
        copy = sign_in(url)
        assert me(url, copy) == 200
        httpx.post(url + "/api/logout", headers={"cookie": f"cc_session={copy['cc_session']}"}, trust_env=False)
        assert me(url, copy) == 401  # signing out ends it for whoever holds a copy
        other = sign_in(url)
        tool(env, "ana", password=NEW)  # the console, with the web running
        assert me(url, other) == 401
        last = sign_in(url, NEW)
    with server(env, port) as url:
        assert me(url, last) == 401  # a restart closes every session
        assert me(url, sign_in(url, NEW)) == 200
