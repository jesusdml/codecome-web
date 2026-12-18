# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Assembly of GET /api/audit and GET /api/phases/{key} (design doc section 7).

Only codes and numbers leave here: every user-facing sentence is translated by the front end.
"""

from __future__ import annotations

import statistics
import time
import stat
from pathlib import Path

import yaml

from . import audit, phases
from .gates import GateRunner, launch_reasons
from .itemdb import ItemDB
from .jobs import ACTIVE
from .project_cfg import EMPTY_MARKER
from .runner import _kind as artifact_kind

GATE_MAX_AGE = 15.0  # the page polls every 2 s; do not spawn gate processes at that rate
PHASE_KEYS = {"1", "2", "3", "4", "5", "6"}
STEP_KEYS = {"1a": "1", "1b": "1", "1c": "1"}


def _run(j: dict, now: float) -> dict:
    agent = ((j.get("live") or {}).get("agent")) or {}
    start, end = j.get("started_at"), j.get("finished_at")
    live = j.get("live") or {}
    out = {"job": j["id"], "status": j["status"], "finding": j.get("finding"), "profile": j.get("profile"),
           "picked": j.get("model"), "model": agent.get("model"), "started_at": start, "finished_at": end,
           "elapsed": round((end or now) - start, 1) if start else None,
           "tokens": agent.get("tokens"), "cost": agent.get("cost")}
    if j["status"] == "running":  # enough to follow the job from the home page without opening it
        out["live"] = {"state": live.get("state"), "params": live.get("params") or {},
                       "last_tool": agent.get("last_tool"), "tps": agent.get("tps"),
                       "since_output": live.get("since_output"), "last_line": (live.get("last_line") or "")[:200]}
    return out


def _reference(js: list[dict], last: dict | None) -> dict | None:
    """'Last time it took...': a real measurement of earlier runs with the same profile, not an ETA."""
    if not last:
        return None
    el = [j["finished_at"] - j["started_at"] for j in js
          if j["status"] == "done" and j["id"] != last["job"] and j.get("started_at") and j.get("finished_at")
          and j.get("profile") == last["profile"]]
    return {"profile": last["profile"], "median_elapsed": round(statistics.median(el), 1)} if el else None


def project_name(root: Path) -> str | None:
    """codecome.yml `project.name` (written by whoever set up the workspace): shown as text only.
    None both when nothing is set and when it is EMPTY_MARKER (no active project, set by an
    archive/reset) - a deleted audit's name must not keep showing (user, 2026-11-30)."""
    try:
        p = Path(root) / "codecome.yml"
        if p.is_symlink() or p.stat().st_size > 64 * 1024:
            return None
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        name = (cfg.get("project") or {}).get("name") if isinstance(cfg, dict) else None
        return str(name)[:80] if name and name != EMPTY_MARKER else None
    except (OSError, ValueError, yaml.YAMLError, AttributeError):
        return None


