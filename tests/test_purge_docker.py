# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""What archive and reset remove from Docker: only the sandbox of this checkout."""
import io
import json
import os
import time
import tarfile

import pytest

from app import purge


class FakeDocker:
    """`images`: sandbox-service image -> its compose project. The container of this checkout mounts
    its own volume and an external one, and runs a built image and a pulled one."""

    def __init__(self, root, fail=(), containers=True, images=None, project="demo"):
        self.calls, self.fail, self.project = [], fail, project
        self.images = {"sha256:aaa": project} if images is None else images
        self.ps = ((f"ours\t{root}/sandbox\t{project}\n" if containers else "")
                   + "other\t/srv/open-webui\topen-webui\n"
                   + f"twin\t{root}-other/sandbox\ttwin\n"
                   + "plain\t\t\n")

    def __call__(self, args, data=None):
        self.calls.append(args)
        if args[0] == "ps":
            return self.ps
        if args[0] == "inspect":
            if "Mounts" in args[2]:
                return f"{self.project}_db\nshared_data\n"
            return "sha256:aaa\n"
        if args[:2] == ["image", "ls"]:
            return "".join(i + "\n" for i in self.images)
        if args[:2] == ["image", "inspect"]:
            return self.images.get(args[-1], "") + "\n"
        if args[:2] == ["volume", "inspect"]:
            return (self.project if args[-1] == f"{self.project}_db" else "somebody-else") + "\n"
        if args[:2] == ["volume", "ls"]:
            if args[-1].endswith("=codecome-sandbox") and "codecome-sandbox" not in self.images.values():
                return ""  # nothing under CodeCome's default name here
            return args[-1].rsplit("=", 1)[1] + "_db\n"
        if args[:2] == ["network", "ls"]:
            return args[-1].rsplit("=", 1)[1] + "_default\n"
        return None if args[-1] in self.fail else ""

    def removals(self):
        return [a for a in self.calls if a[0] == "rm" or a[:2] in (["volume", "rm"], ["image", "rm"], ["network", "rm"])]


@pytest.fixture()
def run(tmp_path, monkeypatch):
    def go(what=None, **kw):
        root = tmp_path / "CodeCome"
        root.mkdir(exist_ok=True)
        fake, out = FakeDocker(root, **kw), []
        monkeypatch.setattr(purge.shutil, "which", lambda name: "/usr/bin/docker")
        monkeypatch.setattr(purge, "_run_docker", fake)
        (what or purge.docker)(root, out.append)
        return fake, out
    return go


def test_only_the_sandbox_of_this_checkout_goes(run):
    fake, out = run()
    assert fake.removals() == [["rm", "-f", "-v", "ours"], ["volume", "rm", "demo_db"],
                               ["image", "rm", "sha256:aaa"], ["network", "rm", "demo_default"]]
    assert out == ["sandbox in Docker removed: 1 containers, 1 volumes, 1 images, 1 networks"]


def test_taken_down_a_name_is_no_proof_the_volumes_are_the_sandboxs(run):
    # an audit called like a stack of the owner's that happens to be down: its data stays
    fake, out = run(containers=False, images={"sha256:ccc": "immich"})
    assert fake.removals() == [["image", "rm", "sha256:ccc"]]
    assert "volumes immich_db" in out[-1]


def test_taken_down_codecomes_default_project_is_ours(run):
    fake, _ = run(containers=False, images={"sha256:aaa": "codecome-sandbox"})
    assert fake.removals() == [["volume", "rm", "codecome-sandbox_db"], ["image", "rm", "sha256:aaa"],
                               ["network", "rm", "codecome-sandbox_default"]]


def test_a_name_somebody_else_is_using_only_loses_our_containers(run):
    fake, out = run(project="open-webui")
    assert fake.removals() == [["rm", "-f", "-v", "ours"]]
    assert "also runs from elsewhere" in out[-1]


def test_stop_only_stops_and_only_ours(run):
    fake, _ = run(what=purge.stop)
    assert [a for a in fake.calls if a[0] != "ps"] == [["stop", "-t", "5", "ours"]]


def test_what_cannot_be_removed_is_said(run):
    _, out = run(fail=("sha256:aaa",))
    assert out[-1] == "warning: 1 Docker objects of the sandbox could not be removed"


