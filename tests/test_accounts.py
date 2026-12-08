# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The users file: compatible with 1.2.x in both directions, roles, and the console tool."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app import accounts
from app.auth import Auth, hash_password

ROOT = Path(__file__).resolve().parent.parent
PW = "a-long-password-1"
H = hash_password(PW)


def write(path, data, mode=0o600):
    path.write_text(json.dumps(data))
    path.chmod(mode)
    return path


def run(path, *args, stdin="", admins=None):
    env = {k: v for k, v in os.environ.items() if k != "CODECOME_ADMINS"}
    env["CODECOME_USERS"] = str(path)
    if admins is not None:
        env["CODECOME_ADMINS"] = admins
    return subprocess.run([sys.executable, str(ROOT / "tools" / "adduser.py"), *args], input=stdin,
                          capture_output=True, text=True, env=env)


def test_a_1_2_file_reads_as_it_is(tmp_path):
    s = accounts.parse(accounts.read_raw(write(tmp_path / "users.json", {"ana": H, "luis": H})))
    assert sorted(s.users) == ["ana", "luis"] and not s.managed and not s.malformed
    assert s.totp("ana") is None


def test_the_block_is_not_a_user_and_orphans_are_ignored():
    s = accounts.parse({"ana": H, "#accounts": {"admins_managed": True, "users": {
        "ana": {"admin": True}, "gone": {"admin": True}}}})
    assert list(s.users) == ["ana"] and list(s.meta) == ["ana"]


@pytest.mark.parametrize("block", ["x", {"users": []}, {"users": {"ana": 3}}, {"admins_managed": "yes"}])
def test_a_damaged_block_still_lets_people_in(block):
    s = accounts.parse({"ana": H, "#accounts": block})
    assert s.users == {"ana": H} and s.malformed and not s.managed
    with pytest.raises(accounts.Refused):
        accounts.manage_roles({"ana": H, "#accounts": block}, set())


def test_update_keeps_unknown_keys_and_writes_private(tmp_path):
    path = write(tmp_path / "users.json", {"ana": H, "#accounts": {"users": {"ana": {"webauthn": [1]}}}})
    accounts.update(path, lambda raw: accounts.set_password(raw, "ana", hash_password("another-password")))
    accounts.update(path, lambda raw: accounts.reset_mfa(raw, "ana"))
    assert json.loads(path.read_text())["#accounts"]["users"]["ana"] == {"webauthn": [1]}
    assert path.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob("*.tmp"))


def test_a_refused_change_writes_nothing(tmp_path):
    path = write(tmp_path / "users.json", {"ana": H})
    before = path.read_bytes()
    with pytest.raises(accounts.Refused):
        accounts.update(path, lambda raw: accounts.delete_user(raw, "ana", set()))
    assert path.read_bytes() == before


def test_concurrent_changes_are_not_lost(tmp_path):
    path = write(tmp_path / "users.json", {"ana": H})
    threads = [threading.Thread(target=accounts.update, args=(path, lambda raw, i=i: raw.update({f"u{i}": H})))
               for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(accounts.parse(accounts.read_raw(path)).users) == 21


def test_a_file_others_can_write_is_not_trusted(tmp_path, monkeypatch):
    path = write(tmp_path / "users.json", {"ana": H}, 0o620)
    with pytest.raises(accounts.Untrusted):
        accounts.read_raw(path)
    path.chmod(0o600)
    uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: uid + 1)
    with pytest.raises(accounts.Untrusted):
        accounts.read_raw(path)


def test_a_symlink_is_not_followed(tmp_path):
    write(tmp_path / "real.json", {"ana": H})
    (tmp_path / "users.json").symlink_to(tmp_path / "real.json")
    with pytest.raises(OSError):
        accounts.read_raw(tmp_path / "users.json")


def test_a_planted_file_does_not_replace_the_users(tmp_path, monkeypatch):
    monkeypatch.setenv("CODECOME_USERS", str(write(tmp_path / "users.json", {"ana": H})))
    a = Auth.from_env(tmp_path)
    write(tmp_path / "users.json", {"intruder": H, "x": "y"}, 0o666)
    assert not a.check_login("ip", "intruder", PW) and a.check_login("ip", "ana", PW)


@pytest.mark.parametrize("managed,unit,flag,expected", [
    (False, set(), False, True), (False, set(), True, True),
    (False, {"other"}, False, False), (False, {"other"}, True, False),
    (True, set(), False, False), (True, set(), True, True),
    (True, {"ana"}, False, True), (True, {"other"}, True, True)])