def build_audit(*, root: Path, jobs: list[dict], itemdb: ItemDB, gates: GateRunner, worker: dict,
                profiles: dict, now: float | None = None, marks: dict | None = None) -> dict:
    now = now or time.time()
    state = audit.derive(root, jobs, marks)
    system: list[dict] = []
    if not worker.get("alive"):
        system.append({"code": "worker_down", "params": {}})
    default = next((p for p in profiles["profiles"] if p["name"] == profiles["default"]), None)
    if default is not None and not default["enabled"]:
        system.append({"code": "profile_disabled", "params": {"name": default["name"]}})

    def launch(action: str, finding: str | None = None) -> dict:
        reasons = launch_reasons(action, finding, root=root, jobs=jobs, itemdb=itemdb, gates=gates,
                                 gate_max_age=GATE_MAX_AGE) + system
        return {"allowed": not reasons, "reasons": reasons}

    out_phases = []
    for p in state["phases"]:
        action = f"phase-{p['key']}"
        js = [j for j in jobs if j["action"] == action]  # newest first
        e = dict(p)
        e["scope"] = {"kind": phases.BY_KEY[p["key"]].scope}
        e["open_questions"] = 0  # summaries with open questions arrive with the documents step
        if e["scope"]["kind"] == "repo":
            e["launch"] = launch(action)
            last = _run(js[0], now) if js else None
            e["last_run"], e["reference"] = last, _reference(js, last)
            for s in e.get("steps", []):
                s["launch"] = e["launch"]  # one job runs every sub-phase
                s["last_run"] = last
        else:
            last = _run(js[0], now) if js else None
            e["last_run"], e["reference"] = last, _reference(js, last)
        out_phases.append(e)

    matrix = []
    for row in state["matrix"]:
        r = dict(row)
        for k in ("4", "5"):
            cell = dict(r["p" + k])
            cell["launch"] = (launch(f"phase-{k}", row["id"]) if cell["status"] not in ("assumed", "na")
                              else {"allowed": False, "reasons": []})
            r["p" + k] = cell
        matrix.append(r)

    running = next((j for j in reversed(jobs) if j["status"] == "running"), None)
    active = None
    if running:
        key = running["action"].removeprefix("phase-")
        sub = None
        if key == "1":
            sub = next((s["key"] for s in out_phases[0]["steps"] if s["status"] in ACTIVE), None)
        active = {"job": running["id"], "phase": key, "sub": sub, "finding": running.get("finding"),
                  "run": _run(running, now)}
    queue = [{"job": j["id"], "phase": j["action"].removeprefix("phase-"), "finding": j.get("finding")}
             for j in sorted(jobs, key=lambda j: j["id"]) if j["status"] == "queued"]

    return {
        "worker": worker, "active": active, "queue": queue, "project": project_name(root),
        "progress": {"phases_done": state["phases_done"], "phases_total": state["phases_total"]},
        "next": _next(out_phases, state, active),
        "open_questions": 0,
        "phases": out_phases, "matrix": matrix,
        "profiles": {"default": profiles["default"], "list": profiles["profiles"], "models": profiles.get("models", []),
                     "provider_ids": profiles.get("provider_ids", {})},
    }


SYSTEM_CODES = ("worker_down", "profile_disabled")


def _blockers(p: dict) -> list[dict]:
    """Reasons about the method itself; a stopped worker must not hide the real next step."""
    return [r for r in p["launch"]["reasons"] if r["code"] not in SYSTEM_CODES]


def _next(ph: list[dict], state: dict, active: dict | None) -> dict:
    """One code plus params; the banner text is the front end's job."""
    if active:
        return {"code": "running", "params": {"job": active["job"]}}
    by = {p["key"]: p for p in ph}
    for p in ph:  # a queued job already covers this phase: do not suggest launching it again
        if p["status"] == "queued" and p.get("launch"):
            jid = next((r["params"]["id"] for r in p["launch"]["reasons"] if r["code"] == "job_active"), None)
            if jid:
                return {"code": "running", "params": {"job": jid}}
    for k in ("1", "2", "3"):
        if by[k]["status"] != "done":
            if not _blockers(by[k]):
                return {"code": "launch_phase", "params": {"phase": k}}
            return {"code": "blocked", "params": {"phase": k, "reason": _blockers(by[k])[0]}}
    pending = sum(1 for r in state["matrix"] if r["status"] == "PENDING" and r["p4"]["status"] not in ("assumed", "done"))
    if pending:
        return {"code": "validate_pending", "params": {"n": pending}}
    if by["6"]["status"] != "done":
        if not _blockers(by["6"]):
            return {"code": "launch_phase", "params": {"phase": "6"}}
        return {"code": "blocked", "params": {"phase": "6", "reason": _blockers(by["6"])[0]}}
    return {"code": "all_done", "params": {}}


