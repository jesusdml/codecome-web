# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Runs a job and publishes its real pulse in the database.

No shell: the command is an argument list from jobs.build_argv.
The process runs in its own group so it can be measured and killed as a whole.
"""

from __future__ import annotations

import collections
import errno
import json
import os
import signal
import stat
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable

import sqlite3
import sys

import yaml

from . import apikeys, oneshot, redact, warmup_lock
from .opencode_cfg import OpencodeCfgError
from .jobs import MAINT_ACTIONS, JobDB, build_argv, err
from .safe_extract import ExtractError
from .ledger import Ledger
from .profiles import ProfileError, Profiles
from .providers import ProviderError
from .monitor import (CPU_ACTIVE_PCT, LogTail, ProcSampler, TranscriptTail, log_cause,
                      beat_summary, classify, host_info)

# Why a phase failed, most urgent first (translated as error.<cause> and error.<cause>.hint).
CAUSES = ("no_credit", "key_rejected", "unreachable", "rate_limited", "model_blocked", "context_too_small", "output_limit", "cut_off", "no_result")

OPENCODE_SETUP_WAIT_S = 1500  # the warm-up gives up by itself well before (two starts of 600 s at most)

# Every process of a job inherits it, also the ones that leave its group.
JOB_MARK = "CCW_JOB_MARK"
ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "USER", "TZ")
ENV_PREFIXES = ("CODECOME_", "OPENCODE_", "OLLAMA_", "XDG_")
DOCKER_KEEP = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY",
               "DOCKER_API_VERSION", "DOCKER_BUILDKIT")  # what the docker CLI reads
ENV_DROP = ("OPENCODE_AUTH_CONTENT", "OPENCODE_API_KEY", "OPENCODE_CONSOLE_TOKEN", "OPENCODE_SERVER_PASSWORD",
            "OPENCODE_SERVER_USERNAME", "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR")


def _inherited(name: str) -> bool:
    return ((name in ENV_KEEP or name in DOCKER_KEEP or name.startswith(ENV_PREFIXES))
            and name not in ENV_DROP and not apikeys.SECRET_NAME_RE.search(name))


def clean_env(environ=None) -> dict[str, str]:
    """Never a key: those come from apikeys.plan(), one provider at a time (R8)."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if _inherited(k)}
    env.setdefault("TERM", "dumb")
    return env


def dropped_env(environ=None) -> list[str]:
    """Names in the worker's environment a phase does not get and someone might expect (never values)."""
    environ = os.environ if environ is None else environ
    return sorted(k for k in environ if not _inherited(k) and k != "OPENCODE_CONFIG"
                  and k.startswith(("ANTHROPIC_", "DOCKER_", "OPENCODE_", "CODECOME_", "OLLAMA_")))


PRODUCED_DIRS = ("itemdb", "runs")
PRODUCED_MAX = 500


def _scrubbed(value, keys: redact.Redactor):
    """The same structure with every string redacted: what goes to the database comes from the model."""
    if isinstance(value, str):
        return keys.text(value)
    if isinstance(value, dict):
        return {k: _scrubbed(v, keys) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrubbed(v, keys) for v in value]
    return value


def _kind(rel: str) -> str:
    parts = rel.split("/")
    if parts[0] == "runs":
        return "summary"
    return {"findings": "finding", "notes": "note", "evidence": "evidence", "reports": "report"}.get(
        parts[1] if len(parts) > 2 else "", "other")


def fs_clock(root: Path) -> float | None:
    """Current time as the filesystem under `root` would stamp a change to a file (its ctime).

    Do not compare file times against time.time(): Linux stamps inodes from the coarse realtime
    clock, which only advances on timer ticks (10 ms at HZ=100, observed up to ~20 ms behind on
    WSL2). A file written right after a time.time() start can therefore look OLDER than the start
    and be missed. Network/foreign filesystems may use another clock altogether. Stamping an
    anonymous temp file (O_TMPFILE when supported, otherwise created and unlinked at once) reads
    the very clock that will stamp the job's files. None if it cannot be done (caller falls back).
    """
    try:
        with tempfile.TemporaryFile(dir=root) as f:
            return os.fstat(f.fileno()).st_ctime
    except OSError:
        return None


