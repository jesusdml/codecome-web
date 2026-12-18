#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Worker: runs the queued jobs. It is the only process with access to Docker.

Variables: CODECOME_ROOT (CodeCome's repository), CODECOME_DATA (jobs.db and logs).
"""
import os
import signal
import sys
from pathlib import Path

from app import apikeys, oneshot, redact, uploads
from app.jobs import CodedError, JobDB
from app.maintenance import make_handlers
from app.ledger import Ledger
from app.profiles import Profiles
from app import opencode_cfg
from app.providers import Providers, ProviderError
from app.settings import Settings
from app.runner import Runner, dropped_env, work_loop
from app.safe_extract import cleanup_staging

ROOT = Path(os.environ.get("CODECOME_ROOT", "/opt/CodeCome"))
DATA = Path(os.environ.get("CODECOME_DATA", Path(__file__).resolve().parent / "data"))
# Written by this worker only (0600), read fresh at every launch - never by the web process.
API_KEYS_PATH = Path(os.environ.get("CODECOME_API_KEYS", str(Path.home() / "api_keys.env")))

def _providers() -> Providers:
    return Providers(Path(os.environ.get("CODECOME_PROVIDERS", Path(__file__).resolve().parent / "config" / "providers.json")))


def key_plan(combos: list[str]) -> int:
    """Names only, never a value. 0 = every model has what it needs; 2 = a key is missing."""
    providers = _providers()
    profiles = Profiles(Path(os.environ.get("CODECOME_PROFILES", str(Path(__file__).resolve().parent / "config" / "profiles.json"))),
                        providers=providers)
    quiet = lambda m: None  # noqa: E731
    cfg = opencode_cfg.build(providers.snapshot(), opencode_cfg.load_local(None, quiet), quiet)["provider"]
    missing, lines = 0, []
    for phase, combo in [(k, c) for c in combos for k in "1"] or [(k, None) for k in "123456"]:
        try:
            pick = profiles.pick(None, f"phase-{phase}", combo)
            line = apikeys.plan(provider=pick.provider, kind=pick.kind, opencode_id=pick.opencode_id,
                                entry=cfg.get(pick.opencode_id, {}), has_api_key=pick.has_api_key,
                                stored=apikeys.read_stored(API_KEYS_PATH), environ=os.environ,
                                auth=apikeys.read_auth(apikeys.auth_path()), profile_env=pick.env).describe()
        except apikeys.KeyMissing as e:
            line, missing = f"{e.params['provider']}: NO KEY ({e.params['variable']})", missing + 1
        except (CodedError, ProviderError) as e:
            line = f"phase {phase}: {e.code}"
        if line not in lines:
            lines.append(line)
    print("\n".join(lines), flush=True)
    return 2 if missing else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-opencode-config"]:  # the installer: write it once, touch nothing else
        try:
            path, _ = opencode_cfg.generate(_providers(), log=lambda m: print(f"opencode: {m}", flush=True))
        except (opencode_cfg.OpencodeCfgError, ProviderError, OSError) as e:
            print(f"opencode: could not write its configuration ({getattr(e, 'code', type(e).__name__)})", flush=True)
            sys.exit(1)
        print(f"opencode: configuration in {path}", flush=True)
        sys.exit(0)
    if sys.argv[1:2] == ["--key-plan"]:  # check.sh: where each model of the default profile takes its key from
        sys.exit(key_plan(sys.argv[2:]))
    stop = False

    def _term(*_):
        global stop
        stop = True

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    db = JobDB(DATA / "jobs.db")
    providers = _providers()
    profiles = Profiles(Path(os.environ.get("CODECOME_PROFILES", Path(__file__).resolve().parent / "config" / "profiles.json")),
                        Settings(DATA / "settings.json"),  # what the Settings page chose
                        providers=providers)  # resolves a phase's model pick into CODECOME_MODEL
    ledger = Ledger(DATA / "ledger.db")
    ledger.load_prices(Path(os.environ.get("CODECOME_PRICES", Path(__file__).resolve().parent / "config" / "prices.json")))
    # A local provider needs an id in opencode's file before its models can be used (the file itself is
    # written below, from providers.json).
    try:
        for line in providers.normalize_ids():
            print(line, flush=True)
    except ProviderError as e:
        print(f"providers: {e.code}", flush=True)
    for line in profiles.ignored_env():  # AR-02: only a short list of variables reaches a phase
        print(f"profiles.json: variable not passed on to the phases ({line})", flush=True)
    for name in dropped_env():  # R8: a phase only gets the key of its own provider
        if name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):  # said plainly: it still works
            print(f"worker environment: {name} is handed only to the phases that use Anthropic", flush=True)
        else:
            print(f"worker environment: variable not passed on to the phases ({name})", flush=True)
    known = apikeys.known_secrets(apikeys.read_stored(API_KEYS_PATH), os.environ, apikeys.read_auth(apikeys.auth_path()))
    for name, value in sorted(known.items()):
        if len(value) < redact.MIN_LEN:
            print(f"keys: {name} is too short to be redacted from the logs", flush=True)
    try:  # models that only lived in profiles.json become visible, per-phase assignments
        for moved in profiles.adopt_env_models():
            print(f"profiles.json: model now assigned in Settings: {moved}", flush=True)
    except CodedError as e:
        print(f"profiles: {e.code}", flush=True)
    gen = lambda **kw: opencode_cfg.generate(providers, log=lambda m: print(f"opencode: {m}", flush=True), **kw)  # noqa: E731
    try:  # what opencode reads is ours to write (AR-02); again before every phase
        path, _ = gen()
        print(f"opencode: configuration in {path}", flush=True)
    except (opencode_cfg.OpencodeCfgError, ProviderError, OSError) as e:
        print(f"opencode: could not write its configuration ({getattr(e, 'code', type(e).__name__)})", flush=True)
    done = redact.redact_old_logs(DATA / "logs", redact.Redactor(known), DATA / ".r8-logs-redacted",
                                  beat=lambda: db.beat(os.getpid()))
    if done:
        print(f"keys: redacted from {done} job log(s) written before", flush=True)
    # Leftovers of a crash: secrets of jobs that never ran, half-extracted staging dirs.
    oneshot.sweep(DATA / "secrets")
    cleanup_staging(ROOT)
    uploads.clear(DATA / "uploads", max_age=uploads.MAX_AGE_S)
    store = Path(os.environ.get("CODECOME_ARCHIVES", "/opt/codecome-archives"))
    def usage(job_ids):  # what an audit's jobs spent, with which models, and how many tokens (archive card)
        total = ledger.usage(job_ids=job_ids, prices=providers.prices(), local_ids=providers.local_ids())["total"]
        ran = [providers.combo_name(s["provider"], s["model"])  # as Settings names them, kept with the archive
               for s in ledger.export_steps(job_ids) if s["model"] and not s["synthetic"]]
        return total["cost"], list(dict.fromkeys(ran)), sum(total["tokens"].values())
    maintenance = make_handlers(ROOT, DATA, store=store, db=db, usage=usage, api_keys_path=API_KEYS_PATH,
                                providers=providers, ledger=ledger, profiles=profiles,
                                opencode_config=opencode_cfg.effective_path())
    work_loop(db, Runner(db, ROOT, profiles=profiles, ledger=ledger, maintenance=maintenance,
                         secrets_dir=DATA / "secrets", api_keys_path=API_KEYS_PATH,
                         log_dir=DATA / "logs", opencode_gen=gen), DATA / "logs", lambda: stop)
