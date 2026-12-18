# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Web API over CodeCome's itemdb.

Everything that returns data needs a session. The bind address and port come from
the service unit (run.sh for development: loopback only).
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

import asyncio
import codecs
import json
import re
import time
from urllib.parse import urlsplit
import unicodedata
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import BAD_CODE, LOCKED, MFA_REQUIRED, OK, SESSION_TTL, Auth
from .itemdb import STATUSES, FindingNotFound, InvalidFindingId, ItemDB, validate_id, ID_RE
from .ledger import GROUPS, Ledger
from .audit_view import build_audit, build_phase, models_used, project_name, run_record
from . import detections, owasp, sarif
from .docs import DocError, Docs, md_tree, read_safe
from . import __version__, accounts, accounts_api, apikeys, archive_store, assigned, oneshot, updates, uploads
from .archive import has_content
from .project_cfg import ProjectNameError, clean_name as clean_project_name
from .gates import BLOCKING, GateRunner, launch_reasons, src_has_code, workspace_extras
from .jobs import ACTIONS, COSTED_ACTIONS, DETECT_NEEDS, FINAL, DuplicateJob, InvalidJob, JobDB, build_argv
from .profiles import Profiles, ProfileError
from .providers import Providers, ProviderError
from .settings import Settings, SettingsError, validate as validate_settings

BASE = Path(__file__).resolve().parent.parent
CODECOME_ROOT = Path(os.environ.get("CODECOME_ROOT", "/opt/CodeCome"))
DATA_DIR = Path(os.environ.get("CODECOME_DATA", BASE / "data"))

app = FastAPI(title="CodeCome Web", docs_url=None, redoc_url=None, openapi_url=None)
db = ItemDB(CODECOME_ROOT)
docs = Docs(CODECOME_ROOT)
auth = Auth.from_env(DATA_DIR)
jobs = JobDB(DATA_DIR / "jobs.db")
SECRETS_DIR = DATA_DIR / "secrets"  # one-shot passwords for the worker (app/oneshot.py)
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "config" / "mock" / "sample-src"  # shipped with the code
UPLOADS_DIR = DATA_DIR / "uploads"  # archives waiting for the worker to extract them into src/
ARCHIVES_DIR = Path(os.environ.get("CODECOME_ARCHIVES", "/opt/codecome-archives"))  # written by the worker only
UPLOAD_MAX = int(os.environ.get("CODECOME_UPLOAD_MAX_MB", "500")) * 1024 * 1024
KEY_WAIT = float(os.environ.get("CODECOME_KEY_WAIT", "5"))  # seconds a settings request waits for the worker
gates = GateRunner(CODECOME_ROOT)
ledger = Ledger(DATA_DIR / "ledger.db", readonly=True)  # only the worker writes it
LANGS = ("en", "es", "de", "fr", "ca", "gl", "eu")  # closed list: a locale file name is never built from request text
settings = Settings(DATA_DIR / "settings.json")
providers = Providers(Path(os.environ.get("CODECOME_PROVIDERS", BASE / "config" / "providers.json")))
profiles = Profiles(Path(os.environ.get("CODECOME_PROFILES", BASE / "config" / "profiles.json")), settings, LANGS,
                    providers=providers)
# Administrators named by the installation (codecome-web.service). Until roles are managed from the
# web, unset = any signed-in user (single-team install). See app/accounts.py.
ADMINS = {u.strip() for u in os.environ.get("CODECOME_ADMINS", "").split(",") if u.strip()}
LOG_DIR = DATA_DIR / "logs"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def api_error(status: int, code: str, /, **params) -> HTTPException:
    """Errors carry a stable code; the UI translates them into the chosen language."""
    return HTTPException(status_code=status, detail={"code": code, "params": params})


LOCALES = Path(__file__).with_name("locales")


@app.get("/api/ui")
def ui_config():
    """Public (the login page needs it): only the default language and the list of languages."""
    return {"default_lang": profiles.default_lang() or "en", "langs": list(LANGS)}