def produced_files(root: Path, since: float) -> list[dict]:
    """Files under itemdb/ and runs/ changed since the job started. By ctime: the kernel sets it,
    so a phase cannot hide a file by giving it an old date (`touch -d`).

    Valid only because there is ONE worker and one job at a time: any change in the window
    belongs to this job. Symlinks are skipped (the agent writes here, we must not follow it out).
    """
    out: list[dict] = []
    for d in PRODUCED_DIRS:
        base = Path(root) / d
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [x for x in dirnames if not os.path.islink(os.path.join(dirpath, x))]
            for n in filenames:
                p = Path(dirpath) / n
                try:
                    if p.is_symlink() or p.stat().st_ctime < since:
                        continue
                except OSError:
                    continue
                rel = p.relative_to(root).as_posix()
                out.append({"path": rel, "kind": _kind(rel)})
    out.sort(key=lambda x: x["path"])
    return out[:PRODUCED_MAX]


class MaintError(Exception):
    """A maintenance handler's clean failure: stable code + params for the UI."""

    def __init__(self, code: str, /, **params):
        super().__init__(code)
        self.code = code
        self.params = params


# handler(job, secret: bytearray | None, log: Callable[[str], None]) -> dict (stored as the job result)
MaintHandler = Callable[[dict, "bytearray | None", Callable[[str], None]], dict]


