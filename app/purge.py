# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Copies of the audited code that live outside src/, itemdb/ and runs/ (worker side): CodeCome's
transcripts in tmp/, what opencode keeps about the sessions run in this checkout, and the output of
the jobs. Emptying the workspace is only "for good" when these go too.

Only what belongs to this CodeCome checkout is touched: the worker may be an account that also uses
opencode for other things."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

KEEP = (".gitkeep", ".keep")
TOOL_OUTPUT_RE = re.compile(r"tool-output/([A-Za-z0-9_-]+)")  # outputs too long to keep inline
SANDBOX_SERVICE = "codecome-sandbox"  # the service name in all of CodeCome's sandbox templates
COMPOSE_PROJECT = "com.docker.compose.project"
RECLAIMED = ("src", "itemdb", "runs", "sandbox", "tmp")


def _remove(p: Path) -> int:
    """1 if it could not be removed."""
    try:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
    except OSError:
        return 1
    return 0


def scratch(root: Path, log: Callable[[str], None]) -> None:
    tmp = Path(root) / "tmp"
    if tmp.is_symlink() or not tmp.is_dir():
        return
    failed = sum(_remove(p) for p in tmp.iterdir() if p.name not in KEEP)
    if failed:
        log(f"warning: {failed} entries of CodeCome's tmp/ could not be removed")


def job_outputs(data: Path, job_ids, log: Callable[[str], None]) -> None:
    failed = sum(_remove(Path(data) / "logs" / f"{int(i)}.log") for i in job_ids)
    if failed:
        log(f"warning: {failed} job outputs could not be removed")


def _opencode_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "opencode"


def opencode(root: Path, log: Callable[[str], None], base: Path | None = None) -> None:
    """Delete the sessions opencode ran in `root` (messages, tool outputs and events with them), its
    snapshots of that folder and the long tool outputs those sessions saved."""
    base = Path(base) if base else _opencode_dir()
    root = os.path.realpath(root)
    mine = lambda d: bool(d) and (os.path.realpath(d) == root or os.path.realpath(d).startswith(root + os.sep))
    db = base / "opencode.db"
    saved: set[str] = set()
    if db.is_file():
        try:
            c = sqlite3.connect(db, timeout=15, isolation_level=None)
            try:
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA secure_delete=ON")
                ids = [i for i, d in c.execute("SELECT id, directory FROM session") if mine(d)]
                have_events = c.execute("SELECT 1 FROM sqlite_master WHERE name='event_sequence'").fetchone()
                if c.execute("SELECT 1 FROM sqlite_master WHERE name='part'").fetchone():
                    for i in ids:
                        for (text,) in c.execute("SELECT data FROM part WHERE session_id=?", (i,)):
                            saved.update(TOOL_OUTPUT_RE.findall(str(text)))
                c.execute("BEGIN IMMEDIATE")
                for i in ids:
                    c.execute("DELETE FROM session WHERE id=?", (i,))
                    if have_events:
                        c.execute("DELETE FROM event_sequence WHERE aggregate_id=?", (i,))
                c.execute("COMMIT")
                c.execute("VACUUM")  # deleted rows would otherwise stay readable in the file
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                c.close()
            log(f"opencode history of this checkout deleted: {len(ids)} sessions")
        except sqlite3.Error as e:
            log(f"warning: opencode's history could not be deleted ({e}): it still holds parts of the code")
    for config in base.glob("snapshot/*/*/config"):
        try:
            lines = config.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        if any(mine(ln.partition("=")[2].strip()) for ln in lines if ln.strip().startswith("worktree")):
            _remove(config.parent)
    for name in saved:
        _remove(base / "tool-output" / name)


def _run_docker(args: list[str], data: bytes | None = None, timeout: int = 120) -> str | None:
    """Output of `docker <args>`, or None if it could not be run or failed. `data` is piped to it."""
    exe = shutil.which("docker")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, timeout=timeout,
                           **({"stdin": subprocess.DEVNULL} if data is None else {"input": data}))
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def _rows(out: str | None) -> list[list[str]]:
    return [line.split("\t") for line in (out or "").splitlines() if line.strip()]


