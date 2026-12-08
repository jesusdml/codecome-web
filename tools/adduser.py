#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Users from the console: create, change a password, and rescue an account.

Usage:  adduser.py NAME                    create NAME or change its password (asks twice, no echo)
        adduser.py --password-stdin NAME   the same, one line on stdin (installers)
        adduser.py --admin NAME            make NAME an administrator (creates it if missing)
        adduser.py --no-admin NAME         take the administrator role away
        adduser.py --reset-mfa NAME        lost phone: NAME signs in with the password alone again
        adduser.py --list                  names, roles and MFA (never hashes or secrets)

The users file is $CODECOME_USERS (default data/users.json). Run it as the web service's user.
CODECOME_ADMINS is the list of codecome-web.service: role changes need it, so that nobody's
role changes by accident.
"""
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import accounts  # noqa: E402
from app.auth import hash_password  # noqa: E402

USAGE = ("usage: adduser.py [--password-stdin] [--admin|--no-admin] NAME   (letters, digits, _ . -)\n"
         "       adduser.py --reset-mfa NAME\n"
         "       adduser.py --list")
FLAGS = {"--password-stdin", "--admin", "--no-admin", "--reset-mfa", "--list"}
REFUSALS = {"last_admin": "that would leave no administrator.",
            "admin_pinned": "that user is an administrator by codecome-web.service (CODECOME_ADMINS).",
            "user_not_found": "there is no such user.",
            "users_file_malformed": 'the "#accounts" block of the users file is damaged.'}


def ask_password(from_stdin: bool) -> str:
    if from_stdin:  # a script is feeding it: no second chance, fail loudly
        pw = sys.stdin.readline().rstrip("\n")
        problem = accounts.password_problem(pw)
        if problem:
            sys.exit(f"At least {accounts.PASSWORD_MIN} characters, no control characters.")
        return pw
    try:  # a person is typing: ask again instead of aborting (and with it, the installer)
        while True:
            pw = getpass.getpass("Password: ")
            if accounts.password_problem(pw):
                print(f"At least {accounts.PASSWORD_MIN} characters. Try again (Ctrl+C to cancel).",
                      file=sys.stderr)
            elif pw != getpass.getpass("Repeat it: "):
                print("They do not match. Try again.", file=sys.stderr)
            else:
                return pw
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled: no user was saved.")


def main() -> None:
    args = sys.argv[1:]
    flags = {a for a in args if a.startswith("--")}
    names = [a for a in args if not a.startswith("--")]
    listing = "--list" in flags
    if (flags - FLAGS or len(names) != (0 if listing else 1)
            or {"--admin", "--no-admin"} <= flags or (listing and flags != {"--list"})
            or ("--reset-mfa" in flags and flags != {"--reset-mfa"})
            or (names and not accounts.name_ok(names[0]))):
        sys.exit(USAGE)

    base = Path(__file__).resolve().parent.parent
    path = Path(os.environ.get("CODECOME_USERS", base / "data" / "users.json"))
    unit_env = os.environ.get("CODECOME_ADMINS")
    unit = {u.strip() for u in (unit_env or "").split(",") if u.strip()}
    # Root writing into the web user's data would leave a file the web cannot read.
    owner = next(p for p in (path, *path.resolve().parents) if p.exists()).stat().st_uid
    if os.geteuid() == 0 and owner != 0:
        sys.exit("Do not run this as root: the web could not read the file. Use the web service's user:\n"
                 f"  sudo -u codecomeweb env CODECOME_USERS={path} {sys.executable} {Path(__file__).resolve()} ...")
    try:
        store = accounts.parse(accounts.read_raw(path))
    except (accounts.Untrusted, ValueError) as e:
        sys.exit(f"Cannot use the users file: {e}")

    if listing:
        for name in sorted(store.users):
            source = accounts.admin_source(store, name, unit)
            role = f"admin ({source})" if source else "user"
            print(f"{name}\t{role}\t{'MFA' if store.totp(name) else '-'}")
        if store.malformed:
            print('warning: the "#accounts" block is damaged: no roles from the file, no MFA', file=sys.stderr)
        return

    name = names[0]
    exists = name in store.users
    role = "--admin" in flags or "--no-admin" in flags
    others = [n for n in store.users if n != name]
    if role and unit_env is None and not store.managed and others:
        sys.exit("Set CODECOME_ADMINS to the value in codecome-web.service (empty if it has none), "
                 "so that the other users keep their role.")
    if "--reset-mfa" in flags:
        password = None
    elif role and exists and "--password-stdin" not in flags:
        password = None  # only the role changes
    elif "--no-admin" in flags and not exists:
        sys.exit("There is no such user.")
    else:
        password = ask_password("--password-stdin" in flags)
    hashed = hash_password(password) if password else None

    def change(raw: dict) -> None:
        if "--reset-mfa" in flags:
            accounts.reset_mfa(raw, name)
            return
        there = name in accounts.parse(raw).users
        if role and not there:
            accounts.add_user(raw, name, hashed, "--admin" in flags, unit)
            return
        if hashed:
            raw[name] = hashed  # role and MFA are kept
        if role:
            wanted = "--admin" in flags
            if name in unit:
                if not wanted:
                    raise accounts.Refused("admin_pinned")
                accounts.manage_roles(raw, unit)
            else:
                accounts.set_admin(raw, name, wanted, unit)

    try:
        accounts.update(path, change)
    except accounts.Refused as e:
        sys.exit(f"Refused: {REFUSALS.get(e.code, e.code)}")
    except (accounts.Untrusted, ValueError) as e:
        sys.exit(f"Cannot use the users file: {e}")
    if "--reset-mfa" in flags:
        print(f"MFA removed for {name} in {path}")
    else:
        print(f"User {name} saved in {path}")


if __name__ == "__main__":
    main()