def models_used(jobs: list[dict], profiles: dict, combo_name) -> dict:
    """Which profile this audit was run with and which model each phase really used, against what
    the installation has today: what a rescued audit may need to be resumed with the same models.
    `combo_name(provider, model)` turns opencode's ids into the ones Settings shows."""
    runs = sorted((j for j in jobs if j["action"].removeprefix("phase-") in PHASE_KEYS), key=lambda j: -j["id"])
    runs.sort(key=lambda j: j["status"] != "done")  # a finished run says more than a later failed one
    used: dict[str, str] = {}
    for j in runs:
        raw = ((j.get("live") or {}).get("agent") or {}).get("model")
        if raw:
            provider, sep, model = raw.partition("/")
            raw = combo_name(provider, model) if sep else raw
        raw = raw or j.get("model")
        if raw:
            used.setdefault(j["action"].removeprefix("phase-"), raw)
    name = next((j["profile"] for j in sorted(runs, key=lambda j: -j["id"]) if j.get("profile")), None)
    found = next((p for p in profiles["profiles"] if p["name"] == name), None)
    same = bool(found) and all(found["phase_models"].get(k) == v for k, v in used.items())
    return {"profile": name, "used": used, "exists": bool(found), "same": same, "active": profiles["default"],
            "ask": bool(name) and not (same and profiles["default"] == name)}


def build_phase(key: str, *, root: Path, jobs: list[dict]) -> dict | None:
    """Catalog + full run history + artifacts found on disk. `key` must be from the closed list."""
    step = None
    if key in STEP_KEYS:
        step, key = key, STEP_KEYS[key]
    if key not in PHASE_KEYS:
        return None
    ph = phases.BY_KEY[key]
    nodes = [n for n in ph.nodes if step in (None, n.key)]
    runs = [{"job": j["id"], "status": j["status"], "finding": j.get("finding"), "profile": j.get("profile"),
             "requested_by": j["requested_by"], "created_at": j["created_at"], "started_at": j.get("started_at"),
             "finished_at": j.get("finished_at"), "error": j.get("error"),
             "produced": None if j.get("produced") is None else len(j["produced"])}
            for j in jobs if j["action"] == ph.action]
    files = {}
    root = Path(root).resolve()
    for n in nodes:
        for pat in n.artifacts + ((n.summary,) if n.summary else ()):
            for f in root.glob(pat.replace(phases.FINDING, "CC-*")):
                # glob follows a linked folder on the way, which would list files from outside
                try:
                    st = f.lstat()  # one look, not following links: nothing can be swapped in between
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and f.parent.resolve().is_relative_to(root):
                    rel = f.relative_to(root).as_posix()
                    files[rel] = {"path": rel, "kind": artifact_kind(rel), "size": st.st_size, "mtime": st.st_mtime}
    return {"key": step or key, "phase": key, "action": ph.action, "card": ph.card, "scope": {"kind": ph.scope},
            "steps": [{"key": n.key, "needs": list(n.needs), "artifacts": list(n.artifacts),
                       "summary": n.summary} for n in nodes],
            "runs": runs, "artifacts": sorted(files.values(), key=lambda a: (-a["mtime"], a["path"]))}


RUN_RECORD_MAX = 200


def run_record(jobs: list[dict], model_name) -> list[dict]:
    """Who ran what, when and with which model, built from the web's own job records: nothing in it comes
    from the model's text. Oldest first, cancelled and failed attempts kept (and marked), capped at the
    last RUN_RECORD_MAX. `model_name(raw)` turns opencode's "provider/model" into what Settings calls it."""
    actions = {ph.action for ph in phases.PHASES}
    out = []
    for j in sorted((j for j in jobs if j["action"] in actions), key=lambda j: j["id"])[-RUN_RECORD_MAX:]:
        agent = ((j.get("live") or {}).get("agent")) or {}
        raw = agent.get("model") if isinstance(agent.get("model"), str) else None
        a, b = j.get("started_at"), j.get("finished_at")
        out.append({"job": j["id"], "action": j["action"], "finding": j.get("finding"), "status": j["status"],
                    "requested_by": j.get("requested_by"), "profile": j.get("profile"),
                    "started_at": a, "finished_at": b,
                    "duration": round(b - a) if a is not None and b is not None else None,
                    "model": model_name(raw) if raw else (j.get("model") or None)})
    return out
