#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Starts opencode the way CodeCome does and creates one session, so the first audit does not have to.

Seen for real (2026-12-04, clean Debian): on its first start in CodeCome's folder opencode spends
well over a minute fetching CodeCome's plugins before it can create a session; CodeCome gives up
after about 50 s, kills it and retries, so the download never finishes. Run here once, with no such
limit, as the worker and with its environment. No model is called and the session is deleted.
Only one runs at a time (a lock in HOME); the worker waits for it too (app/warmup_lock.py).

Usage:  opencode_warmup.py CODECOME_DIR [--timeout SECONDS]
Prints "@ stage" lines while it works, then the result. Exit: 0 ready, 2 ready but still too slow for CodeCome, 1 it does not work.
"""
import argparse
import base64
import fcntl
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

TOO_SLOW_S = 25  # a second start slower than this would hit CodeCome's own limit
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never through a proxy


class Failed(Exception):
    pass


def call(url: str, password: str, method: str = "GET", body: dict | None = None, timeout: float = 5.0):
    token = base64.b64encode(f"opencode:{password}".encode()).decode()
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Basic {token}", "Content-Type": "application/json"})
    with OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "null")


def kill(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(timeout=5)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


# What the worker writes for opencode (app/opencode_cfg.py effective_path; a test keeps both the same). This
# script runs isolated (-I) and cannot import the app, hence the copy.
EFFECTIVE = os.path.join(os.path.expanduser("~"), ".codecome-web", "opencode.json")


def opencode_env(password: str) -> dict:
    """The environment of the throw-away server: the worker's generated configuration if it is there and is
    ours, and nothing from the environment that could replace it."""
    env = {**os.environ, "OPENCODE_SERVER_PASSWORD": password}
    for k in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR"):
        env.pop(k, None)
    try:
        st = os.lstat(EFFECTIVE)
    except OSError:
        st = None
    if st and stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid():
        env["OPENCODE_CONFIG"] = EFFECTIVE
    else:
        print("@ no generated configuration yet: opencode starts with CodeCome's own", flush=True)
    return env


def one_session(root: str, timeout: float) -> float:
    """Start `opencode serve` in `root`, create and delete a session. Seconds it took."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    password = secrets.token_hex(16)
    base = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    deadline = started + timeout
    with tempfile.TemporaryFile("w+") as log:
        try:
            proc = subprocess.Popen(["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(port),
                                     "--log-level", "WARN"], cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True,
                                    env=opencode_env(password))
        except OSError as e:
            raise Failed(f"opencode could not be started: {e}") from None

        def why(what: str) -> Failed:
            log.seek(0)
            return Failed(f"{what}\n" + "".join(log.readlines()[-15:]).rstrip())

        try:
            while True:
                if proc.poll() is not None:
                    raise why(f"opencode stopped by itself (exit code {proc.returncode}).")
                try:
                    if call(f"{base}/global/health", password, timeout=2).get("healthy"):
                        break
                except (OSError, ValueError, AttributeError):
                    pass
                if time.monotonic() > deadline:
                    raise why(f"opencode did not answer in {timeout:.0f} s.")
                time.sleep(0.2)
            try:
                session = call(f"{base}/session", password, "POST", {"title": "install check"},
                               timeout=max(1.0, deadline - time.monotonic()))
                sid = session["id"]
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise why(f"opencode could not create a session ({type(e).__name__}).") from None
            took = time.monotonic() - started
            try:
                call(f"{base}/session/{sid}", password, "DELETE")
            except (OSError, ValueError):
                pass  # an empty session left behind does no harm
            return took
        finally:
            kill(proc)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--timeout", type=float, default=600)
    a = ap.parse_args()
    os.umask(0o002)  # like the worker unit: what lands in CodeCome's folder stays group-writable
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # so that opencode is stopped too
    lock = open(os.path.join(os.path.expanduser("~"), ".opencode-warmup.lock"), "a")  # held until we exit
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("@ waiting for the setup already running", flush=True)
        fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        print("@ first start", flush=True)
        first = one_session(a.root, a.timeout)
        print("@ second start", flush=True)
        again = one_session(a.root, a.timeout)
    except Failed as e:
        print(e)
        return 1
    if again > TOO_SLOW_S:
        print(f"opencode needs {again:.0f} s to start every time: CodeCome gives up before that. "
              "Check this machine's network access to the npm registry.")
        return 2
    print(f"ready: first start {first:.0f} s, then {again:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
