# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Launch gates (design doc D5, section 11): the server is the guardian, not only the UI.

The verdict is computed here from the workspace on disk, reimplementing CodeCome's
`tools/phases/gates.py` for the keys the web launches (pinned in `codecome_gates.sha256`).
The web never runs or imports anything from CodeCome's tree (AR-03): those files can be written by
the agents. CodeCome's own `tools/gate-check.py` still runs, as the worker, inside `make phase-N`,
and stays the authority. Wherever the two differ, this one is the stricter (no symlinks, size caps).
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import audit, phases
from .itemdb import ItemDB
from .jobs import ACTIVE, MAINT_ACTIONS, NEEDS_FINDING

# Reasons that block a launch on their own; the others (finding_*, job_active) are reported
# by `JobDB.enqueue` with their existing status codes.
BLOCKING = ("needs_phase", "gate_failed", "gate_unavailable", "finding_busy", "maintenance_running", "src_empty")
NOTES_FOR_2 = ("target-profile.md", "attack-surface.md", "threat-model.md")  # CodeCome's REQUIRED_NOTES
EVIDENCE_TEMPLATE_MARKERS = (  # literal, from CodeCome's tools/phases/gates.py
    "Briefly summarize what this evidence proves or disproves.",
    "Describe the validation method used.",
    "command goes here",
    "Describe what happened.",
)
WALK_MAX = 20_000        # entries looked at per tree: the agent controls these trees
README_MAX = 256 * 1024  # bytes of an evidence README read to look for the template's text


@dataclass(frozen=True)
class GateResult:
    ok: bool
    detail: str = ""           # our own English text, shown as "technical detail"
    error: str | None = None   # None | "failed_to_run" (could not look at the workspace)
    check: str | None = None   # stable code of the failed check


class TooBig(Exception):
    """A walk hit WALK_MAX."""


def _real_dir(root: Path, *parts: str) -> Path | None:
    """root/parts... if every component below root is a real directory (no symlink); else None."""
    path = Path(root)
    for part in parts:
        path = path / part
        try:
            if not stat.S_ISDIR(path.lstat().st_mode):
                return None
        except (FileNotFoundError, NotADirectoryError):
            return None
    return path


def workspace_extras(root: Path) -> list[str]:
    """Folders left next to the audited code (old copies, archived runs). A phase can read them and
    take them for the code under review. Never follows links; [] if the folder cannot be listed."""
    try:
        with os.scandir(root) as entries:
            names = [e.name for e in entries
                     if e.is_dir(follow_symlinks=False)
                     and ((e.name.startswith("src") and e.name != "src")
                          or e.name.startswith("archive-") or e.name.endswith((".bak", ".orig")))]
    except OSError:
        return []
    return sorted(n.encode("utf-8", "replace").decode("utf-8")[:100] for n in names)


def _is_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _has_regular_file(base: Path, skip: str) -> bool:
    """A regular file somewhere under `base` whose name is not `skip`. Symlinks are never followed."""
    pending, seen = [base], 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for e in entries:
                seen += 1
                if seen > WALK_MAX:
                    raise TooBig
                if e.is_dir(follow_symlinks=False):
                    pending.append(e.path)
                elif e.is_file(follow_symlinks=False) and e.name != skip:
                    return True
    return False


def _readme_is_template(path: Path) -> bool:
    """True if there is nothing meaningful: missing, not a plain file, not text, or still the template."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return True
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return True
        data = f.read(README_MAX)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        if len(data) < README_MAX or e.start < len(data) - 4:  # not just a character cut by the cap
            return True
        text = data[:e.start].decode("utf-8")
    return any(marker in text for marker in EVIDENCE_TEMPLATE_MARKERS)


def _fail(check: str, detail: str) -> GateResult:
    return GateResult(False, detail, check=check)


def verdict(root: Path, key: str, finding: str | None, itemdb: ItemDB) -> GateResult:
    """Pure function of the disk. `key` is one of the catalog's; `finding` is a validated id."""
    try:
        if key == "1":
            src = _real_dir(root, "src")
            if src is None or not _has_regular_file(src, skip=".gitkeep"):
                return _fail("src_no_files", "src/ has no source files.")
        elif key == "2":
            notes = _real_dir(root, "itemdb", "notes")
            missing = [n for n in NOTES_FOR_2 if notes is None or not _is_file(notes / n)]
            if missing:
                return _fail("notes_missing", "Missing reconnaissance notes: " + ", ".join(missing))
        elif key in ("4", "5"):
            return _finding_verdict(root, key, finding, itemdb)
        elif key == "6":
            if not itemdb.list_findings():
                return _fail("no_findings", "No findings in any status.")
        elif key != "3":  # phase 3 has no condition of its own
            raise ValueError(f"unknown gate: {key}")
    except TooBig:
        return _fail("too_many_entries", "Too many files to check.")
    return GateResult(True)