def test_a_silent_docker_is_a_warning_not_an_error(tmp_path, monkeypatch):
    out = []
    monkeypatch.setattr(purge.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(purge, "_run_docker", lambda args, data=None: None)
    purge.docker(tmp_path, out.append)
    assert len(out) == 1 and out[0].startswith("warning: Docker did not answer")


# ---------------- files the sandbox left as root ----------------

def reclaim(tmp_path, monkeypatch, *, root_files, answers, handed_back=True):
    root = tmp_path / "CodeCome"
    for d in ("src", "sandbox"):
        (root / d).mkdir(parents=True)
    calls, out = [], []

    def fake(args, data=None):
        calls.append(args)
        return answers.get(args[0])

    monkeypatch.setattr(purge, "_run_docker", fake)
    def has_root_files(dirs):  # after a `docker run` that did its job there are none left
        return root_files and not (handed_back and any(c[0] == "run" for c in calls))

    monkeypatch.setattr(purge, "_has_root_files", has_root_files)
    monkeypatch.setattr(purge.os, "geteuid", lambda: 999)
    purge.reclaim(root, out.append)
    return root, calls, out


def test_without_root_files_docker_is_not_asked(tmp_path, monkeypatch):
    _, calls, out = reclaim(tmp_path, monkeypatch, root_files=False, answers={})
    assert calls == [] and out == []


def test_root_files_are_handed_back_by_a_confined_container(tmp_path, monkeypatch):
    root, calls, out = reclaim(tmp_path, monkeypatch, root_files=True, answers={"image": "sha256:aaa\n", "run": ""})
    run = calls[-1]
    assert run[0] == "run" and run[run.index("--network") + 1] == "none" and run[run.index("--cap-drop") + 1] == "ALL"
    # one mount, the checkout: the sandbox cannot swap it for a link; find -P follows none inside
    assert [run[i + 1] for i, a in enumerate(run) if a == "--mount"] == [f"type=bind,source={root},target=/reclaim"]
    assert run[run.index("sha256:aaa"):][:7] == ["sha256:aaa", "-P", "/reclaim/src", "/reclaim/sandbox",
                                                  "-xdev", "-user", "0"]
    assert "again" in out[-1]


def test_if_docker_cannot_it_is_said_and_nothing_raises(tmp_path, monkeypatch):
    _, _, out = reclaim(tmp_path, monkeypatch, root_files=True, answers={"image": "", "run": None})
    assert out[-1].startswith("warning: there are files owned by root")


def test_a_run_that_changes_nothing_is_not_called_a_success(tmp_path, monkeypatch):
    _, _, out = reclaim(tmp_path, monkeypatch, root_files=True, handed_back=False,
                        answers={"image": "sha256:aaa\n", "run": ""})
    assert out[-1].startswith("warning: there are files owned by root")


def test_files_of_our_own_are_not_taken_for_roots(tmp_path):
    (tmp_path / "a/b").mkdir(parents=True)
    (tmp_path / "a/b/f").write_text("x")
    os.symlink("/etc/passwd", tmp_path / "a/link")  # root's target, our link
    assert purge._has_root_files([tmp_path / "a"]) is (os.geteuid() == 0)


def test_a_helper_made_from_the_hosts_tools_needs_nothing_from_the_sandbox(tmp_path, monkeypatch):
    # the incident: no containers left and no service called codecome-sandbox
    monkeypatch.setattr(purge, "_helper_tar", lambda: (b"tar", "/usr/bin/find", "/usr/bin/chown"))
    _, calls, out = reclaim(tmp_path, monkeypatch, root_files=True, answers={"import": "sha256:hhh\n", "run": ""})
    assert [c[0] for c in calls] == ["import", "run", "image"]
    run = calls[1]
    assert run[run.index("--entrypoint") + 1:][:2] == ["/usr/bin/find", "sha256:hhh"] and "--read-only" in run
    assert calls[2] == ["image", "rm", "sha256:hhh"] and "again" in out[-1]


def test_the_helper_holds_only_the_two_tools_and_their_libraries():
    blob, find, chown = purge._helper_tar()
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        members = tar.getmembers()
    names = {"/" + m.name for m in members}
    assert {find, chown} <= names
    assert all(m.isfile() and m.uid == 0 and m.mode == 0o755 for m in members)
    assert all(n in (find, chown) or ".so" in n for n in names)


def test_only_empty_folders_of_roots_at_the_top_go(tmp_path, monkeypatch):
    for d in ("data", "config", "docs", "src", ".git", "kept/inside"):
        (tmp_path / d).mkdir(parents=True)
    os.symlink(tmp_path / "docs", tmp_path / "link")
    real = os.DirEntry.stat

    class Entry:  # root cannot be faked on disk: say who owns what
        def __init__(self, e):
            self.e, self.name, self.path = e, e.name, e.path

        def is_dir(self, **kw):
            return self.e.is_dir(**kw)

        def stat(self, **kw):
            st = real(self.e, **kw)
            return os.stat_result((st.st_mode, 0, 0, 0, 0 if self.name != "docs" else 999, 0, 0, 0, 0, 0))

    scan = os.scandir
    monkeypatch.setattr(purge.os, "scandir", lambda p: [Entry(e) for e in scan(p)])
    purge.mount_points(tmp_path, [].append)
    monkeypatch.undo()
    assert sorted(p.name for p in tmp_path.iterdir()) == [".git", "docs", "kept", "link", "src"]


# ---------- the build cache keeps copies of the code (seen 2026-12-23) ----------
def _stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S.123456789 +0000 UTC", time.gmtime(t))


class CacheDocker:
    def __init__(self, records, parents=(), dead=()):
        self.records, self.parents, self.dead, self.calls = dict(records), dict(parents), set(dead), []

    def __call__(self, args, data=None, timeout=None):
        self.calls.append(args)
        if args[:2] == ["system", "df"]:
            return json.dumps({"BuildCache": [{"ID": i, "CreatedAt": _stamp(t)} for i, t in self.records.items()]})
        assert args[:4] == ["builder", "prune", "-a", "-f"] and args[4] == "--filter"  # never the whole cache
        record = args[5].removeprefix("id=")
        if record not in self.dead and not any(p == record and c in self.records for c, p in self.parents.items()):
            self.records.pop(record, None)
        return ""


def _cache(monkeypatch, fake, since=1000.5):
    monkeypatch.setattr(purge.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(purge, "_run_docker", fake)
    out = []
    purge.build_cache(since, out.append)
    return out


def test_only_the_cache_made_since_the_audit_began_goes(monkeypatch):
    fake = CacheDocker({"old": 500, "context": 1001, "copy": 2000}, parents={"copy": "context"})
    out = _cache(monkeypatch, fake)
    assert list(fake.records) == ["old"]  # a parent goes once its child has gone
    assert out == ["Docker build cache of this audit removed: 2 records"]


def test_cache_that_stays_is_said(monkeypatch):
    fake = CacheDocker({"a": 2000, "b": 2000}, dead={"b"})
    out = _cache(monkeypatch, fake)
    assert "1 build cache records could not be removed" in out[0] and out[1].endswith("removed: 1 records")


@pytest.mark.parametrize("answer", [None, "", "[]", '{"BuildCache":[{"ID":"x","CreatedAt":"soon"}]}'])
def test_an_unreadable_cache_list_is_a_warning_and_removes_nothing(monkeypatch, answer):
    calls = []
    out = _cache(monkeypatch, lambda args, data=None, timeout=None: calls.append(args) or answer)
    assert [a[:2] for a in calls] == [["system", "df"]] and "could not be listed" in out[0]


def test_an_empty_cache_is_silent(monkeypatch):
    assert _cache(monkeypatch, CacheDocker({})) == []


def test_a_long_chain_listed_parents_first_goes_in_one_pass(monkeypatch):
    chain = {f"r{i}": 2000 + i for i in range(30)}  # as `system df` lists them: oldest first
    fake = CacheDocker(chain, parents={f"r{i}": f"r{i - 1}" for i in range(1, 30)})
    out = _cache(monkeypatch, fake)
    assert not fake.records and out == ["Docker build cache of this audit removed: 30 records"]
    assert sum(a[:2] == ["system", "df"] for a in fake.calls) == 2


def test_an_unknown_start_is_said_and_no_cache_goes(tmp_path, monkeypatch):
    calls, out = [], []
    monkeypatch.setattr(purge.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(purge, "_run_docker", lambda args, data=None, timeout=None: calls.append(args) or "")
    purge.audit_copies(tmp_path, None, [], out.append)
    assert "was left as it is" in " ".join(out) and not [a for a in calls if a[0] in ("system", "builder")]


def test_an_old_record_used_again_goes_too(monkeypatch):
    """BuildKit refills an earlier build's context record with the new code and keeps its date."""
    records = {"refilled": (100, 2000), "idle": (100, 200), "never-used": (100, None)}

    def fake(args, data=None, timeout=None):
        if args[:2] == ["system", "df"]:
            return json.dumps({"BuildCache": [{"ID": i, "CreatedAt": _stamp(c), "LastUsedAt": _stamp(u) if u else ""}
                                              for i, (c, u) in records.items()]})
        records.pop(args[-1].removeprefix("id="))
        return ""

    _cache(monkeypatch, fake)
    assert list(records) == ["idle", "never-used"]