def _containers(root: Path) -> tuple[dict[str, str], set[str]] | None:
    """({container composed from inside this checkout: its compose project}, projects that have
    containers from anywhere else). None if Docker did not answer."""
    listed = _run_docker(["ps", "-a", "--no-trunc", "--format",
                          '{{.ID}}\t{{.Label "com.docker.compose.project.working_dir"}}\t'
                          '{{.Label "com.docker.compose.project"}}'])
    if listed is None:
        return None
    base = os.path.realpath(root)
    ours, foreign = {}, set()
    for row in _rows(listed):
        if len(row) != 3 or not row[1]:
            continue
        workdir = os.path.realpath(row[1])
        if workdir == base or workdir.startswith(base + os.sep):
            ours[row[0]] = row[2]
        else:
            foreign.add(row[2])
    return ours, foreign


def _words(*args: str) -> set[str]:
    return set((_run_docker(list(args)) or "").split())


def _project_of(kind: str, name: str) -> str:
    labels = ".Config.Labels" if kind == "image" else ".Labels"
    return (_run_docker([kind, "inspect", "--format", '{{index %s "%s"}}' % (labels, COMPOSE_PROJECT), name]) or "").strip()


def _sandbox_images() -> set[str]:
    return _words("image", "ls", "-q", "--no-trunc", "--filter", f"label=com.docker.compose.service={SANDBOX_SERVICE}")


def stop(root: Path, log: Callable[[str], None]) -> None:
    """Stop this checkout's containers BEFORE its files are read, handed back or deleted: they mount
    the whole checkout as root and run the audited code. Stopped, not removed: if the archive then
    fails, nothing is lost."""
    if not shutil.which("docker"):
        return
    found = _containers(root)
    if found is None:
        return
    failed = sum(_run_docker(["stop", "-t", "5", cid]) is None for cid in found[0])
    if failed:
        log(f"warning: {failed} sandbox containers could not be stopped")


def _has_root_files(dirs: list[Path]) -> bool:
    for top in dirs:
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            for n in dirnames + filenames:
                try:
                    if os.lstat(os.path.join(dirpath, n)).st_uid == 0:
                        return True
                except OSError:
                    pass
    return False


