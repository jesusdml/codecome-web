# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Copies of the audited code that live outside src/, itemdb/ and runs/ (worker side): CodeCome's
transcripts in tmp/, what opencode keeps about the sessions run in this checkout, and the output of
the jobs. Emptying the workspace is only "for good" when these go too.

Only what belongs to this CodeCome checkout is touched: the worker may be an account that also uses
opencode for other things."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Callable

KEEP = (".gitkeep", ".keep")
TOOL_OUTPUT_RE = re.compile(r"tool-output/([A-Za-z0-9_-]+)")  # outputs too long to keep inline
SANDBOX_SERVICE = "codecome-sandbox"  # the service name in all of CodeCome's sandbox templates
COMPOSE_PROJECT = "com.docker.compose.project"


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


def _run_docker(args: list[str]) -> str | None:
    """Output of `docker <args>`, or None if it could not be run or failed."""
    exe = shutil.which("docker")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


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


def reclaim(root: Path, log: Callable[[str], None]) -> None:
    """The sandbox runs as root inside Docker and leaves root's files in the checkout (__pycache__,
    build output) that the worker cannot delete. Give them back to the worker with a throw-away
    container of the sandbox's own image: no network, only the checkout, only the right to change
    owners. Call `stop` first. Never raises: what stays unwritable is reported by the check that
    follows."""
    if os.geteuid() == 0:
        return
    root = Path(os.path.realpath(root))
    dirs = [d for d in (root / n for n in ("src", "itemdb", "runs", "sandbox", "tmp"))
            if d.is_dir() and not d.is_symlink()]
    if not _has_root_files(dirs):
        return
    found = _containers(root)
    images = []
    for cid in (found[0] if found else {}):  # the images this sandbox ran come first
        images += sorted(_words("inspect", "--format", "{{.Image}}", cid))
    images += sorted(_sandbox_images() - set(images))
    # The checkout itself is the only mount: a folder swapped for a link could otherwise make Docker
    # mount the link's target. Inside, `find -P` does not follow a link given as a starting point.
    # And the starting points are the folders: -xdev from a parent would not enter another mount.
    starts = [f"/reclaim/{d.name}" for d in dirs]
    for image in images:
        if _run_docker(["run", "--rm", "--network", "none", "--user", "0:0", "--cap-drop", "ALL",
                        "--cap-add", "CHOWN", "--cap-add", "DAC_READ_SEARCH",
                        "--security-opt", "no-new-privileges",
                        "--mount", f"type=bind,source={root},target=/reclaim", "--entrypoint", "find", image,
                        "-P", *starts, "-xdev", "-user", "0", "-exec", "chown", "-h",
                        f"{os.geteuid()}:{os.getegid()}", "{}", "+"]) is not None and not _has_root_files(dirs):
            log("files the sandbox had left as root are the worker's again")
            return
    log("warning: there are files owned by root (left by the sandbox) and Docker could not hand them back")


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
    if default_gone:
        volumes |= _words("volume", "ls", "-q", "--filter", f"label={COMPOSE_PROJECT}={SANDBOX_SERVICE}")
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
        log("left in Docker, no container says they are the sandbox's: volumes "
            + ", ".join(sorted(left - volumes)[:10]))
    for name in sorted(set(containers.values()) & foreign):
        log(f"warning: Docker project {name!r} also runs from elsewhere: only the sandbox's containers were removed")
    if failed:
        log(f"warning: {failed} Docker objects of the sandbox could not be removed")


def audit_copies(root: Path, data: Path | None, job_ids, log: Callable[[str], None]) -> None:
    """Never fails the archive or reset that asked: what cannot be removed is said in the job's output."""
    docker(root, log)  # first: containers mount the workspace and may still be writing in it
    scratch(root, log)
    opencode(root, log)
    if data is not None:
        job_outputs(data, job_ids, log)
