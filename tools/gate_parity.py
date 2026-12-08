#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Compare the web's gate verdicts (app/gates.py) with CodeCome's own tools/gate-check.py.

For whoever updates CodeCome and sees check.sh say its gates changed:

    sudo -u <worker> PREFIX/.venv/bin/python PREFIX/tools/gate_parity.py /path/to/CodeCome

It RUNS CodeCome's code, so run it as the worker (the user that runs that code anyway): never as
root or as the web's user. Exit 0 = same verdicts; 1 = some differ (or it could not compare).
"""
from __future__ import annotations

import argparse
import os
import pwd
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WEB_USERS = ("codecomeweb",)


def web_users() -> tuple[str, ...]:
    try:
        for line in (HERE / ".install-manifest").read_text(encoding="utf-8").splitlines():
            if line.startswith("WEB_USER="):
                return (*WEB_USERS, line.split("=", 1)[1])
    except OSError:
        pass
    return WEB_USERS


def refuse() -> str | None:
    uid = os.geteuid()
    if uid == 0:
        return "do not run this as root"
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        return None
    return "do not run this as the web's user" if name in web_users() else None


def theirs(root: Path, python: str, cache: str, key: str, finding: str | None) -> bool:
    argv = [python, "-I", "-B", "-X", f"pycache_prefix={cache}", "tools/gate-check.py", key]
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ")}
    return subprocess.run(argv + ([finding] if finding else []), cwd=root, env=env, timeout=60,
                          stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--python", help="default: ROOT/.venv/bin/python3")
    a = ap.parse_args(argv)
    why = refuse()
    if why:
        print(f"gate_parity: {why}", file=sys.stderr)
        return 1
    sys.path.insert(0, str(HERE))
    from app.gates import verdict
    from app.itemdb import ItemDB

    root = Path(a.root).resolve()
    python = a.python or str(root / ".venv" / "bin" / "python3")
    db = ItemDB(root)
    cases: list[tuple[str, str | None]] = [("1", None), ("2", None), ("3", None), ("6", None)]
    for f in db.list_findings():
        if f.status in ("PENDING", "CONFIRMED"):
            cases += [("4", f.id), ("5", f.id)]
    differ = 0
    with tempfile.TemporaryDirectory() as cache:
        for key, finding in cases:
            cc = theirs(root, python, cache, key, finding)
            web = verdict(root, key, finding, db)
            mark = "" if cc == web.ok else "  DIFF"
            differ += bool(mark)
            print(f"{key} {finding or '-':8} codecome={'ok' if cc else 'fail'} web={'ok' if web.ok else web.check}{mark}")
    print(f"{len(cases)} compared, {differ} differ")
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