def test_who_is_admin(managed, unit, flag, expected):
    s = accounts.Store(users={"ana": H, "other": H}, meta={"ana": {"admin": flag}}, managed=managed)
    assert accounts.is_admin(s, "ana", unit) is expected


def test_managing_roles_changes_nobody():
    for unit in (set(), {"ana"}):
        raw = {"ana": H, "luis": H}
        before = accounts.admins(accounts.parse(raw), unit)
        accounts.manage_roles(raw, unit)
        assert accounts.admins(accounts.parse(raw), unit) == before


def test_a_new_user_does_not_inherit_everybody_is_admin():
    raw = {"ana": H}
    accounts.add_user(raw, "luis", H, False, set())
    assert accounts.admins(accounts.parse(raw), set()) == ["ana"]


def old_code(name):
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"v1.2.5:{name}"], capture_output=True, text=True)
    if r.returncode:
        pytest.skip("no v1.2.5 tag here")
    return r.stdout


def new_file():
    return {"ana": H, "#accounts": {"format": 1, "admins_managed": True, "users": {"ana": {
        "admin": True, "totp": {"secret": "A" * 32, "last_step": 1}, "recovery": ["0" * 64]}}}}


def test_1_2_5_still_signs_in_with_a_new_file(tmp_path):
    ns: dict = {"__name__": "old_auth"}
    exec(compile(old_code("app/auth.py"), "auth125", "exec"), ns)
    users = ns["load_users"](write(tmp_path / "users.json", new_file()))
    old = ns["Auth"](users, b"k" * 32)
    assert old.check_login("ip", "ana", PW)
    assert not old.check_login("ip2", "#accounts", PW)
    assert "scrypt$" not in json.dumps(new_file()["#accounts"])


def test_the_tool_keeps_role_and_mfa_when_changing_a_password(tmp_path):
    path = write(tmp_path / "users.json", new_file())
    r = run(path, "--password-stdin", "ana", stdin="another-long-password\n")
    assert r.returncode == 0, r.stderr
    data = json.loads(path.read_text())
    assert data["ana"] != H and data["#accounts"] == new_file()["#accounts"]


def test_the_tool_lists_without_secrets_and_resets_mfa(tmp_path):
    path = write(tmp_path / "users.json", new_file())
    r = run(path, "--list")
    assert r.stdout == "ana\tadmin (file)\tMFA\n"
    assert run(path, "--reset-mfa", "ana").returncode == 0
    assert run(path, "--list").stdout == "ana\tadmin (file)\t-\n"
    assert run(path, "--reset-mfa", "nobody").returncode != 0


def test_the_tool_creates_the_first_admin(tmp_path):
    path = tmp_path / "users.json"
    r = run(path, "--admin", "--password-stdin", "root1", stdin=PW + "\n")
    assert r.returncode == 0, r.stderr
    assert run(path, "--list").stdout == "root1\tadmin (file)\t-\n"


def test_the_tool_needs_the_unit_list_before_changing_roles(tmp_path):
    path = write(tmp_path / "users.json", {"ana": H, "luis": H})
    assert "CODECOME_ADMINS" in run(path, "--admin", "luis").stderr
    assert run(path, "--admin", "luis", admins="ana").returncode == 0
    assert run(path, "--list", admins="ana").stdout == "ana\tadmin (unit)\t-\nluis\tadmin (file)\t-\n"
    assert "service" in run(path, "--no-admin", "ana", admins="ana").stderr
    assert run(path, "--no-admin", "luis", admins="ana").returncode == 0
    assert "luis\tuser" in run(path, "--list", admins="ana").stdout


def test_the_tool_never_leaves_zero_admins(tmp_path):
    path = write(tmp_path / "users.json", {"ana": H})
    r = run(path, "--no-admin", "ana", admins="")
    assert r.returncode != 0 and "no administrator" in r.stderr
    assert json.loads(path.read_text()) == {"ana": H}


@pytest.mark.parametrize("args", [(), ("bad name",), ("#accounts",), ("--list", "ana"), ("--other", "ana"),
                                  ("--admin", "--no-admin", "ana")])
def test_the_tool_refuses_bad_arguments(tmp_path, args):
    assert run(tmp_path / "users.json", *args).returncode != 0