@app.get("/locales/{lang}.json")
def locale(lang: str):
    if lang not in LANGS:  # closed list: a path is never built from request text
        raise api_error(404, "locale_not_found")
    return JSONResponse(json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8")))


def _fold(s: str) -> str:
    """lowercase, accent-stripped: for comparing a typed challenge answer, not for display."""
    s = unicodedata.normalize("NFKD", s.strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _today_day_names() -> set[str]:
    """Emergency Stop's confirmation challenge (docs/TODO.md): today's day-of-week name, in any
    UI language - the server re-checks it independently of the client, from the same locales/
    files it already serves, so there is only one place the translations live."""
    idx = datetime.now().isoweekday() % 7  # Mon=1..Sun=7 -> Sun=0..Sat=6, matching JS Date.getDay()
    names = set()
    for lang in LANGS:
        try:
            data = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
        except OSError:
            continue
        name = data.get(f"day.{idx}")
        if name:
            names.add(_fold(name))
    return names


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    # No inline code anywhere in the front end, so no 'unsafe-inline'.
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    return resp


def require_user(request: Request) -> str:
    user = auth.read_token(request.cookies.get(auth.cookie))
    if not user:
        raise api_error(401, "not_authenticated")
    return user


class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    code: str | None = Field(default=None, max_length=32)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.post("/api/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    result = auth.verify(ip, body.username, body.password, body.code)
    if result != OK:
        if result != MFA_REQUIRED:
            accounts_api.log.warning("sign-in refused (%s): user=%r ip=%s", result, body.username, ip)
        if result == LOCKED:
            raise api_error(429, "too_many_attempts")
        raise api_error(401, {MFA_REQUIRED: "mfa_required", BAD_CODE: "bad_code"}.get(result, "bad_credentials"))
    response.set_cookie(
        auth.cookie, auth.make_token(body.username), max_age=SESSION_TTL,
        httponly=True, samesite="strict", secure=auth.secure_cookie, path="/",
    )
    accounts_api.log.warning("signed in: user=%s ip=%s", body.username, ip)
    return {"user": body.username}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth.revoke(request.cookies.get(auth.cookie))
    response.delete_cookie(auth.cookie, path="/", secure=auth.secure_cookie, httponly=True, samesite="strict")
    return {"ok": True}


protected = APIRouter(prefix="/api", dependencies=[Depends(require_user)])


@protected.get("/findings")
def list_findings(status: str | None = Query(default=None)):
    if status is not None and status not in STATUSES:
        raise api_error(400, "invalid_status")
    return {
        "counts": db.counts(),
        "findings": [f.summary() for f in db.list_findings(status)],
    }


@protected.get("/findings/{finding_id}")
def get_finding(finding_id: str):
    try:
        d = db.get_finding(finding_id).detail()
        # The body is agent-written markdown: send it as the same safe tree as the report.
        d["tree"] = md_tree(d.get("body") or "")
        d["has_recording"] = finding_id in docs.recordings()
        d["has_cast"] = docs.has_cast(finding_id)
        d["marks"] = {ph: m for (f, ph), m in jobs.marks().items() if f == finding_id}
        return d
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    except DocError as e:  # CC-0004: an oversized agent-written body must not 500 the view
        raise api_error(422, e.code)


def _run_record() -> list[dict]:
    # Read the provider names once; an unreadable providers file must not take the report down with it.
    try:
        names = providers.opencode_names()
    except ProviderError:
        names = {}

    def name(raw: str) -> str:
        prov, _, model = raw.partition("/")
        return f"{names.get(prov, prov)}/{model}" if model else raw
    return run_record(jobs.list_jobs(None), name)


def _run_record_md() -> bytes:
    """The run record as a Markdown table at the end of a downloaded report, times with their UTC offset."""
    rows = _run_record()
    if not rows:
        return b""
    cell = lambda v: re.sub(r"[|\r\n]+", " ", str(v if v not in (None, "") else "-"))  # noqa: E731
    iso = lambda ts: "-" if ts is None else datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")  # noqa: E731
    out = ["", "", "## Run record (written by CodeCome Web, not by the model)", "",
           "| Job | Phase | Finding | Status | By | Started | Finished | Seconds | Profile | Model |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append("| " + " | ".join(cell(v) for v in (
            r["job"], r["action"], r["finding"], r["status"], r["requested_by"], iso(r["started_at"]),
            iso(r["finished_at"]), r["duration"], r["profile"], r["model"])) + " |")
    return ("\n".join(out) + "\n").encode("utf-8")


def _owasp() -> dict:
    """The findings under each OWASP category: the same ones the SARIF file carries."""
    groups = {code: [] for code, _ in owasp.CATEGORIES}
    unmapped, seen = [], set()
    for f in sorted(db.list_findings(), key=lambda f: f.id):
        if f.status not in sarif.DEFAULT_STATUSES or f.id in seen or not ID_RE.fullmatch(f.id):
            continue
        seen.add(f.id)
        entry = {"id": f.id, "title": sarif.clean(f.meta.get("title"), 300),
                 "severity": sarif.clean(f.meta.get("severity"), 20), "status": f.status}
        for code in (codes := owasp.categorize(f.meta.get("cwe"))):
            groups[code].append(entry)
        if not codes:
            unmapped.append(entry)
    return {"edition": owasp.EDITION, "unmapped": unmapped,
            "categories": [{"code": c, "name": n, "findings": groups[c]} for c, n in owasp.CATEGORIES]}


def _owasp_md() -> bytes:
    data = _owasp()
    cell = lambda v: re.sub(r"[|\r\n]+", " ", v)  # noqa: E731
    ids = lambda found: cell(", ".join(x["id"] for x in found)) or "-"  # noqa: E731
    out = ["", "", f"## OWASP Top 10:{data['edition']} by CWE (added by CodeCome Web, not by the model)", "",
           "| Category | Findings |", "|---|---|"]
    out += [f"| {c['code']} {c['name']} | {ids(c['findings'])} |" for c in data["categories"]]
    out += [f"| Without a listed CWE | {ids(data['unmapped'])} |"] if data["unmapped"] else []
    out += ["", "Grouped from each finding's CWE using the lists OWASP publishes (CC BY 3.0). A category without "
                "findings was not evaluated: this is not a statement of coverage or compliance.", ""]
    return "\n".join(out).encode("utf-8")


def _assumed_md(finding: str | None = None) -> bytes:
    """What was accepted without proof, added to a downloaded document: the decision lives in the web,
    CodeCome's own markdown knows nothing of it."""
    marks = [(f, ph, m) for (f, ph), m in sorted(jobs.marks().items()) if finding in (None, f)]
    if not marks:
        return b""
    out = ["", "", "## Accepted without proof (added by CodeCome Web)", ""]
    for f, ph, m in marks:
        day = time.strftime("%Y-%m-%d", time.localtime(m["at"]))
        out += [f"- {f}, phase {ph}, accepted by {m['by']} on {day}. Reason:", ""]
        out += ["  > " + line for line in (m.get("reason") or "").splitlines()] + [""]
    return "\n".join(out).encode("utf-8")


def _audit_id(slug: str) -> str:
    """What tells one audit's CC-0001 from another's: the project and when its first phase 1 was asked
    for (any other job of this audit when no phase 1 was run from the web)."""
    rows = jobs.list_jobs(None, action="phase-1") or [j for j in jobs.list_jobs(None) if j["action"] in ACTIONS]
    starts = [j["created_at"] for j in rows]
    return f"{slug}/{int(min(starts)) if starts else 0}"


@protected.get("/findings.sarif")
def get_sarif(status: str | None = Query(default=None, max_length=100)):
    wanted = sarif.DEFAULT_STATUSES
    if status is not None:
        wanted = tuple(status.split(","))
        if not all(s in STATUSES for s in wanted):
            raise api_error(400, "invalid_status")
    project = project_name(CODECOME_ROOT) or "codecome"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", project).strip("-") or "codecome"
    log = sarif.build(db.list_findings(), CODECOME_ROOT, version=__version__, category=slug,
                      audit_id=_audit_id(slug), marks=jobs.marks(), statuses=wanted)
    return Response(json.dumps(log, indent=2, allow_nan=False), media_type="application/sarif+json", headers={
        "Content-Disposition": f'attachment; filename="{slug}-codecome.sarif"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@protected.get("/findings/{finding_id}/finding.md")
def get_finding_md(finding_id: str):
    try:
        name, data = db.raw_finding(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    # Download only (attachment), never rendered by the browser: it is agent-written text.
    return Response(data + _assumed_md(finding_id), media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]+", "-", name)}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@protected.get("/findings/{finding_id}/detections")
def get_detections(finding_id: str):
    """The finding's detection rules and how their last writing went."""
    try:
        f = db.get_finding(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    last = next(iter(jobs.list_jobs(None, action="detect", finding=f.id)), None)
    job = None
    if last:
        job = {"id": last["id"], "status": last["status"], "finished_at": last["finished_at"],
               "error": last["error"] if last["status"] == "failed" else None}
    return {"allowed": f.status in DETECT_NEEDS, "job": job,
            "result": detections.read_result(CODECOME_ROOT, f.id)}


@protected.get("/findings/{finding_id}/detections/rules.yar")
def get_detection_rules(finding_id: str):
    try:
        f = db.get_finding(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    data = detections.rules_bytes(CODECOME_ROOT, f.id)
    if data is None:
        raise api_error(404, "detect_no_rules")
    # Download only: written by a model, never rendered by the browser.
    return Response(data, media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{f.id}.yar"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@protected.get("/report")
def get_report():
    try:
        r = docs.report()
        r["assumed"] = {f: {"phase": ph, **m} for (f, ph), m in sorted(jobs.marks().items())}
        r["assumed_list"] = [{"finding": f, "phase": ph, **m} for (f, ph), m in sorted(jobs.marks().items())]
        r["project"] = project_name(CODECOME_ROOT)
        r["run_record"] = _run_record()
        r["owasp"] = _owasp()
        return r
    except DocError as e:
        raise api_error(404 if e.code == "doc_not_found" else 422, e.code)


@protected.get("/report.md")
def get_report_md():
    try:
        data = docs.report_raw()
    except DocError as e:
        raise api_error(404 if e.code == "doc_not_found" else 422, e.code)
    # Download only (attachment), never rendered by the browser: it is agent-written text.
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", project_name(CODECOME_ROOT) or "codecome").strip("-") or "codecome"
    return Response(data + _assumed_md() + _owasp_md() + _run_record_md(), media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}-report.md"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@protected.get("/findings/{finding_id}/recording")
def get_cast(finding_id: str):
    try:
        return docs.recording_cast(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except DocError as e:
        raise api_error(404 if e.code == "doc_not_found" else 422, e.code)


@protected.get("/findings/{finding_id}/recording.gif")
def get_recording(finding_id: str):
    try:
        data = docs.recording_gif(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except DocError as e:
        raise api_error(404 if e.code == "doc_not_found" else 422, e.code)
    # Agent-written bytes: fixed type, no sniffing, never a document.
    return Response(data, media_type="image/gif", headers={
        "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline", "Cache-Control": "no-store"})


def _can_edit(user: str) -> bool:
    return accounts.is_admin(auth.store, user, ADMINS)


def _mine(user: str) -> dict | None:
    """For somebody who is not an administrator: their profile, what is wrong with it, and whether the
    audit is the sample (which runs with Mock). None for administrators."""
    if _can_edit(user):
        return None
    name = auth.store.profile(user)
    return {"name": name, "problem": assigned.problem(profiles, name),
            "sample": assigned.is_sample(CODECOME_ROOT, SAMPLE_DIR)}


def _launch_choice(user: str, profile: str | None, model: str | None, own: bool | None = None) -> tuple[str, str | None]:
    """Profile and model override of a launch. Which profile and model is an administrator's decision:
    for the rest it is the profile they were given, whatever the request says. On the sample they also choose:
    Mock, unless `own` asks for a real audit with that profile. `own` False is "I chose Mock": refused if
    the audit is no longer the sample, rather than run with real models."""
    mine = _mine(user)
    if mine is None:
        return profiles.resolve(profile), model
    if mine["problem"]:
        raise api_error(403, "no_profile_assigned")
    if profile is not None and profile != mine["name"]:
        raise api_error(403, "profile_forbidden")
    if model is not None:  # CC-0006: a crafted request, the page never sends one
        raise api_error(403, "model_forbidden")
    if own is False and not mine["sample"]:
        raise api_error(409, "sample_changed")
    return mine["name"], assigned.MOCK_MODEL if mine["sample"] and not own else None


def _as_seen_by(user: str, prof: dict) -> dict:
    """The profiles as they apply to this person: theirs as the active one, Mock picks on the sample."""
    mine = _mine(user)
    if mine is None or mine["problem"]:
        return prof
    entries = prof["profiles"]
    if mine["sample"]:
        entries = [{**p, "phase_models": {k: assigned.MOCK_MODEL for k in p["phase_models"]}}
                   if p["name"] == mine["name"] else p for p in entries]
    return {**prof, "default": mine["name"], "profiles": entries}


@protected.get("/settings")
def get_settings(user: str = Depends(require_user)):
    try:
        view = profiles.admin_view()
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    raw = settings.read_raw()
    providers_raw = providers.admin_view()["providers"]
    provider_key_names = {apikeys.provider_key_name(p["id"]): p["id"] for p in providers_raw if p["kind"] != "mock"}
    provider_status = _api_key_status(provider_key_names) if provider_key_names else {}
    providers_view = [{**p, "api_key": provider_status.get(apikeys.provider_key_name(p["id"]), {"set": False})}
                      if p["kind"] != "mock" else p for p in providers_raw]
    if not _can_edit(user):  # no addresses, no key hints: only whether there is one
        providers_view = [{**{k: v for k, v in p.items() if k not in ("base_url", "api_key")},
                           **({"api_key": {"set": p["api_key"]["set"]}} if "api_key" in p else {})}
                          for p in providers_view]
    mine = _mine(user)
    if mine:
        seen = _as_seen_by(user, {"default": view["default_profile"], "profiles": view["profiles"]})
        view = {"default_profile": seen["default"], "profiles": seen["profiles"]}
    return {**view, "my_profile": mine, "can_upload": mine is None or not mine["problem"], "version": __version__, "providers": providers_view, "enabled_models": providers.enabled_models(),
            "langs": list(LANGS), "default_lang": profiles.default_lang() or "en",
            "file_prices": ledger.file_prices() if _can_edit(user) else {},
            "can_edit": _can_edit(user), "updated_by": raw.get("updated_by"), "updated_at": raw.get("updated_at"),
            "src_empty": not src_has_code(CODECOME_ROOT), "upload_max_mb": UPLOAD_MAX // (1024 * 1024),
            "project": project_name(CODECOME_ROOT), "archive_confirm": _archive_confirm(),
            "archive_min_password": ARCHIVE_MIN_PW}


SYSTEMD_UNITS = ("codecome-web.service", "codecome-worker.service")  # install.sh never names them anything else


def _read_manifest() -> dict:
    """install.sh's own record (written once, read here and by upgrade/uninstall) - the only
    place WORKER_USER, the shared group, the configured host/port etc. are written down; the web
    process has no other way to know them. Best-effort: a dev checkout or a non-standard install
    simply has no manifest, and the System panel shows "—" for whatever it is missing."""
    try:
        text = (BASE / ".install-manifest").read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k] = v
    return out


def _api_key_status(names) -> dict:
    """The web never reads a key back - only the masked summary from the last `set`/`delete`
    maintenance job that actually succeeded for each of the given (never request-controlled) key
    names - either the System card's fixed `apikeys.ALLOWED_KEYS`, or a profile's own derived one."""
    names = set(names)
    out: dict = {}
    for j in jobs.key_history():
        r = j.get("result")
        if not r or r.get("name") not in names:
            continue
        out[r["name"]] = {"set": True, "masked": r.get("masked"), "set_at": r.get("set_at")} \
            if j["action"] == "set_api_key" else {"set": False}
    return {k: out.get(k, {"set": False}) for k in names}


@protected.get("/system")
def get_system(user: str = Depends(require_user)):
    """Read-only "install-time" facts (docs/TODO.md 'Admin view'): changing any of these needs
    root and a service restart, so the web only ever shows them, never edits them."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    m = _read_manifest()
    try:
        web_user = pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError):
        web_user = None
    return {"codecome_root": str(CODECOME_ROOT), "data_dir": str(DATA_DIR), "archives_dir": str(ARCHIVES_DIR),
            "prefix": m.get("PREFIX") or str(BASE), "web_user": web_user, "worker_user": m.get("WORKER_USER"),
            "group": m.get("GROUP"), "host": m.get("HOST"), "port": m.get("PORT"), "tls_dir": m.get("TLS_DIR"),
            "version": m.get("VERSION"), "installed_at": m.get("INSTALLED_AT"), "units": list(SYSTEMD_UNITS),
            "api_keys": _api_key_status(apikeys.ALLOWED_KEYS)}


def same_origin(request: Request) -> None:
    """Extra CSRF defence on the actions that change things."""
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise api_error(403, "origin_not_allowed")


class ApiKeyBody(BaseModel):
    name: str = Field(max_length=64)
    value: str = Field(max_length=apikeys.MAX_VALUE)


@protected.post("/system/api-key", dependencies=[Depends(same_origin)], status_code=201)
def set_api_key(body: ApiKeyBody, user: str = Depends(require_user)):
    """The value travels as a one-shot secret, same as an archive password: never in the job row,
    never logged, read exactly once by the worker (app/apikeys.py)."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if body.name not in apikeys.ALLOWED_KEYS:
        raise api_error(400, "api_key_name_invalid")
    if _CTRL.search(body.value):
        raise api_error(400, "api_key_invalid")
    name = oneshot.put(SECRETS_DIR, body.value.encode("utf-8"))
    try:
        job_id = jobs.enqueue_maintenance("set_api_key", user, secret=name, params={"name": body.name})
    except (DuplicateJob, InvalidJob) as e:
        oneshot.discard(SECRETS_DIR, name)
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


@protected.delete("/system/api-key/{key_name}", dependencies=[Depends(same_origin)], status_code=201)
def delete_api_key(key_name: str, user: str = Depends(require_user)):
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if key_name not in apikeys.ALLOWED_KEYS:
        raise api_error(400, "api_key_name_invalid")
    try:
        job_id = jobs.enqueue_maintenance("delete_api_key", user, params={"name": key_name})
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


def _upload_allowed(user: str) -> None:
    mine = _mine(user)
    if mine and mine["problem"]:
        raise api_error(403, "no_profile_assigned")
    if src_has_code(CODECOME_ROOT):
        raise api_error(409, "src_not_empty")
    active = next((j for j in jobs.list_jobs(None) if j["status"] in ("queued", "running")), None)
    if active:
        raise api_error(409, "jobs_active", id=active["id"], action=active["action"])


@protected.put("/upload", dependencies=[Depends(same_origin)], status_code=201)
async def put_upload(request: Request, user: str = Depends(require_user)):
    """Raw body (application/octet-stream), streamed to disk with a hard cap: never in memory."""
    _upload_allowed(user)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > UPLOAD_MAX:
        raise api_error(413, "upload_too_large", max_mb=UPLOAD_MAX // (1024 * 1024))
    try:
        upload_id, size = await uploads.receive(request.stream(), UPLOADS_DIR, UPLOAD_MAX)
    except uploads.UploadError as e:
        raise api_error(e.status, e.code, **e.params)
    uploads.clear(UPLOADS_DIR, keep=upload_id)  # only one pending upload at a time
    return {"id": upload_id, "size": size}


@protected.get("/sample.zip")
def download_sample():
    """The sample's source, to look at it and then upload it to audit it with a real model."""
    try:
        raw = uploads.sample_zip(SAMPLE_DIR)
    except uploads.UploadError as e:
        raise api_error(e.status, e.code, **e.params)
    return Response(raw, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="codecome-sample.zip"'})


@protected.post("/upload/sample", dependencies=[Depends(same_origin)], status_code=201)
def upload_sample(user: str = Depends(require_user)):
    """The bundled sample project as a pending upload, so a first try needs no archive of your own.
    Extracted by the worker through the normal /upload/{id}/extract step."""
    _upload_allowed(user)
    try:
        upload_id, size = uploads.make_sample(SAMPLE_DIR, UPLOADS_DIR)
    except uploads.UploadError as e:
        raise api_error(e.status, e.code, **e.params)
    uploads.clear(UPLOADS_DIR, keep=upload_id)
    return {"id": upload_id, "size": size}


class ExtractBody(BaseModel):
    password: str | None = Field(default=None, max_length=1024)
    project: str = Field(max_length=200)  # name of the NEW audit (codecome.yml project.name)


@protected.post("/upload/{upload_id}/extract", dependencies=[Depends(same_origin)], status_code=201)
def extract_upload(upload_id: str, body: ExtractBody, user: str = Depends(require_user)):
    _upload_allowed(user)
    try:
        part = uploads.path_of(UPLOADS_DIR, upload_id)
    except uploads.UploadError as e:
        raise api_error(e.status, e.code)
    if not part.is_file():
        raise api_error(404, "upload_not_found")
    try:
        project = clean_project_name(body.project)
    except ProjectNameError as e:
        raise api_error(400, e.code)
    name = oneshot.put(SECRETS_DIR, body.password.encode("utf-8")) if body.password else None
    try:
        job_id = jobs.enqueue_maintenance("upload", user, target=upload_id, secret=name, params={"project": project})
    except (DuplicateJob, InvalidJob) as e:
        oneshot.discard(SECRETS_DIR, name)
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


ARCHIVE_MIN_PW = 12
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _archive_confirm() -> str:
    """What the admin must type to archive: the project name (or "codecome" without one)."""
    return project_name(CODECOME_ROOT) or "codecome"


class ArchiveBody(BaseModel):
    confirm: str = Field(max_length=200)
    password: str = Field(max_length=1024)


@protected.post("/archive", dependencies=[Depends(same_origin)], status_code=201)
def archive_audit(body: ArchiveBody, user: str = Depends(require_user)):
    """Archive & reset: the worker encrypts everything, verifies it and only then empties src/,
    itemdb/ and runs/. The password is never stored: lost password = unreadable archive."""
    if not _can_edit(user):
        raise api_error(403, "archive_forbidden")
    if body.confirm.strip() != _archive_confirm():
        raise api_error(400, "archive_confirm_mismatch")
    if len(body.password) < ARCHIVE_MIN_PW:
        raise api_error(400, "password_too_short", min=ARCHIVE_MIN_PW)
    if _CTRL.search(body.password):
        raise api_error(400, "password_invalid")
    name = oneshot.put(SECRETS_DIR, body.password.encode("utf-8"))
    try:
        job_id = jobs.enqueue_maintenance("archive", user, secret=name)
    except (DuplicateJob, InvalidJob) as e:
        oneshot.discard(SECRETS_DIR, name)
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


@protected.get("/archives")
def list_archives(user: str = Depends(require_user)):
    """The Archive screen: the unencrypted cards only (never the content)."""
    return {"archives": archive_store.list_archives(ARCHIVES_DIR), "can_download": _can_edit(user),
            "can_rescue": _can_edit(user), "can_delete": _can_edit(user),
            "workspace_empty": not has_content(CODECOME_ROOT)}


@protected.get("/archives/{archive_id}/file")
def download_archive(archive_id: str, user: str = Depends(require_user)):
    # Admins only: even encrypted, a copy can be attacked offline with password guesses.
    if not _can_edit(user):
        raise api_error(403, "archive_forbidden")
    try:
        path = archive_store.encrypted_file(ARCHIVES_DIR, archive_id)
    except archive_store.StoreError as e:
        raise api_error(e.status, e.code)
    return FileResponse(path, media_type="application/octet-stream", filename=path.name,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


class ResetBody(BaseModel):
    confirm: str = Field(max_length=200)
    understood: bool = False


@protected.post("/reset", dependencies=[Depends(same_origin)], status_code=201)
def reset_audit(body: ResetBody, user: str = Depends(require_user)):
    """Empty the workspace WITHOUT an archive: everything the audit produced is deleted for good."""
    if not _can_edit(user):
        raise api_error(403, "archive_forbidden")
    if body.confirm.strip() != _archive_confirm():
        raise api_error(400, "archive_confirm_mismatch")
    if not body.understood:
        raise api_error(400, "reset_not_confirmed")
    if not has_content(CODECOME_ROOT):
        raise api_error(409, "nothing_to_reset")
    try:
        job_id = jobs.enqueue_maintenance("reset", user)
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


class RescueBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


@protected.post("/archives/{archive_id}/rescue", dependencies=[Depends(same_origin)], status_code=201)
def rescue_archive(archive_id: str, body: RescueBody, user: str = Depends(require_user)):
    """Bring an archived audit back into an EMPTY workspace (the worker decrypts, checks every
    entry and the manifest, then moves it in place). The archive itself is kept."""
    if not _can_edit(user):
        raise api_error(403, "archive_forbidden")
    try:
        archive_store.encrypted_file(ARCHIVES_DIR, archive_id)
    except archive_store.StoreError as e:
        raise api_error(e.status, e.code)
    if has_content(CODECOME_ROOT):
        raise api_error(409, "workspace_not_empty")
    if _CTRL.search(body.password):
        raise api_error(400, "password_invalid")
    name = oneshot.put(SECRETS_DIR, body.password.encode("utf-8"))
    try:
        job_id = jobs.enqueue_maintenance("rescue", user, target=archive_id, secret=name)
    except (DuplicateJob, InvalidJob) as e:
        oneshot.discard(SECRETS_DIR, name)
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


class DeleteArchiveBody(BaseModel):
    confirm: str = Field(max_length=200)


@protected.delete("/archives/{archive_id}", dependencies=[Depends(same_origin)], status_code=201)
def delete_archive(archive_id: str, body: DeleteArchiveBody, user: str = Depends(require_user)):
    """Permanently remove an archive from the store (the worker deletes the two files). Never
    touches the workspace or the jobs/ledger history, which stay as a record."""
    if not _can_edit(user):
        raise api_error(403, "archive_forbidden")
    try:
        archive_store.encrypted_file(ARCHIVES_DIR, archive_id)
    except archive_store.StoreError as e:
        raise api_error(e.status, e.code)
    if body.confirm.strip() != archive_id:
        raise api_error(400, "archive_confirm_mismatch")
    try:
        job_id = jobs.enqueue_maintenance("delete_archive", user, target=archive_id)
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


class JobBody(BaseModel):
    action: str = Field(max_length=16)
    finding: str | None = Field(default=None, max_length=16)
    profile: str | None = Field(default=None, max_length=60)  # app/profiles.py NAME_RE
    model: str | None = Field(default=None, max_length=141)  # a "provider_id/model" combo, never a raw CODECOME_MODEL
    own: bool | None = None  # on the sample: True = one's own profile, False = Mock; not sent elsewhere


@protected.post("/jobs", dependencies=[Depends(same_origin)], status_code=201)
def create_job(body: JobBody, user: str = Depends(require_user)):
    try:
        profile, chosen = _launch_choice(user, body.profile, body.model, body.own)
        build_argv(body.action, body.finding)  # validates action and id before anything runs
        model = profiles.check_model(chosen, body.action)
        profiles.env(profile, body.action, model)  # every phase needs its own model, chosen and available
        # D5: the UI is not the only guardian. Structural problems that `enqueue` already reports with
        # their own codes (wrong finding state, duplicate) pass through; the rest blocks here.
        reasons = launch_reasons(body.action, body.finding, root=CODECOME_ROOT, jobs=jobs.list_jobs(None),
                                 itemdb=db, gates=gates)
        # `finding_busy` fires when a DIFFERENT job for this finding is still `running`/`queued` at
        # the instant we snapshotted the job list - including the last few milliseconds before that
        # job's own status flips to `done` (CodeCome writes the new finding status to itemdb slightly
        # before the job row closes). That window is sub-second and self-resolving, so a launch right
        # at the handoff gets an avoidable 409 instead of just working a moment later. Retry briefly
        # on that one specific, narrow case before giving up - never for a genuinely still-busy job.
        tries = 0
        while [r["code"] for r in reasons] == ["finding_busy"] and tries < 3:
            time.sleep(0.15)
            tries += 1
            reasons = launch_reasons(body.action, body.finding, root=CODECOME_ROOT, jobs=jobs.list_jobs(None),
                                     itemdb=db, gates=gates)
        if any(r["code"] in BLOCKING for r in reasons):
            raise api_error(409, "launch_blocked", reasons=reasons)
        job_id = jobs.enqueue(body.action, body.finding, user, db, profile, model)
    except DuplicateJob as e:
        raise api_error(409, e.code, **e.params)
    except (ProfileError, ProviderError) as e:
        raise api_error(400, e.code, **e.params)
    except (InvalidJob, InvalidFindingId) as e:
        raise api_error(400, getattr(e, "code", "invalid_finding_id"), **getattr(e, "params", {}))
    return {"id": job_id}


class DetectBody(BaseModel):
    profile: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=105)
    own: bool | None = None


@protected.post("/findings/{finding_id}/detect", dependencies=[Depends(same_origin)], status_code=201)
def create_detection(finding_id: str, body: DetectBody, user: str = Depends(require_user)):
    """Queues the writing and testing of detection rules for a proven finding (app/detect.py). It spends
    model money, like a phase, and profile and model are admin decisions here too."""
    try:
        profile, chosen = _launch_choice(user, body.profile, body.model, body.own)
        model = profiles.check_model(chosen, "phase-5")
        if db.get_finding(finding_id).status not in DETECT_NEEDS:
            raise api_error(409, "detect_finding_state")
        job_id = jobs.enqueue_maintenance("detect", user, finding=finding_id, profile=profile, model=model)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    except DuplicateJob as e:
        raise api_error(409, e.code, **e.params)
    except ProfileError as e:
        raise api_error(400, e.code, **e.params)
    return {"id": job_id}


def _model_lock() -> dict | None:
    """While a phase is queued or running, what it launches with stays as it is (user, 2026-12-04):
    the active profile, the profiles of those jobs, and every model and provider they use."""
    runs = jobs.model_jobs()
    if not runs:
        return None
    prof = profiles.public()
    names = {prof["default"], *(j["profile"] or prof["default"] for j in runs)}
    combos = {j["model"] for j in runs if j["model"]}
    for p in prof["profiles"]:
        if p["name"] in names:
            combos.update(p["phase_models"].values())
    first = runs[0]
    return {"id": first["id"], "action": first["action"], "profiles": names, "combos": combos}


def _refuse_active(name: str) -> None:
    """Disabling or deleting the active profile would leave another one (often the demo) in its place
    without anybody choosing it: another one has to be made active first."""
    try:
        active = profiles.public()["default"]
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    if name == active:
        raise api_error(409, "profile_active", name=name)


def _refuse_locked(*, profile: str | None = None, model: str | None = None, provider: str | None = None,
                   switching: bool = False) -> None:
    try:
        lock = _model_lock()
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    if lock and (switching or profile in lock["profiles"] or model in lock["combos"]
                 or any(c.partition("/")[0] == provider for c in lock["combos"])):
        raise api_error(409, "models_locked", id=lock["id"])


@protected.get("/settings/model-lock")
def get_model_lock():
    try:
        lock = _model_lock()
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    # `combos`: the "provider/model" ids the server refuses to change right now, so the editor can say so.
    return {"job": lock and {"id": lock["id"], "action": lock["action"]},
            "combos": sorted(lock["combos"]) if lock else [], "profiles": sorted(lock["profiles"]) if lock else []}


@protected.put("/settings", dependencies=[Depends(same_origin)])
def put_settings(body: dict, user: str = Depends(require_user)):
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    try:
        names = set(profiles.base()["profiles"])
        clean = validate_settings(body, profiles=names, langs=LANGS)
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    except SettingsError as e:
        raise api_error(400, e.code, **e.params)
    stored = settings.read_raw()
    for key, valid in (("active_profile", names), ("default_lang", set(LANGS))):
        if key not in body and stored.get(key) in valid:
            clean[key] = stored[key]
    wanted = clean["active_profile"]
    if "active_profile" in body and wanted and not profiles.base()["profiles"][wanted]["enabled"]:
        raise api_error(400, "profile_disabled", name=wanted)  # it would be ignored now and take over later
    if (wanted or profiles.base()["default"]) != profiles.public()["default"]:
        _refuse_locked(switching=True)
    if "active_profile" in body and wanted:
        picks = next(p["phase_models"] for p in profiles.admin_view()["profiles"] if p["name"] == wanted)
        missing = profiles.missing_phases(picks)
        if missing:
            raise api_error(400, "profile_incomplete", name=wanted, phases=", ".join(missing))
    settings.write(clean, user)
    return get_settings(user)


class ProfileBody(BaseModel):
    enabled: bool = True
    new_name: str | None = Field(default=None, max_length=60)  # same as a profile name (app/profiles.py NAME_RE)
    create: bool = False  # the "Add profile" dialog: refuse an existing name instead of editing that profile
    phase_models: dict[str, str | None] | None = None  # all six, or omitted to keep them


@protected.put("/settings/profiles/{name}", dependencies=[Depends(same_origin)], status_code=201)
def put_profile(name: str, body: ProfileBody, user: str = Depends(require_user)):
    """Add a profile (if `name` is new) or edit its name, enabled flag and per-phase models. Saved
    only with a model for every phase."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if body.create and any(p["name"] == name for p in profiles.admin_view()["profiles"]):
        raise api_error(409, "profile_exists", name=name)
    _refuse_locked(profile=name)
    if not body.enabled:
        _refuse_active(name)
    try:
        if body.new_name and body.new_name != name:
            picks = body.phase_models
            if picks is None:
                picks = next((p["phase_models"] for p in profiles.admin_view()["profiles"] if p["name"] == name), {})
            missing = profiles.missing_phases(picks)
            if missing:  # checked before renaming: nothing is saved half-way
                raise ProfileError("profile_incomplete", name=name, phases=", ".join(missing))
            profiles.rename_profile(name, body.new_name, user)
            old = name
            if any(auth.store.profile(n) == old for n in auth.store.users):
                try:
                    auth.change(lambda raw: accounts.rename_profile(raw, old, body.new_name))
                except (accounts.Refused, OSError) as e:  # both files or neither
                    profiles.rename_profile(body.new_name, old, user)
                    raise api_error(500, e.code if isinstance(e, accounts.Refused) else "users_not_saved")
            name = body.new_name
        profiles.write_profile(name, enabled=body.enabled, phase_models=body.phase_models)
    except ProfileError as e:
        raise api_error(400, e.code, **e.params)
    return get_settings(user)


class PhaseModelBody(BaseModel):
    # the combo travels in the body, not the path, same reasoning as ProviderModelBody above.
    model: str | None = Field(default=None, max_length=141)  # provider id (60) + "/" + model (80)


@protected.put("/settings/profiles/{name}/phases/{phase}", dependencies=[Depends(same_origin)], status_code=201)
def put_phase_model(name: str, phase: str, body: PhaseModelBody, user: str = Depends(require_user)):
    """Assign (or clear, `model: null`) the "<provider_id>/<model>" phase `phase` launches with
    under profile `name` - the "Assigned model per phase" grid (docs/TODO.md)."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    _refuse_locked(profile=name)
    try:
        profiles.set_phase_model(name, phase, body.model)
    except ProfileError as e:
        raise api_error(400, e.code, **e.params)
    return get_settings(user)


@protected.delete("/settings/profiles/{name}", dependencies=[Depends(same_origin)])
def delete_profile(name: str, user: str = Depends(require_user)):
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    _refuse_locked(profile=name)
    _refuse_active(name)
    try:
        profiles.delete_profile(name)
    except ProfileError as e:
        raise api_error(400, e.code, **e.params)
    return get_settings(user)


class ProviderBody(BaseModel):
    kind: str = Field(max_length=16)
    label: str = Field(max_length=60)
    base_url: str | None = Field(default=None, max_length=256)
    api_key: str | None = Field(default=None, max_length=apikeys.MAX_VALUE)  # write-only, see below
    color: str | None = Field(default=None, max_length=16)  # closed palette, Providers.COLORS
    create: bool = False  # the "Add provider" form: refuse an existing id instead of editing that provider
    forget_key: bool = False  # with a new address: drop the stored key instead of typing it again


@protected.put("/settings/providers/{provider_id}", dependencies=[Depends(same_origin)], status_code=201)
def put_provider(provider_id: str, body: ProviderBody, user: str = Depends(require_user)):
    """Add a Provider (if `provider_id` is new) or edit its kind/label/base_url (docs/TODO.md
    'Provider/Profile/Mock design') - its models are managed separately, below. `api_key` is
    write-only exactly like a profile's used to be: it travels as a one-shot secret to the worker,
    which is the only thing that ever writes the actual value; this endpoint only learns and
    passes along WHETHER one was given."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if body.api_key is not None and _CTRL.search(body.api_key):
        raise api_error(400, "api_key_invalid")
    if body.api_key and not body.api_key.strip():
        raise api_error(400, "api_key_invalid")
    known = _provider(provider_id)
    if body.create and known:
        raise api_error(409, "provider_exists", name=provider_id)
    if body.api_key:
        _refuse_if_busy()  # before saving anything: a key that cannot be stored now must not be half-saved
    _refuse_locked(provider=provider_id)
    if not known and not body.api_key and not _shares_key_name(provider_id) and _key_stored(provider_id):
        # A key left under this name by a removed provider is not this one's: it goes before it exists.
        _wait_for_job(_enqueue_key_removal(provider_id, user))
    # The stored key goes to whatever address the provider has: whoever changes the address must
    # know the key (or give it up), or any administrator could have it sent to a server of theirs.
    new_url = body.base_url if body.kind == "local" else None
    rebind = bool(known and new_url and _address(new_url) != _address(known.get("base_url"))
                  and (known.get("has_api_key") or _key_stored(provider_id)))
    if rebind:
        if not body.api_key and not body.forget_key:
            raise api_error(409, "provider_key_rebind")
        try:  # a typo must not cost the key
            providers.check_provider(provider_id, kind=body.kind, label=body.label, base_url=body.base_url,
                                     color=body.color)
        except ProviderError as e:
            raise api_error(400, e.code, **e.params)
        _drop_key(provider_id, user)
    # A shared key name cannot be emptied, so what is stored under it may be the other provider's: this one
    # uses it only once the new key is really there.
    wait_to_use = _shares_key_name(provider_id)

    def save(has_api_key: bool) -> None:
        try:
            providers.write_provider(provider_id, kind=body.kind, label=body.label, base_url=body.base_url,
                                     has_api_key=has_api_key, color=body.color)
        except ProviderError as e:
            raise api_error(400, e.code, **e.params)

    save(False)
    if body.api_key:
        env_name = apikeys.provider_key_name(provider_id)
        secret = oneshot.put(SECRETS_DIR, body.api_key.encode("utf-8"))
        try:
            job_id = jobs.enqueue_maintenance("set_api_key", user, secret=secret, params={"name": env_name})
        except (DuplicateJob, InvalidJob) as e:
            oneshot.discard(SECRETS_DIR, secret)
            raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
        if not wait_to_use:
            save(True)  # only now that the key is on its way to the worker
        _wait_for_job(job_id)
        if wait_to_use and jobs.get(job_id)["status"] == "done":
            save(True)
    return get_settings(user)


def _address(url: str | None) -> str:
    u = urlsplit((url or "").rstrip("/"))
    return u._replace(scheme=u.scheme.lower(), netloc=u.netloc.lower()).geturl()


def _drop_key(provider_id: str, user: str) -> None:
    """Forget a provider's key before its address changes. The stored value must be confirmed gone:
    with the worker down it would still be there, and be sent to the new address once it came back."""
    _refuse_if_busy()
    if not _shares_key_name(provider_id):
        job_id = _enqueue_key_removal(provider_id, user)
        _wait_for_job(job_id)
        if jobs.get(job_id)["status"] != "done":
            jobs.request_cancel(job_id)
            raise api_error(409, "provider_key_pending")
    try:
        providers.forget_api_key(provider_id)
    except ProviderError as e:
        raise api_error(400, e.code, **e.params)


def _provider(provider_id: str) -> dict | None:
    return next((p for p in providers.admin_view()["providers"] if p["id"] == provider_id), None)


def _key_stored(provider_id: str) -> bool:
    name = apikeys.provider_key_name(provider_id)
    return _api_key_status([name])[name]["set"]


def _enqueue_key_removal(provider_id: str, user: str) -> int:
    try:
        return jobs.enqueue_maintenance("delete_api_key", user,
                                        params={"name": apikeys.provider_key_name(provider_id)})
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)


def _refuse_if_busy() -> None:
    active = jobs.active_job()
    if active:
        raise api_error(409, "jobs_active", id=active["id"], action=active["action"])


def _wait_for_job(job_id: int) -> None:
    """Only the worker writes keys, and the page shows what the request answers: give it the moment it
    needs. If it takes longer (or is down) the answer shows the state as it still is."""
    end = time.monotonic() + KEY_WAIT
    while time.monotonic() < end and jobs.get(job_id)["status"] not in FINAL:
        time.sleep(0.1)


def _shares_key_name(provider_id: str) -> bool:
    """Providers created before 1.2.4 may share a key name: then the key is not this one's to delete."""
    name = apikeys.provider_key_name(provider_id)
    return any(apikeys.provider_key_name(p["id"]) == name
               for p in providers.admin_view()["providers"] if p["id"] != provider_id)


@protected.delete("/settings/providers/{provider_id}/api-key", dependencies=[Depends(same_origin)])
def delete_provider_key(provider_id: str, user: str = Depends(require_user)):
    """Remove a provider's stored key, keeping the provider."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if (_provider(provider_id) or {}).get("kind") in (None, "mock"):
        raise api_error(400, "provider_not_found", name=provider_id)
    _refuse_if_busy()
    job_id = None if _shares_key_name(provider_id) else _enqueue_key_removal(provider_id, user)
    try:
        providers.forget_api_key(provider_id)
    except ProviderError as e:
        raise api_error(400, e.code, **e.params)
    if job_id is not None:
        _wait_for_job(job_id)
    return get_settings(user)


def _forget_in_profiles(provider_id: str, model: str | None = None) -> None:
    try:
        profiles.forget_models(provider_id, model)
    except ProfileError as e:  # a broken profiles file: the removal itself is already done
        raise api_error(500, e.code, **e.params)


@protected.delete("/settings/providers/{provider_id}", dependencies=[Depends(same_origin)])
def delete_provider(provider_id: str, user: str = Depends(require_user)):
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    _refuse_locked(provider=provider_id)
    known = _provider(provider_id)
    if known and known["kind"] != "mock" and not _shares_key_name(provider_id):  # its stored key goes with it
        # Queued before the provider goes: if the key cannot be removed now, nothing is removed.
        try:
            jobs.enqueue_maintenance("delete_api_key", user,
                                     params={"name": apikeys.provider_key_name(provider_id)})
        except (DuplicateJob, InvalidJob) as e:
            if known.get("has_api_key") or _key_stored(provider_id):
                raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    try:
        providers.delete_provider(provider_id)
    except ProviderError as e:
        raise api_error(400, e.code, **e.params)
    _forget_in_profiles(provider_id)
    return get_settings(user)


class ModelPrice(BaseModel):
    """USD per million tokens."""
    model_config = ConfigDict(extra="forbid")
    input: float = Field(ge=0, le=1000, allow_inf_nan=False)
    output: float = Field(ge=0, le=1000, allow_inf_nan=False)
    cache_read: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    cache_write: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)


class ProviderModelBody(BaseModel):
    # the model name travels in the body, not the path: real model ids routinely contain "/" or
    # ":" (e.g. "llama3.1:8b", "anthropic/claude-..."), which a path segment can't carry safely.
    name: str = Field(max_length=80)
    label: str | None = Field(default=None, max_length=60)
    enabled: bool = True
    # Local providers: tokens of context the endpoint really serves (Ollama's num_ctx). Omitted = keep.
    context: int | None = Field(default=None, ge=1024, le=2_000_000)
    # Local providers: tokens the model may write in one step (a long file is cut off at this size).
    output: int | None = Field(default=None, ge=256, le=200_000)
    price: ModelPrice | None = None  # omitted = keep, null = remove


@protected.put("/settings/providers/{provider_id}/models", dependencies=[Depends(same_origin)], status_code=201)
def put_provider_model(provider_id: str, body: ProviderModelBody, user: str = Depends(require_user)):
    """Add or edit one model under a Provider (admin only, manual entry for now - auto discovery
    via each provider's own `GET /v1/models`-style endpoint is a later step, docs/TODO.md)."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    _refuse_locked(model=f"{provider_id}/{body.name}")
    try:
        providers.set_model(provider_id, body.name, label=body.label, enabled=body.enabled,
                            context=body.context, output=body.output,
                            **({"price": body.price and body.price.model_dump(exclude_none=True)}
                               if "price" in body.model_fields_set else {}))
    except ProviderError as e:
        raise api_error(409 if e.code == "price_conflict" else 400, e.code, **e.params)
    return get_settings(user)


class ProviderModelNameBody(BaseModel):
    name: str = Field(max_length=80)


@protected.delete("/settings/providers/{provider_id}/models", dependencies=[Depends(same_origin)])
def delete_provider_model(provider_id: str, body: ProviderModelNameBody, user: str = Depends(require_user)):
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    _refuse_locked(model=f"{provider_id}/{body.name}")
    try:
        removed = providers.remove_model(provider_id, body.name)
    except ProviderError as e:
        raise api_error(400, e.code, **e.params)
    if removed:
        _forget_in_profiles(provider_id, body.name)
    return get_settings(user)


@protected.post("/settings/providers/{provider_id}/discover", dependencies=[Depends(same_origin)], status_code=201)
def discover_provider_models(provider_id: str, user: str = Depends(require_user)):
    """Queues a worker-side listing of this provider's own models (docs/TODO.md "Model
    auto-discovery") - the web process never makes the outbound call itself. The job's `result`
    (followed like any other maintenance job) is just candidate ids for the admin to review; none
    of them are added to the provider's own model list until `set_model` is called for each pick."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    if not any(p["id"] == provider_id for p in providers.admin_view()["providers"]):
        raise api_error(400, "provider_not_found", name=provider_id)
    try:
        job_id = jobs.enqueue_maintenance("discover_models", user, params={"provider_id": provider_id})
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


@protected.get("/settings/update")
def get_update(user: str = Depends(require_user)):
    """What the last check found. `newer` is worked out now, so it clears itself after an upgrade."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    found = jobs.last_result("check_update")
    out = {"installed": __version__, "repository": updates.REPOSITORY, "checked_at": None,
           "latest": None, "published": None, "newer": False, "tree": []}
    if found:
        result, when = found
        newer = updates.is_newer(result["latest"], __version__)
        out.update(checked_at=when, latest=result["latest"], published=result["published"], newer=newer,
                   tree=result["tree"] if newer else [])
    return out


@protected.post("/settings/update/check", dependencies=[Depends(same_origin)], status_code=201)
def check_for_update(user: str = Depends(require_user)):
    """Queues the check for the worker. There is no automatic one: only this button."""
    if not _can_edit(user):
        raise api_error(403, "settings_forbidden")
    try:
        job_id = jobs.enqueue_maintenance("check_update", user)
    except (DuplicateJob, InvalidJob) as e:
        raise api_error(409 if isinstance(e, DuplicateJob) else 400, e.code, **e.params)
    return {"id": job_id}


class AssumeBody(BaseModel):
    phase: str = Field(max_length=1)
    reason: str = Field(min_length=1, max_length=2000)  # why it is not proven: required, shown as text


ASSUME_NEEDS = {"4": "PENDING", "5": "CONFIRMED"}


@protected.post("/findings/{finding_id}/assume", dependencies=[Depends(same_origin)])
def assume_finding(finding_id: str, body: AssumeBody, user: str = Depends(require_user)):
    """Accept a finding without validating (4) or exploiting (5) it. Web-side mark only."""
    # CC-0006 (b)/(c), decided 2026-11-29: assuming a finding without proof is an admin decision,
    # same shape as model/profile - an auditor marking their own work "accepted" with no evidence
    # is exactly the gap the finding raised.
    if not _can_edit(user):
        raise api_error(403, "assume_forbidden")
    if body.phase not in ASSUME_NEEDS:
        raise api_error(400, "invalid_phase")
    try:
        f = db.get_finding(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    except FindingNotFound:
        raise api_error(404, "finding_not_found")
    if f.status != ASSUME_NEEDS[body.phase]:
        raise api_error(409, "finding_wrong_state", action=f"phase-{body.phase}", needs=ASSUME_NEEDS[body.phase])
    busy = next((j for j in jobs.list_jobs(None, finding=f.id) if j["status"] in ("queued", "running")), None)
    if busy:
        raise api_error(409, "finding_busy", id=busy["id"])
    reason = "".join(ch for ch in body.reason if ch in "\n\t" or ch.isprintable()).strip()
    if not reason:
        raise api_error(400, "reason_required")
    jobs.set_mark(f.id, body.phase, user, reason)
    return {"ok": True}


@protected.delete("/findings/{finding_id}/assume/{phase}", dependencies=[Depends(same_origin)])
def unassume_finding(finding_id: str, phase: str, user: str = Depends(require_user)):
    # CC-0006 (b)/(c): same admin-only rule as assuming it in the first place.
    if not _can_edit(user):
        raise api_error(403, "assume_forbidden")
    if phase not in ASSUME_NEEDS:
        raise api_error(400, "invalid_phase")
    try:
        validate_id(finding_id)
    except InvalidFindingId:
        raise api_error(400, "invalid_finding_id")
    return {"ok": jobs.clear_mark(finding_id, phase)}


@protected.get("/jobs")
def list_jobs(action: str | None = Query(None, max_length=20), finding: str | None = Query(None, max_length=20),
              status: str | None = Query(None, max_length=20),
              limit: int | None = Query(None, ge=1, le=100000)):
    if action is not None and action not in ACTIONS:
        raise api_error(400, "invalid_action")
    if finding is not None:
        try:
            validate_id(finding)
        except InvalidFindingId:
            raise api_error(400, "invalid_finding_id")
    # No filter: the classic "latest 50". With a filter the caller wants them all unless it asks for less.
    if limit is None and action is None and finding is None and status is None:
        limit = 50
    try:
        prof = profiles.public()
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    return {"actions": list(ACTIONS), "worker": jobs.worker_state(), "jobs": jobs.list_jobs(limit, action=action, finding=finding, status=status),
            "profiles": prof["profiles"], "default_profile": prof["default"], "models": providers.enabled_models()}


@protected.get("/audit/models")
def get_audit_models():
    try:
        prof = profiles.public()
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    return models_used(jobs.list_jobs(None), prof, providers.combo_name)


def _block_launches(node, reason: dict) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("launch"), dict):
            node["launch"] = {"allowed": False, "reasons": [reason]}
        for v in node.values():
            _block_launches(v, reason)
    elif isinstance(node, list):
        for v in node:
            _block_launches(v, reason)


@protected.get("/audit")
def get_audit(user: str = Depends(require_user)):
    try:
        prof = _as_seen_by(user, profiles.public())
        mine = _mine(user)
    except ProfileError as e:
        raise api_error(500, e.code, **e.params)
    view = build_audit(root=CODECOME_ROOT, jobs=jobs.list_jobs(None), itemdb=db, gates=gates, marks=jobs.marks(),
                       worker=jobs.worker_state(), profiles={**prof, "models": providers.enabled_models(),
                                                       "provider_ids": providers.opencode_names()})
    if mine and mine["problem"]:
        _block_launches(view, {"code": "no_profile_assigned", "params": {}})
    # A warning, never a block. The names can be other projects' names: admins only.
    extras = workspace_extras(CODECOME_ROOT)
    view["warnings"] = [{"code": "workspace_extras", "params": {
        "count": len(extras), "names": extras[:20] if _can_edit(user) else []}}] if extras else []
    return view


@protected.get("/phases/{key}")
def get_phase(key: str):
    data = build_phase(key, root=CODECOME_ROOT, jobs=jobs.list_jobs(None))
    if data is None:
        raise api_error(404, "phase_not_found")
    return data


@protected.get("/usage")
def get_usage(project: str | None = Query(None, max_length=200), since: float | None = Query(None, alias="from"),
              until: float | None = Query(None, alias="to"), group: str = Query("phase"),
              real: bool = Query(False), price_as: str | None = Query(None, max_length=100),
              synthetic: bool = Query(False), scope: str = Query("all", pattern="^(all|current)$")):
    """`scope=current`: only the jobs of the audit in the workspace now (archived, discarded and
    other audits' spending stays in the ledger, it just is not this audit's)."""
    if group not in GROUPS:
        raise api_error(400, "invalid_group")
    ids = [j["id"] for j in jobs.list_jobs(None) if j["action"] in COSTED_ACTIONS] if scope == "current" else None
    return ledger.usage(project=project, since=since, until=until, group=group, real=real,
                        price_as=price_as, include_synthetic=synthetic, job_ids=ids, local_ids=providers.local_ids(),
                        prices=providers.prices())


@protected.get("/jobs/{job_id}")
def get_job(job_id: int):
    job = jobs.get(job_id)
    if not job:
        raise api_error(404, "job_not_found")
    live = job.get("live")
    # Age of the last pulse measured on the server (the browser's clock may differ).
    job["live_age"] = round(time.time() - live["t"], 1) if live and job["status"] == "running" else None
    if job["status"] in FINAL:
        # The Journey's phase-end notice (docs/TODO.md) wants the real, priced cost of THIS job -
        # not the agent's own self-reported figure - and only once it is actually finished: never
        # queried on the hot /api/audit poll, only here, on demand.
        if job.get("started_at") and job.get("finished_at"):  # same definition as the Journey's last run
            job["elapsed"] = round(job["finished_at"] - job["started_at"], 1)
        u = ledger.usage(job_ids=[job_id], local_ids=providers.local_ids(), prices=providers.prices())["total"]
        job["unpriced_steps"] = u["unpriced_steps"]
        job["cost"] = round(u["cost"], 4)
        job["cost_uncached"] = round(u["cost_uncached"], 4)
    return {"worker": jobs.worker_state(), "job": job}


class CancelBody(BaseModel):
    challenge: str = Field(max_length=64)


@protected.post("/jobs/{job_id}/cancel", dependencies=[Depends(same_origin)])
def cancel_job(job_id: int, body: CancelBody, user: str = Depends(require_user)):
    # CC-0006 (b)/(c), decided 2026-11-29, REVISED 2026-11-30 for Emergency Stop: the user who
    # launched a job may stop their own run; stopping someone else's job stays an admin decision.
    job = jobs.get(job_id)
    if not job:
        raise api_error(404, "job_not_found")
    if not _can_edit(user) and job["requested_by"] != user:
        raise api_error(403, "cancel_forbidden")
    # Emergency Stop's own confirmation gate (docs/TODO.md): re-checked here so a bare API call
    # can't skip the UI's countdown-and-challenge step, not as an authorization boundary.
    if _fold(body.challenge) not in _today_day_names():
        raise api_error(422, "challenge_wrong")
    # A key job runs in its turn, whoever asks: what Settings shows (and where a stored key is sent)
    # counts on a queued removal or replacement happening before anything queued after it.
    if job["action"] in ("set_api_key", "delete_api_key"):
        raise api_error(409, "cancel_key_job")
    name = jobs.secret_name(job_id)  # read before: a queued maintenance job never gets to take it
    if not jobs.request_cancel(job_id):
        raise api_error(409, "job_not_active")
    if name and (jobs.get(job_id) or {}).get("status") == "cancelled":
        oneshot.discard(SECRETS_DIR, name)
    return {"ok": True}


def _log_file(job: dict) -> Path | None:
    """Only a log living inside LOG_DIR is served (never a path from the user)."""
    if not job.get("log_path"):
        return None
    p = Path(job["log_path"]).resolve()
    try:
        p.relative_to(LOG_DIR.resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


async def _log_stream(request: Request, job_id: int, offset: int):
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    while not await request.is_disconnected():
        if not auth.read_token(request.cookies.get(auth.cookie)):
            return  # signed out or revoked while the log was open
        job = jobs.get(job_id)  # state first, then the file: if it has finished, the log is complete
        if not job:
            return
        data = b""
        path = _log_file(job)
        if path:
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read(65536)
        if data:
            offset += len(data)
            text = ANSI_RE.sub("", dec.decode(data))
            yield f"id: {offset}\nevent: log\ndata: {json.dumps(text)}\n\n"
            continue
        if job["status"] in FINAL:
            yield "event: end\ndata: {}\n\n"
            return
        await asyncio.sleep(0.5)


@protected.get("/jobs/{job_id}/log")
async def job_log(job_id: int, request: Request, offset: int = Query(default=0, ge=0)):
    if not jobs.get(job_id):
        raise api_error(404, "job_not_found")
    last = request.headers.get("last-event-id", "")
    if last.isdigit():
        offset = int(last)  # resume where it stopped
    return StreamingResponse(
        _log_stream(request, job_id, offset), media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


app.include_router(protected)
app.include_router(accounts_api.build(get_auth=lambda: auth, get_unit=lambda: ADMINS,
                                      api_error=api_error, require_user=require_user,
                                      profile_names=lambda: [p["name"] for p in profiles.public()["profiles"]
                                                             if p["enabled"]],
                                      profile_problem=lambda name: assigned.problem(profiles, name)))



STATIC = Path(__file__).with_name("static")


TLS_CA = Path(os.environ.get("CODECOME_TLS_CA", "/etc/codecome-web/tls/ca.crt"))


@app.get("/ca.crt")
def ca_certificate():
    """The PUBLIC certificate of the local CA (never its key), to install it in browsers once.
    Public on purpose: it is needed before anyone can trust this site."""
    try:
        data = read_safe(TLS_CA, 16 * 1024)
    except DocError:
        raise api_error(404, "ca_not_found")
    if b"-----BEGIN CERTIFICATE-----" not in data or b"PRIVATE KEY" in data:
        raise api_error(404, "ca_not_found")
    return Response(data, media_type="application/x-x509-ca-cert", headers={
        "Content-Disposition": 'attachment; filename="codecome-lan-ca.crt"', "X-Content-Type-Options": "nosniff"})


@app.get("/", response_class=HTMLResponse)
@app.get("/ui", response_class=HTMLResponse)
def index():
    # Static HTML only: data still requires a session.
    return (STATIC / "index.html").read_text(encoding="utf-8")


# Public like the legacy page: code and styles only, never data. Symlinks are not followed.
app.mount("/static", StaticFiles(directory=STATIC), name="static")