def _helper_tar() -> tuple[bytes, str, str] | None:
    """A root filesystem with this host's own `find` and `chown` and the libraries they load, and
    where the two are in it. None if this host cannot provide them."""
    tools = [os.path.realpath(t) for t in (shutil.which("find"), shutil.which("chown")) if t]
    if len(tools) != 2:
        return None
    wanted = set(tools)
    ldd = shutil.which("ldd")
    for tool in tools if ldd else ():
        try:
            out = subprocess.run([ldd, tool], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        # "name => /path (0x...)", or the loader alone: "/path (0x...)". A static binary lists none.
        wanted.update(re.findall(r"(?:=>\s*|^\s*)(/\S+)\s+\(0x", out, re.MULTILINE))
    buf = io.BytesIO()
    try:
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for path in sorted(wanted):
                blob = Path(path).read_bytes()  # a link is copied as the file it points to
                info = tarfile.TarInfo(path.lstrip("/"))
                info.size, info.mode = len(blob), 0o755  # root's, no setuid
                tar.addfile(info, io.BytesIO(blob))
    except OSError:
        return None
    return buf.getvalue(), tools[0], tools[1]


def _hand_back(root: Path, dirs: list[Path], image: str, find: str, chown: str) -> bool:
    """Run `find … -exec chown` over the checkout in a container of `image` that can do nothing else."""
    # The checkout itself is the only mount: a folder swapped for a link could otherwise make Docker
    # mount the link's target. Inside, `find -P` does not follow a link given as a starting point.
    # And the starting points are the folders: -xdev from a parent would not enter another mount.
    starts = [f"/reclaim/{d.name}" for d in dirs]
    done = _run_docker(["run", "--rm", "--network", "none", "--user", "0:0", "--cap-drop", "ALL",
                        "--cap-add", "CHOWN", "--cap-add", "DAC_READ_SEARCH",
                        "--security-opt", "no-new-privileges", "--read-only", "--pids-limit", "64",
                        "--mount", f"type=bind,source={root},target=/reclaim", "--entrypoint", find, image,
                        "-P", *starts, "-xdev", "-user", "0", "-exec", chown, "-h",
                        f"{os.geteuid()}:{os.getegid()}", "{}", "+"])
    return done is not None and not _has_root_files(dirs)


def reclaim(root: Path, log: Callable[[str], None]) -> None:
    """The sandbox runs as root inside Docker and leaves root's files in the checkout (__pycache__,
    build output) that the worker cannot delete. Give them back to the worker with a throw-away
    container: no network, only the checkout, only the right to change owners. Its image is made on
    the spot from this host's `find` and `chown`, so it does not depend on what the agent called its
    services (nor runs, as root, something built from the audited code); only if that cannot be
    done, the sandbox's own images. Call `stop` first. Never raises: what stays unwritable is
    reported by the check that follows."""
    if os.geteuid() == 0:
        return
    root = Path(os.path.realpath(root))
    dirs = [d for d in (root / n for n in RECLAIMED) if d.is_dir() and not d.is_symlink()]
    if not _has_root_files(dirs):
        return
    done = "files the sandbox had left as root are the worker's again"
    helper = _helper_tar()
    if helper:
        tar, find, chown = helper
        image = (_run_docker(["import", "--change", "LABEL org.codecome-web.helper=reclaim", "-"], tar) or "").strip()
        if image.startswith("sha256:"):  # run by its ID: a name could be taken by anyone
            ok = _hand_back(root, dirs, image, find, chown)
            if _run_docker(["image", "rm", image]) is None:
                log(f"warning: the helper image {image[:19]} could not be removed")
            if ok:
                log(done)
                return
    found = _containers(root)
    images = []
    for cid in (found[0] if found else {}):  # the images this sandbox ran come first
        images += sorted(_words("inspect", "--format", "{{.Image}}", cid))
    images += sorted(_sandbox_images() - set(images))
    for image in images:
        if _hand_back(root, dirs, image, "find", "chown"):
            log(done)
            return
    log("warning: there are files owned by root (left by the sandbox) and Docker could not hand them back")


def mount_points(root: Path, log: Callable[[str], None]) -> None:
    """Docker creates, as root, the folders where the sandbox mounts its volumes (data/, config/…).
    Remove the empty ones at the top of the checkout: rmdir cannot lose content."""
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for e in entries:
        if e.name == ".git" or e.name in RECLAIMED or not e.is_dir(follow_symlinks=False):
            continue
        try:
            if e.stat(follow_symlinks=False).st_uid == 0 and not os.listdir(e.path):
                os.rmdir(e.path)
        except OSError:
            log(f"warning: the empty folder {e.name}/ left by the sandbox could not be removed")


def docker(root: Path, log: Callable[[str], None]) -> None:
    """Remove the sandbox that is going away from Docker. A compose project name is not proof of
    ownership (it comes from the audit's name, and the agents can write any), so:
    - containers: only those composed from inside this checkout;
    - volumes: only those these containers mounted for their own compose project;
    - after `compose down` there are no containers: volumes and networks are then removed only for
      CodeCome's default project name; others are named in the log and left;
    - images: those of CodeCome's sandbox service, and what the containers had built.
    A project that also has containers elsewhere is somebody else's. Nothing under sandbox/ is read
    or run and there is never a prune."""
    if not shutil.which("docker"):
        return
    found = _containers(root)
    if found is None:
        log("warning: Docker did not answer: containers and images of the sandbox may remain")
        return
    containers, foreign = found
    ours = set(containers.values()) - foreign - {""}

    volumes: set[str] = set()
    images: set[str] = set()
    for cid, project in containers.items():
        if project not in ours:
            continue
        for name in _words("inspect", "--format",
                           '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}', cid):
            if _project_of("volume", name) == project:  # an external volume is somebody else's
                volumes.add(name)
        for image in _words("inspect", "--format", "{{.Image}}", cid):
            if _project_of("image", image) == project:  # built by it, not a pulled image others share
                images.add(image)
    left: set[str] = set()
    default_gone = False
    for image in _sandbox_images():
        project = _project_of("image", image)
        if project in foreign:
            continue
        images.add(image)
        if project == SANDBOX_SERVICE:
            default_gone = True
        elif project and project not in ours:
            left |= _words("volume", "ls", "-q", "--filter", f"label={COMPOSE_PROJECT}={project}")
    by_default = _words("volume", "ls", "-q", "--filter", f"label={COMPOSE_PROJECT}={SANDBOX_SERVICE}")
    if default_gone:
        volumes |= by_default
    elif SANDBOX_SERVICE not in foreign:  # the agent renamed the service: say what is there
        left |= by_default
    networks: set[str] = set()
    for project in sorted(ours | ({SANDBOX_SERVICE} if default_gone else set())):
        networks |= _words("network", "ls", "-q", "--filter", f"label={COMPOSE_PROJECT}={project}")

    failed = 0
    removed = {"containers": 0, "volumes": 0, "images": 0, "networks": 0}
    for kind, args, targets in (("containers", ["rm", "-f", "-v"], sorted(containers)),
                                ("volumes", ["volume", "rm"], sorted(volumes)),
                                ("images", ["image", "rm"], sorted(images)),  # no -f: one in use stays
                                ("networks", ["network", "rm"], sorted(networks))):
        for target in targets:
            if _run_docker([*args, target]) is None:
                failed += 1
            else:
                removed[kind] += 1
    if any(removed.values()):
        log("sandbox in Docker removed: " + ", ".join(f"{n} {kind}" for kind, n in removed.items()))
    if left - volumes:
        log("left in Docker, no container says they are the sandbox's (they may hold copies of the code): volumes "
            + ", ".join(sorted(left - volumes)[:10]))
    for name in sorted(set(containers.values()) & foreign):
        log(f"warning: Docker project {name!r} also runs from elsewhere: only the sandbox's containers were removed")
    if failed:
        log(f"warning: {failed} Docker objects of the sandbox could not be removed")


def _docker_time(text) -> float:
    """"2026-01-31 10:20:30.123456789 +0000 UTC" as a timestamp."""
    day, clock, offset = str(text).split()[:3]
    whole, _, fraction = clock.partition(".")
    at = datetime.strptime(f"{day} {whole} {offset}", "%Y-%m-%d %H:%M:%S %z").astimezone(timezone.utc)
    return at.timestamp() + float(f"0.{fraction or 0}")


def _cache_since(since: float) -> list[str] | None:
    """Ids of the build cache records created OR used from `since` on, newest first (a record others
    are built on can only go after them). Used: BuildKit refills the record of an earlier build's
    context with the new code, under its old date. None if the list could not be had."""
    # `system df` also measures every image and volume: slow on a well-used host
    out = _run_docker(["system", "df", "-v", "--format", "{{json .}}"], timeout=600)
    if out is None:
        return None
    try:
        found = []
        for r in json.loads(out).get("BuildCache") or []:
            made = _docker_time(r["CreatedAt"])
            used = _docker_time(r["LastUsedAt"]) if r.get("LastUsedAt") else made
            if max(made, used) >= since:
                found.append((made, str(r["ID"]).rstrip("*")))  # the CLI stars the ones in use
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return [record for _, record in sorted(found, reverse=True)]


def build_cache(since: float, log: Callable[[str], None]) -> None:
    """Removing a sandbox's image leaves Docker's build cache with copies of the audited code (the
    build context and every COPY). Its records say nothing about who built them, so those created
    or used since the audit began are removed, one by one: it is only a cache, so whatever else was built on
    this host meanwhile is just built again next time. Records not touched since then stay."""
    if not shutil.which("docker"):
        return
    found = _cache_since(since)
    total = len(found or [])
    while found:  # as long as each pass removes something
        for record in found:
            _run_docker(["builder", "prune", "-a", "-f", "--filter", f"id={record}"])
        left = _cache_since(since)
        stuck = left is not None and len(left) >= len(found)
        found = left
        if stuck:
            break
    if found is None:
        log("warning: Docker's build cache could not be listed: it may keep copies of the code")
        return
    if found:
        log(f"warning: {len(found)} build cache records could not be removed: they may keep copies of the code")
    if total > len(found):
        log(f"Docker build cache of this audit removed: {total - len(found)} records")


def audit_copies(root: Path, data: Path | None, job_ids, log: Callable[[str], None],
                 since: float | None = None) -> None:
    """Never fails the archive or reset that asked: what cannot be removed is said in the job's output.
    `since`: when the audit's code came in (None: unknown, the build cache is left alone and it is said)."""
    docker(root, log)  # first: containers mount the workspace and may still be writing in it
    if since is not None:
        build_cache(since, log)  # after the images that hold on to it
    elif shutil.which("docker"):
        log("when this audit began is not known: Docker's build cache was left as it is and may keep copies of the code")
    scratch(root, log)
    opencode(root, log)
    if data is not None:
        job_outputs(data, job_ids, log)
    mount_points(root, log)
