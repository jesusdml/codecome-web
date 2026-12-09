# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Worker-side maintenance handlers (v1.1): upload now; archive and rescue in the next steps.

Each handler is `handler(job, secret, log) -> dict`; it raises MaintError / ExtractError for clean
failures (see Runner.run_maintenance). They only ever touch CODECOME_ROOT/src (and, later, the
workspace outputs and the archive store), never anything named by the browser except a validated id.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import apikeys, uploads
from .project_cfg import ProjectNameError, clean_name, set_name
from .archive import clear_leftover_sandbox, has_content
from .gates import PLACEHOLDERS, src_has_code
from .runner import MaintError
from .safe_extract import SKIPPED_SHOWN, ExtractError, extract, is_agent_file
from .apikeys import ApiKeyError
from .docs import DocError, md_tree

UPLOAD_ERRORS_KEEP = ("bad_password", "password_required")  # the user can retry with the same file


def make_set_key_handler(path: Path):
    def set_api_key(job: dict, secret: bytearray | None, log) -> dict:
        name = (job.get("params") or {}).get("name")
        if not secret:
            raise MaintError("api_key_required")
        try:
            masked = apikeys.set_key(path, name, secret.decode("utf-8", "replace"))
        except ApiKeyError as e:
            raise MaintError(e.code)
        log(f"{name} set ({masked})")  # never the value itself
        return {"name": name, "masked": masked, "set_at": time.time()}
    return set_api_key


def make_delete_key_handler(path: Path):
    def delete_api_key(job: dict, secret, log) -> dict:
        name = (job.get("params") or {}).get("name")
        try:
            removed = apikeys.delete_key(path, name)
        except ApiKeyError as e:
            raise MaintError(e.code)
        log(f"{name} deleted" if removed else f"{name} was not set")
        return {"name": name, "deleted": removed}
    return delete_api_key


def make_discover_handler(api_keys_path: Path, providers):
    """Lists a Provider's own candidate models (docs/TODO.md "Model auto-discovery") - never
    writes anything into app/providers.py itself, just reports ids back for the admin to pick
    from, the same review-before-save spirit as a hand-typed model today."""
    def discover_models(job: dict, secret, log) -> dict:
        provider_id = (job.get("params") or {}).get("provider_id")
        prov = next((p for p in providers.admin_view()["providers"] if p["id"] == provider_id), None)
        if prov is None:
            raise MaintError("provider_not_found")
        from . import discovery, opencode_cfg
        snap = providers.snapshot()
        oid = (snap["providers"].get(provider_id) or {}).get("opencode_provider_id") or (
            "anthropic" if prov["kind"] == "anthropic" else "")
        entry = {} if prov["kind"] == "anthropic" else \
            opencode_cfg.build(snap, opencode_cfg.load_local(None, log), log)["provider"].get(oid, {})
        try:  # the same resolver a phase uses: what lists the models is what will run them
            plan = apikeys.plan(provider=provider_id, kind=prov["kind"], opencode_id=oid, entry=entry,
                                has_api_key=bool(snap["providers"].get(provider_id, {}).get("has_api_key")),
                                stored=apikeys.read_stored(api_keys_path), environ=os.environ,
                                auth=apikeys.read_auth(apikeys.auth_path()), profile_env={})
        except apikeys.KeyMissing as e:
            raise MaintError("discover_key_required" if prov["kind"] == "anthropic" else e.code,
                             **({} if prov["kind"] == "anthropic" else e.params))
        ref = apikeys.REF_RE.search(str(entry.get("options", {}).get("apiKey", "")))
        api_key = plan.env.get("ANTHROPIC_API_KEY" if prov["kind"] == "anthropic" else (ref.group(1) if ref else ""))
        if not api_key and (plan.auth_entry or {}).get("type") == "api":
            api_key = plan.auth_entry.get("key")
        try:
            if prov["kind"] == "anthropic":
                if not api_key:
                    raise MaintError("discover_key_required")
                models = discovery.list_anthropic_models(api_key)
            elif prov["kind"] == "local" and prov["base_url"]:
                models = discovery.list_local_models(prov["base_url"], api_key)
            else:
                raise MaintError("provider_not_launchable")
        except discovery.DiscoveryError as e:
            if e.detail:
                log(f"discover {provider_id}: {e.detail}")
            raise MaintError(e.code)
        log(f"discovered {len(models)} models for {provider_id}")
        return {"provider_id": provider_id, "models": models}
    return discover_models


def check_update(job: dict, secret, log) -> dict:
    """Asks GitHub for the latest release (app/updates.py). Reads only: nothing is downloaded."""
    from . import updates
    try:
        rel = updates.latest_release()
    except updates.UpdateError as e:
        if e.detail:
            log(f"update check: {e.detail}")
        raise MaintError(e.code)
    try:
        tree = md_tree(rel["notes"])
    except DocError:
        tree = [{"t": "pre", "c": [rel["notes"]]}]
    log(f"latest release: {rel['latest']} ({rel['published']})")
    return {"latest": rel["latest"], "published": rel["published"], "tree": tree}