def _finding_verdict(root: Path, key: str, finding: str | None, itemdb: ItemDB) -> GateResult:
    # f.id comes from the file's name, never from its header: it is safe to build a path with it.
    f = next((x for x in itemdb.list_findings() if x.id == finding), None)
    if f is None:
        return _fail("finding_not_found", f"{finding} was not found.")
    needs = "PENDING" if key == "4" else "CONFIRMED"
    if f.status != needs:
        return _fail("finding_wrong_state", f"{f.id} is in {f.status}, not {needs}.")
    if key == "5":
        validation = f.meta.get("validation")
        if not isinstance(validation, dict) or validation.get("status") != "CONFIRMED":
            return _fail("validation_not_confirmed", f"{f.id}: validation.status is not CONFIRMED.")
        evidence = _real_dir(root, "itemdb", "evidence", f.id)
        if evidence is None or (not _has_regular_file(evidence, skip="README.md")
                                and _readme_is_template(evidence / "README.md")):
            return _fail("no_evidence", f"{f.id} has no evidence beyond the template.")
    return GateResult(True)


class GateRunner:
    def __init__(self, root: Path, *, ttl: float = 2.0, itemdb_factory: Callable[[Path], ItemDB] = ItemDB,
                 clock: Callable[[], float] = time.monotonic):
        self.root = Path(root).resolve()
        self.ttl = ttl
        self._itemdb = itemdb_factory
        self._clock = clock
        self._cache: dict[tuple, tuple[float, GateResult]] = {}

    def check(self, key: str, finding: str | None = None, max_age: float | None = None) -> GateResult:
        # `key` and `finding` come from catalogs / validated ids, never from raw user text.
        # `max_age` lets the polled audit view accept older results than the launch endpoint does.
        ck = (key, finding)
        hit = self._cache.get(ck)
        if hit and self._clock() - hit[0] < (self.ttl if max_age is None else max_age):
            return hit[1]
        try:
            res = verdict(self.root, key, finding, self._itemdb(self.root))
        except (OSError, ValueError, RecursionError):  # cannot look: closed
            res = GateResult(False, error="failed_to_run")
        self._cache[ck] = (self._clock(), res)
        return res


PLACEHOLDERS = (".gitkeep", ".keep")  # an "empty" src/ kept in git still counts as empty


def src_has_code(root: Path) -> bool:
    """src/ exists (not a symlink) and has at least one real entry: archived or never uploaded = no."""
    src = Path(root) / "src"
    try:
        if src.is_symlink() or not src.is_dir():
            return False
        with os.scandir(src) as it:
            return any(e.name not in PLACEHOLDERS for e in it)
    except PermissionError:
        return True  # cannot look inside: do not block launches on a guess (the worker re-checks)
    except OSError:
        return False


def launch_reasons(action: str, finding: str | None, *, root: Path, jobs: list[dict], itemdb: ItemDB,
                   gates: GateRunner, gate_max_age: float | None = None) -> list[dict]:
    """Why `action` cannot be launched now ([] = allowed). Structural reasons come first; the gate only
    runs when nothing else already explains the block."""
    key = action.removeprefix("phase-")
    phase = phases.BY_KEY[key]
    reasons: list[dict] = []

    # Archive / rescue / upload move the whole workspace: nothing may start under them.
    maint = next((j for j in jobs if j["action"] in MAINT_ACTIONS and j["status"] in ACTIVE), None)
    if maint:
        return [{"code": "maintenance_running", "params": {"id": maint["id"], "action": maint["action"]}}]
    if not src_has_code(root):
        return [{"code": "src_empty", "params": {}}]

    for j in jobs:
        if j["action"] == action and (j.get("finding") or None) == finding and j["status"] in ACTIVE:
            reasons.append({"code": "job_active", "params": {"id": j["id"]}})
            break
    # CodeCome moves the finding (e.g. to CONFIRMED) while the phase is still running: never stack
    # another phase on a finding that has any active job, or it would act on a half-finished state.
    if finding:
        busy = next((j for j in jobs if (j.get("finding") or None) == finding and j["action"] != action
                     and j["status"] in ACTIVE), None)
        if busy:
            reasons.append({"code": "finding_busy", "params": {"id": busy["id"], "action": busy["action"]}})

    if phase.scope == "finding":
        f = next((x for x in itemdb.list_findings() if x.id == finding), None)
        if f is None:
            reasons.append({"code": "finding_not_found", "params": {}})
        elif f.status != NEEDS_FINDING[action]:
            reasons.append({"code": "finding_wrong_state",
                            "params": {"action": action, "needs": NEEDS_FINDING[action]}})
    else:
        state = audit.derive(root, jobs)
        status = {}
        for p in state["phases"]:
            status[p["key"]] = p["status"]
            for s in p.get("steps", []):
                status[s["key"]] = s["status"]
        for dep in phase.nodes[0].needs:  # order of the method
            if status.get(dep) != "done":
                reasons.append({"code": "needs_phase", "params": {"phase": dep}})
                break

    if not reasons:
        g = gates.check(key, finding) if gate_max_age is None else gates.check(key, finding, gate_max_age)
        if g.error:
            reasons.append({"code": "gate_unavailable", "params": {"phase": key, "reason": g.error}})
        elif not g.ok:
            reasons.append({"code": "gate_failed", "params": {"phase": key, "check": g.check, "detail": g.detail}})
    return reasons