def open_job_log(log_dir: Path, job_id: int) -> tuple[int, Path]:
    """The job's log, created by us and never followed through a link: the web owns the logs directory
    (AR-02), so a name in it may be a swapped link. Returns (fd opened for appending, its path)."""
    path = Path(log_dir) / f"{int(job_id)}.log"
    flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o640)
    except FileExistsError:  # a job that is being re-run: its own file, if it is one
        fd = os.open(path, flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
                raise OSError(errno.EPERM, "unexpected job log")
        except BaseException:
            os.close(fd)
            raise
    return fd, path


class Runner:
    def __init__(self, db: JobDB, root: Path, *, profiles: Profiles | None = None,
                 argv_builder: Callable = build_argv,
                 timeout: float = 6 * 3600, interval: float = 2.0, grace: float = 10.0,
                 stall_s: float = 180.0, clock: Callable[[], float] = time.time,
                 ledger: Ledger | None = None, ingest_every: float = 15.0,
                 maintenance: dict[str, MaintHandler] | None = None, secrets_dir: Path | None = None,
                 api_keys_path: Path | None = None, warmup_path: Path | None = None,
                 log_dir: Path | None = None, opencode_gen: Callable | None = None):
        self.opencode_gen = opencode_gen  # () -> (path, config): writes what opencode will read (AR-02)
        self.log_dir = Path(log_dir) if log_dir else None
        self.warmup_path = warmup_path or warmup_lock.default_path()
        self.db = db
        self.root = Path(root)
        self.profiles = profiles
        self.argv_builder = argv_builder
        self.timeout = timeout
        self.interval = interval
        self.grace = grace
        self.stall_s = stall_s
        self.clock = clock
        self.ledger = ledger
        self.ingest_every = ingest_every
        self.maintenance = maintenance or {}
        self.secrets_dir = Path(secrets_dir) if secrets_dir else None
        self.api_keys_path = Path(api_keys_path) if api_keys_path else None

    def _keys_known(self, referenced=()) -> redact.Redactor:
        """Every key this worker knows, as they are now: for what a job writes (AR-04)."""
        stored = apikeys.read_stored(self.api_keys_path) if self.api_keys_path is not None else {}
        auth = apikeys.read_auth(apikeys.auth_path())
        return redact.Redactor(apikeys.known_secrets(stored, os.environ, auth, referenced))

    def _log_dir(self, job: dict) -> Path:
        """Where this job's log goes: the worker's own directory, not what the database says (the web
        can write that row between the claim and now)."""
        return self.log_dir if self.log_dir is not None else Path(job["log_path"]).parent

    def _project(self) -> str:
        try:
            cfg = yaml.safe_load((self.root / "codecome.yml").read_text(encoding="utf-8")) or {}
            return str((cfg.get("project") or {}).get("name") or "unknown")
        except (OSError, ValueError, yaml.YAMLError):
            return "unknown"

    def _ingest(self, job: dict, tail: TranscriptTail) -> None:
        """Ledger errors must never fail or stall the job: usage is bookkeeping."""
        steps = tail.drain_steps()
        if not self.ledger or not steps:
            return
        phase = job["action"].removeprefix("phase-")
        try:
            self.ledger.record(project=self._project(), user=job.get("requested_by") or "?", job_id=job["id"],
                               finding=job.get("finding"), profile=job.get("profile"), steps=steps,
                               fallback_phase=phase)
        except (sqlite3.Error, OSError, KeyError) as e:
            print(f"ledger: {e!r}", file=sys.stderr)
            tail._steps = steps + tail._steps  # retry on the next round

    @staticmethod
    def _kill_marked(mark: str) -> None:
        """CodeCome starts `opencode serve` in a session of its own: stopped while starting up, it
        outlives the job's process group. Whatever still carries this job's mark goes."""
        wanted = f"{JOB_MARK}={mark}".encode()
        for d in Path("/proc").iterdir():
            if not d.name.isdigit() or int(d.name) == os.getpid():
                continue
            try:
                if wanted in (d / "environ").read_bytes().split(b"\0"):
                    os.kill(int(d.name), signal.SIGKILL)
            except OSError:  # gone meanwhile, or not ours
                pass

    @staticmethod
    def _killpg(pgid: int, sig: int) -> None:
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def run_maintenance(self, job: dict) -> str:
        """Archive / rescue / upload: Python code in this process, no shell, no profile, no ledger.
        The secret (if any) is read once from its one-shot file and wiped from memory at the end."""
        jid = job["id"]
        name = self.db.take_secret_name(jid)
        secret = None
        log_dir = self._log_dir(job)
        log_dir.mkdir(parents=True, exist_ok=True)
        try:
            log_fd, log_path = open_job_log(log_dir, jid)
        except OSError:
            self.db.finish(jid, "failed", None, err("launch_failed", detail="log"))
            return "failed"
        if job["action"] == "detect" and self.opencode_gen is not None:
            try:  # the rule generator copies one provider out of that file
                self.opencode_gen()
            except (OpencodeCfgError, ProviderError, OSError):
                os.close(log_fd)
                self.db.finish(jid, "failed", None, err("opencode_cfg_invalid"))
                return "failed"
        started = self.clock()
        keys = self._keys_known()
        try:
            with os.fdopen(log_fd, "a", encoding="utf-8", closefd=True) as logf:
                def log(msg: str) -> None:
                    msg = keys.text(msg)
                    now = self.clock()
                    logf.write(time.strftime("%H:%M:%S ") + msg + "\n")
                    logf.flush()
                    self.db.update_live(jid, {"t": now, "elapsed": round(now - started, 1), "state": "working",
                                              "params": {}, "last_line": msg})
                    self.db.beat(os.getpid())

                handler = self.maintenance.get(job["action"])
                if handler is None:
                    self.db.finish(jid, "failed", None, err("maintenance_unavailable", action=job["action"]))
                    return "failed"
                try:
                    if name:
                        if self.secrets_dir is None:
                            raise oneshot.SecretError("secret_missing")
                        secret = oneshot.take(self.secrets_dir, name)
                    result = handler(job, secret, log)
                except oneshot.SecretError as e:
                    log(f"failed: {e.code}")
                    self.db.finish(jid, "failed", None, err(e.code))
                    return "failed"
                except ExtractError as e:
                    log(f"failed: {e.code} {e.detail}")
                    self.db.finish(jid, "failed", None, err("extract_" + e.code))  # error.extract_<code>
                    return "failed"
                except MaintError as e:
                    if e.code == "cancelled":  # stopped by the user while waiting for a model
                        log("cancelled")
                        self.db.finish(jid, "cancelled", None)
                        return "cancelled"
                    log(f"failed: {e.code}")
                    self.db.finish(jid, "failed", None, err(e.code, **e.params))
                    return "failed"
                except Exception as e:  # never the message: it could quote a path or worse
                    log(f"failed: {type(e).__name__}")
                    self.db.finish(jid, "failed", None, err("maintenance_failed", detail=type(e).__name__))
                    return "failed"
                self.db.set_result(jid, result or {})
                log("done")
        finally:
            oneshot.wipe(secret)
            if name and self.secrets_dir is not None:
                oneshot.discard(self.secrets_dir, name)
        self.db.finish(jid, "done", 0)
        return "done"

    def _wait_for_opencode(self, jid: int, log_fd: int) -> bool:
        """Right after installing, opencode may still be setting itself up in the background: a phase
        started meanwhile would give up on it. False if the user stopped the job while waiting."""
        if not warmup_lock.busy(self.warmup_path):
            return True
        os.write(log_fd, b"Waiting: opencode is finishing its first-time setup (a few minutes, only once)...\n")
        deadline = self.clock() + OPENCODE_SETUP_WAIT_S
        while warmup_lock.busy(self.warmup_path) and self.clock() < deadline:
            if self.db.cancel_requested(jid):
                return False
            self.db.beat(os.getpid())
            time.sleep(self.interval)
        return True

    def _why_failed(self, rc: int, tail: TranscriptTail, log_path: Path, launched: str | None) -> str:
        """A cause the user can act on, when there is one to tell; otherwise just the exit code.
        Most urgent first: without credit or a valid key nothing else matters."""
        tail.poll(set(), self.clock())  # whatever was written right before it ended
        closing = log_cause(log_path)
        found = dict(tail.errors)
        if tail.blocked:
            found["model_blocked"] = tail.blocked
        if closing:
            found.setdefault(closing, tail.model or launched or "?")
        for cause in CAUSES:
            if cause in found:
                name = found[cause]
                if name == "?":
                    name = launched or "?"
                providers = self.profiles.providers if self.profiles is not None else None
                if providers is not None and "/" in name:  # as Settings names it, not as opencode does
                    name = providers.combo_name(*name.split("/", 1))
                return err(cause, model=name)
        return err("exit_code", code=rc)

    def run(self, job: dict) -> str:
        jid = job["id"]
        if job["action"] in MAINT_ACTIONS:
            return self.run_maintenance(job)
        log_dir = self._log_dir(job)
        log_dir.mkdir(parents=True, exist_ok=True)
        env = clean_env()
        pick = None
        if self.profiles is not None:
            try:  # the profile is re-read now: if it was removed or disabled, the job fails cleanly
                pick = self.profiles.pick(job.get("profile"), job["action"], job.get("model"))
            except (ProfileError, ProviderError) as e:
                self.db.finish(jid, "failed", None, err("profile_unavailable", reason=e.code, name=job.get("profile") or ""))
                return "failed"
            env.update(pick.env)
        env[JOB_MARK] = mark = uuid.uuid4().hex
        try:
            log_fd, log_path = open_job_log(log_dir, jid)
        except OSError:
            self.db.finish(jid, "failed", None, err("launch_failed", detail="log"))
            return "failed"
        try:
            if not self._wait_for_opencode(jid, log_fd):
                self.db.finish(jid, "cancelled", None)
                return "cancelled"
            referenced: set[str] = set()
            if self.opencode_gen is not None and not self._opencode_config(job, env, pick, log_fd, referenced):
                return "failed"
            return self._launch(job, env, mark, log_fd, log_path, self._keys_known(referenced))
        finally:
            os.close(log_fd)

    def _opencode_config(self, job: dict, env: dict, pick, log_fd: int, referenced: set) -> bool:
        """Write opencode's configuration just before the phase, point the phase at it and give it the one
        key its provider needs. False (job already failed) if any of that cannot be done."""
        jid = job["id"]
        try:
            cfg_path, cfg = self.opencode_gen()
            providers = cfg.get("provider", {})
            referenced.update(apikeys.REF_RE.findall(json.dumps(providers)))
            oid = env.get("CODECOME_MODEL", "").partition("/")[0]
            if oid and oid != "anthropic" and oid not in providers:
                self.db.finish(jid, "failed", None, err("opencode_cfg_invalid"))
                return False
            if pick is not None and pick.provider:
                plan = apikeys.plan(
                    provider=pick.provider, kind=pick.kind, opencode_id=pick.opencode_id,
                    entry=providers.get(pick.opencode_id, {}), has_api_key=pick.has_api_key,
                    stored=apikeys.read_stored(self.api_keys_path) if self.api_keys_path is not None else {},
                    environ=os.environ, auth=apikeys.read_auth(apikeys.auth_path()), profile_env=pick.env)
                if plan.anthropic_ref:
                    cfg_path, cfg = self.opencode_gen(anthropic_key_ref=True)
                env.update(plan.env)
                os.write(log_fd, f"keys: {plan.describe()}\n".encode())
        except apikeys.KeyMissing as e:
            os.write(log_fd, f"keys: none found for {e.params['provider']} ({e.params['variable']})\n".encode())
            self.db.finish(jid, "failed", None, err(e.code, **e.params))
            return False
        except (OpencodeCfgError, ProviderError, OSError):
            self.db.finish(jid, "failed", None, err("opencode_cfg_invalid"))
            return False
        env["OPENCODE_CONFIG"] = str(cfg_path)
        return True

    def _launch(self, job: dict, env: dict, mark: str, log_fd: int, log_path: Path,
                keys: redact.Redactor) -> str:
        jid = job["id"]
        # Taken before launch: nothing touches itemdb/ or runs/ between claim and here, so the
        # window still covers exactly this job, but measured with the filesystem's own clock.
        fs_since = fs_clock(self.root)
        read_end, write_end = os.pipe2(os.O_CLOEXEC)
        try:
            argv = self.argv_builder(job["action"], job["finding"])
            proc = subprocess.Popen(
                argv, cwd=self.root, stdin=subprocess.DEVNULL, stdout=write_end,
                stderr=subprocess.STDOUT, env=env, start_new_session=True,
            )
        except (OSError, ValueError) as e:
            os.close(read_end)
            self.db.finish(jid, "failed", None, err("launch_failed", detail=keys.text(str(e))))
            return "failed"
        finally:
            os.close(write_end)
        pump = redact.LogPump(read_end, log_fd, keys)  # the output reaches the log without the keys
        pump.start()

        pgid = proc.pid
        sampler = ProcSampler(pgid)
        logtail = LogTail(log_path)
        tail = TranscriptTail(self.root / "tmp")
        cpu_hist: collections.deque[float] = collections.deque(maxlen=90)
        started = self.clock()
        last_signal = started
        cancelled = timed_out = False
        term_at: float | None = None
        last_ingest = started
        # Every process the job's group ever had, and the leader: a phase that ends fast may be gone
        # before the next sample, but what it wrote to the transcript must still be read.
        seen_pids: set[int] = {pgid}

        while True:
            rc = proc.poll()
            now = self.clock()

            s = sampler.sample()
            logtail.poll(now)
            seen_pids.update(s["pids"])
            tail.poll(seen_pids, now)
            cpu_hist.append(s["cpu_pct"])
            if s["cpu_pct"] >= CPU_ACTIVE_PCT:
                last_signal = now
            for t in (logtail.last_output_at, tail.last_event_at):
                if t and t > last_signal:
                    last_signal = t

            snap = tail.snapshot(now)
            age = now - last_signal
            state, params = classify(age=age, agent_status=snap["status"],
                                     tps=snap["tps"], stall_s=self.stall_s)
            if state == "retrying" and snap["retry"]:
                params = {**params, **snap["retry"]}
            if rc is not None:
                state, params = "finished", {"code": rc}
            elif term_at is not None:
                state, params = "stopping", {}
            live = {
                "t": now, "pid": pgid, "elapsed": round(now - started, 1),
                "state": state, "params": _scrubbed(params, keys), "since_signal": round(age, 1),
                "since_output": None if logtail.last_output_at is None else round(now - logtail.last_output_at, 1),
                "last_line": logtail.last_line, "log_bytes": logtail.bytes,
                "procs": s["procs"], "rss": s["rss"], "cpu_pct": s["cpu_pct"],
                "io_bps": s["io_bps"], "cpu_hist": list(cpu_hist),
                "agent": _scrubbed(snap, keys), "host": host_info(),
                "beats": beat_summary(tail.beats or logtail.beats, now),
            }
            self.db.update_live(jid, live)
            self.db.beat(os.getpid())
            # While running, not only at the end: if the process dies, what was spent is on record.
            if rc is not None or now - last_ingest >= self.ingest_every:
                self._ingest(job, tail)
                last_ingest = now
            if rc is not None:
                break

            if not cancelled and self.db.cancel_requested(jid):
                cancelled, term_at = True, now
                self._killpg(pgid, signal.SIGTERM)
            elif not timed_out and not cancelled and now - started > self.timeout:
                timed_out, term_at = True, now
                self._killpg(pgid, signal.SIGTERM)
            if term_at is not None and now - term_at > self.grace:
                self._killpg(pgid, signal.SIGKILL)
            time.sleep(self.interval)

        self._killpg(pgid, signal.SIGKILL)  # leave no orphans from the group
        self._kill_marked(mark)             # nor from the sessions they opened
        pump.join(10)
        if pump.is_alive():
            print(f"job {jid}: its output is still open, the log may be incomplete", file=sys.stderr, flush=True)
        # Partial output of failed or cancelled jobs counts too: it explains what is half done.
        since = fs_since if fs_since is not None else (job.get("started_at") or started)
        self.db.set_produced(jid, produced_files(self.root, since))
        redact.scrub_tree(self.root, ("tmp", "itemdb", "runs"), since, keys,
                          log=lambda m: os.write(log_fd, (m + "\n").encode()))
        if cancelled:
            status, error = "cancelled", None
        elif timed_out:
            status, error = "failed", err("timeout")
        elif rc == 0:
            status, error = "done", None
        else:
            status, error = "failed", self._why_failed(rc, tail, log_path, env.get("CODECOME_MODEL"))
        self.db.finish(jid, status, rc, error)
        return status


def work_loop(db: JobDB, runner: Runner, log_dir: Path, should_stop: Callable[[], bool],
              idle_sleep: float = 1.0) -> None:
    """One worker = one job at a time."""
    db.mark_interrupted()
    while not should_stop():
        db.beat(os.getpid())
        job = db.claim_next(log_dir)
        if job:
            try:
                runner.run(job)
            except Exception as e:  # a bug must not take the worker down or leave the job "running"
                print(f"job {job['id']}: {e!r}", file=sys.stderr, flush=True)
                db.finish(job["id"], "failed", None, err("launch_failed", detail=type(e).__name__))
        else:
            time.sleep(idle_sleep)