def make_handlers(root: Path, data: Path, *, store: Path | None = None, db=None, usage=None,
                  api_keys_path: Path | None = None, providers=None, ledger=None,
                  profiles=None, opencode_config: Path | None = None) -> dict:
    """`store` = archive directory, `db` = JobDB, `usage(job_ids)` = (USD, models, tokens) from the
    ledger. `ledger`, if given, lets archive/rescue bundle and replay the raw per-step rows too."""
    root, data = Path(root), Path(data)

    def upload(job: dict, secret: bytearray | None, log) -> dict:
        try:
            part = uploads.path_of(data / "uploads", job.get("target"))
        except uploads.UploadError:
            raise MaintError("upload_not_found")
        if not part.is_file() or part.is_symlink():
            raise MaintError("upload_not_found")
        try:  # the new audit's name: checked before anything is touched, written once the code is in
            project = clean_name((job.get("params") or {}).get("project"))
        except ProjectNameError:
            raise MaintError("project_name_invalid")
        src = root / "src"
        if src.is_symlink() or src_has_code(root) or (src.exists() and not src.is_dir()):
            raise MaintError("src_not_empty")
        log(f"archive received: {part.stat().st_size} bytes")
        if not has_content(root):  # nothing here to which a sandbox/ could belong
            clear_leftover_sandbox(root, log)  # first: a failure must not leave the code half in
        removed_dir = False
        if src.is_dir():  # empty (or only placeholders): make room for the atomic rename
            for keep in PLACEHOLDERS:
                try:
                    os.unlink(src / keep)
                except FileNotFoundError:
                    pass
            os.rmdir(src)
            removed_dir = True
        try:
            # zipfile only takes bytes: this copy cannot be wiped; it lives for this call only.
            rep = extract(part, src, password=bytes(secret) if secret else None, strip_root=True, skip=is_agent_file)
        except ExtractError as e:
            if removed_dir and not src.exists():
                src.mkdir(mode=0o755)
            if e.code not in UPLOAD_ERRORS_KEEP:
                part.unlink(missing_ok=True)
            raise
        part.unlink(missing_ok=True)
        try:
            set_name(root / "codecome.yml", project)
        except (ProjectNameError, OSError) as e:
            log(f"codecome.yml: {type(e).__name__} {getattr(e, 'code', '')}")
            raise MaintError("project_name_write_failed") from e
        for name in rep.skipped[:SKIPPED_SHOWN]:
            log(f"left out (the AI agent would take it as orders): {name!r}")
        if len(rep.skipped) > SKIPPED_SHOWN:
            log(f"... and {len(rep.skipped) - SKIPPED_SHOWN} more left out")
        log(f"project name: {project}")
        log(f"src/ ready: {rep.files} files, {rep.dirs} dirs, {rep.bytes} bytes"
            + (f" (top folder {rep.stripped}/ removed)" if rep.stripped else ""))
        return {"kind": rep.kind, "files": rep.files, "dirs": rep.dirs, "bytes": rep.bytes, "stripped": rep.stripped,
                "project": project, "skipped": rep.skipped[:SKIPPED_SHOWN], "skipped_count": len(rep.skipped)}

    handlers = {"upload": upload, "check_update": check_update}
    if store is not None and db is not None:
        from .archive import make_archive_handler, make_rescue_handler
        handlers["archive"] = make_archive_handler(root, data, store, db, usage, ledger)
        def keys():  # what this worker knows to be a key, now (AR-04)
            from . import redact
            stored = apikeys.read_stored(api_keys_path) if api_keys_path else {}
            return redact.Redactor(apikeys.known_secrets(stored, os.environ, apikeys.read_auth(apikeys.auth_path())))
        handlers["rescue"] = make_rescue_handler(root, store, db, ledger, data, keys)
    if db is not None:
        from .archive import make_reset_handler
        handlers["reset"] = make_reset_handler(root, db, data)
    if store is not None:
        from .archive import make_delete_handler
        handlers["delete_archive"] = make_delete_handler(store)
    if api_keys_path is not None:
        handlers["set_api_key"] = make_set_key_handler(api_keys_path)
        handlers["delete_api_key"] = make_delete_key_handler(api_keys_path)
        if providers is not None:
            handlers["discover_models"] = make_discover_handler(api_keys_path, providers)
    if db is not None and profiles is not None:
        from .detect import make_detect_handler
        handlers["detect"] = make_detect_handler(root, data, db, profiles, api_keys_path, ledger, opencode_config)
    return handlers
