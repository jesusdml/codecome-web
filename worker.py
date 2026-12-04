#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Worker: runs the queued jobs. It is the only process with access to Docker.

Variables: CODECOME_ROOT (CodeCome's repository), CODECOME_DATA (jobs.db and logs).
"""
import os
import signal
from pathlib import Path

from app import oneshot, uploads
from app.jobs import CodedError, JobDB
from app.maintenance import make_handlers
from app.ledger import Ledger
from app.profiles import Profiles
from app.providers import Providers, ProviderError
from app.settings import Settings
from app.runner import Runner, work_loop
from app.safe_extract import cleanup_staging

ROOT = Path(os.environ.get("CODECOME_ROOT", "/opt/CodeCome"))
DATA = Path(os.environ.get("CODECOME_DATA", Path(__file__).resolve().parent / "data"))
# Written by this worker only (0600), read fresh at every launch - never by the web process.
API_KEYS_PATH = Path(os.environ.get("CODECOME_API_KEYS", str(Path.home() / "api_keys.env")))

if __name__ == "__main__":
    stop = False

    def _term(*_):
        global stop
        stop = True

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    db = JobDB(DATA / "jobs.db")
    providers = Providers(Path(os.environ.get("CODECOME_PROVIDERS", Path(__file__).resolve().parent / "config" / "providers.json")))
    profiles = Profiles(Path(os.environ.get("CODECOME_PROFILES", Path(__file__).resolve().parent / "config" / "profiles.json")),
                        Settings(DATA / "settings.json"),  # what the Settings page chose
                        providers=providers)  # resolves a phase's model pick into CODECOME_MODEL
    ledger = Ledger(DATA / "ledger.db")
    ledger.load_prices(Path(os.environ.get("CODECOME_PRICES", Path(__file__).resolve().parent / "config" / "prices.json")))
    # opencode refuses a model it does not list: add any that Settings knows and it does not.
    try:
        for name in providers.sync_opencode():
            print(f"opencode.json: added {name}", flush=True)
    except ProviderError as e:
        print(f"providers: {e.code}", flush=True)
    try:  # models that only lived in profiles.json become visible, per-phase assignments
        for moved in profiles.adopt_env_models():
            print(f"profiles.json: model now assigned in Settings: {moved}", flush=True)
    except CodedError as e:
        print(f"profiles: {e.code}", flush=True)
    # Leftovers of a crash: secrets of jobs that never ran, half-extracted staging dirs.
    oneshot.sweep(DATA / "secrets")
    cleanup_staging(ROOT)
    uploads.clear(DATA / "uploads", max_age=uploads.MAX_AGE_S)
    store = Path(os.environ.get("CODECOME_ARCHIVES", "/opt/codecome-archives"))
    def usage(job_ids):  # what an audit's jobs spent, with which models, and how many tokens (archive card)
        total = ledger.usage(job_ids=job_ids)["total"]
        ran = [providers.combo_name(s["provider"], s["model"])  # as Settings names them, kept with the archive
               for s in ledger.export_steps(job_ids) if s["model"] and not s["synthetic"]]
        return total["cost"], list(dict.fromkeys(ran)), sum(total["tokens"].values())
    maintenance = make_handlers(ROOT, DATA, store=store, db=db, usage=usage, api_keys_path=API_KEYS_PATH,
                                providers=providers, ledger=ledger)
    work_loop(db, Runner(db, ROOT, profiles=profiles, ledger=ledger, maintenance=maintenance,
                         secrets_dir=DATA / "secrets", api_keys_path=API_KEYS_PATH), DATA / "logs", lambda: stop)
