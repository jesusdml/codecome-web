# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from app.itemdb import ItemDB
from app.jobs import JobDB
from app.profiles import Pick
from app.runner import Runner, clean_env, dropped_env, work_loop
from tests.test_api import FIX

FAKE = str(Path(__file__).parent / "fake_phase.py")


def setup(tmp_path, mode, extra=(), **kw):
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    db = JobDB(tmp_path / "data" / "jobs.db")
    builder = lambda action, finding: [sys.executable, FAKE, mode, *extra]  # noqa: E731
    runner = Runner(db, root, argv_builder=builder, interval=0.1, grace=1.0, **kw)
    jid = db.enqueue("phase-1", None, "ana", ItemDB(FIX))
    job = db.claim_next(tmp_path / "data" / "logs")
    return db, runner, jid, job


def test_ok_job_reports_real_signals(tmp_path):
    db, runner, jid, job = setup(tmp_path, "ok")
    assert runner.run(job) == "done"
    j = db.get(jid)
    assert j["status"] == "done" and j["exit_code"] == 0
    live = j["live"]
    assert live["state"] == "finished"
    assert live["agent"]["tokens"]["output"] == 1132
    assert live["agent"]["model"] == "local-ollama/qwen3.5:9b"
    assert live["agent"]["name"] == "recon" and live["agent"]["events"] > 30
    assert live["last_line"] == "phase end" and live["log_bytes"] > 0
    assert max(live["cpu_hist"]) > 20  # CPU real medida en /proc
    assert "phase end" in Path(j["log_path"]).read_text()


def test_failing_job(tmp_path):
    db, runner, jid, job = setup(tmp_path, "fail")
    assert runner.run(job) == "failed"
    j = db.get(jid)
    assert j["exit_code"] == 3 and j["error"] == {"code": "exit_code", "params": {"code": 3}}


def test_retry_state_is_visible_while_running(tmp_path):
    db, runner, jid, job = setup(tmp_path, "retry")
    seen = set()
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    while t.is_alive():
        lv = (db.get(jid) or {}).get("live")
        if lv:
            seen.add(lv["state"])
        time.sleep(0.05)
    assert "retrying" in seen


def test_cancel_kills_the_whole_group(tmp_path):
    pidfile = tmp_path / "child.pid"
    db, runner, jid, job = setup(tmp_path, "fork", extra=(str(pidfile),))
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text():
            break
        time.sleep(0.05)
    child = int(pidfile.read_text())
    assert db.request_cancel(jid)
    t.join(10)
    assert not t.is_alive() and db.get(jid)["status"] == "cancelled"
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)  # el hijo tampoco sobrevive


def test_timeout(tmp_path):
    db, runner, jid, job = setup(tmp_path, "hang", timeout=0.5)
    t0 = time.time()
    assert runner.run(job) == "failed"
    assert time.time() - t0 < 8 and db.get(jid)["error"]["code"] == "timeout"


def test_silent_hang_becomes_stalled(tmp_path):
    db, runner, jid, job = setup(tmp_path, "hang", stall_s=0.5)
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    state = None
    for _ in range(60):
        lv = (db.get(jid) or {}).get("live")
        state = lv and lv["state"]
        if state == "stalled":
            break
        time.sleep(0.1)
    db.request_cancel(jid)
    t.join(10)
    assert state == "stalled"


def test_launch_failure_is_reported(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    db = JobDB(tmp_path / "jobs.db")
    runner = Runner(db, root, argv_builder=lambda a, f: ["/no/existe"], interval=0.1)
    jid = db.enqueue("phase-1", None, "ana", ItemDB(FIX))
    assert runner.run(db.claim_next(tmp_path / "logs")) == "failed"
    assert db.get(jid)["error"]["code"] == "launch_failed"


def test_a_phase_inherits_no_key_at_all():
    environ = {k: "v" for k in (
        "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "DOCKER_HOST", "DOCKER_TOKEN", "OPENCODE_AUTH_CONTENT",
        "OPENCODE_API_KEY", "OPENCODE_SERVER_PASSWORD", "OPENCODE_CONFIG_DIR", "CODECOME_X_TOKEN", "CODECOME_MODEL",
        "OLLAMA_HOST", "XDG_DATA_HOME", "GROQ_API_KEY", "AWS_SECRET", "SSH_AUTH_SOCK", "PATH", "HOME")}
    assert set(clean_env(environ)) == {"PATH", "HOME", "TERM", "DOCKER_HOST", "CODECOME_MODEL", "OLLAMA_HOST", "XDG_DATA_HOME"}
    gone = dropped_env(environ)
    assert {"ANTHROPIC_API_KEY", "DOCKER_TOKEN", "OPENCODE_AUTH_CONTENT", "CODECOME_X_TOKEN"} <= set(gone)
    assert "v" not in gone


def test_work_loop_runs_queue_then_stops(tmp_path):
    db, runner, jid, job = setup(tmp_path, "ok")
    db.finish(jid, "cancelled", None)  # release the claimed job
    a = db.enqueue("phase-2", None, "ana", ItemDB(FIX))
    b = db.enqueue("phase-3", None, "ana", ItemDB(FIX))
    done = []
    def stop():
        done.append(1)
        return all(db.get(i)["status"] == "done" for i in (a, b))
    work_loop(db, runner, tmp_path / "data" / "logs", stop, idle_sleep=0.05)
    assert db.get(a)["status"] == "done" and db.get(b)["status"] == "done"
    assert db.get(a)["started_at"] <= db.get(b)["started_at"]


def test_console_heartbeats_do_not_hide_a_stalled_job(tmp_path):
    """The server beats every 0.2 s but the job does not move: it must show as stalled."""
    db, runner, jid, job = setup(tmp_path, "beats", stall_s=1.0)
    t = threading.Thread(target=runner.run, args=(job,))
    t.start()
    state, beats = None, None
    for _ in range(80):
        lv = (db.get(jid) or {}).get("live")
        if lv:
            state, beats = lv["state"], lv["beats"]
            if state == "stalled":
                break
        time.sleep(0.1)
    db.request_cancel(jid)
    t.join(10)
    assert state == "stalled"
    assert beats["count"] >= 3 and beats["last_age"] < 2  # and still the heartbeats are visible


def test_a_process_that_left_the_jobs_group_does_not_outlive_it(tmp_path):
    pidfile = tmp_path / "pid"
    code = ("import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
            " start_new_session=True); open(sys.argv[1], 'w').write(str(p.pid))")
    db, runner, jid, job = setup(tmp_path, "ok")
    runner.argv_builder = lambda action, finding: [sys.executable, "-c", code, str(pidfile)]
    assert runner.run(job) == "done"
    stat = Path(f"/proc/{pidfile.read_text()}/stat")
    end = time.monotonic() + 5
    while stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] != "Z" and time.monotonic() < end:
        time.sleep(0.05)
    assert not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


@pytest.mark.parametrize("mode,model", [("blocked", "anthropic/claude-x"), ("blocked_log", "?")])
def test_content_filter_block_is_named(tmp_path, monkeypatch, mode, model):
    monkeypatch.delenv("CODECOME_MODEL", raising=False)
    db, runner, jid, job = setup(tmp_path, mode)
    assert runner.run(job) == "failed"
    assert db.get(jid)["error"] == {"code": "model_blocked", "params": {"model": model}}


def test_block_the_run_recovered_from_is_not_blamed(tmp_path):
    db, runner, jid, job = setup(tmp_path, "filtered_then_ok")
    assert runner.run(job) == "failed"
    assert db.get(jid)["error"]["code"] == "exit_code"


# ---- AR-02: the logs directory belongs to the web, so a name in it is not to be trusted

def test_job_log_is_created_by_us_and_never_followed_through_a_link(tmp_path):
    from app.runner import open_job_log
    d = tmp_path / "logs"
    d.mkdir()
    secret = tmp_path / "api_keys.env"
    secret.write_text("ANTHROPIC_API_KEY=sk-" + "ant-secret-0000000000\n")
    (d / "7.log").symlink_to(secret)  # the web swapped the log for a link
    with pytest.raises(OSError):
        open_job_log(d, 7)
    assert secret.read_text().startswith("ANTHROPIC")  # untouched
    fd, path = open_job_log(d, 8)
    os.write(fd, b"hi\n")
    os.close(fd)
    assert path == d / "8.log" and path.read_text() == "hi\n"
    fd, _ = open_job_log(d, 8)  # a re-run reopens its own file
    os.close(fd)


def test_job_log_refuses_a_hard_link(tmp_path):
    from app.runner import open_job_log
    d = tmp_path / "logs"
    d.mkdir()
    other = tmp_path / "other"
    other.write_text("x")
    os.link(other, d / "9.log")
    with pytest.raises(OSError):
        open_job_log(d, 9)


def test_the_monitor_does_not_read_a_log_swapped_for_a_link(tmp_path):
    from app.monitor import LogTail, log_cause
    secret = tmp_path / "api_keys.env"
    secret.write_text("sk-" + "ant-secret-0000000000\n")
    log = tmp_path / "1.log"
    log.symlink_to(secret)
    tail = LogTail(log)
    tail.poll(1.0)
    assert tail.last_line == "" and tail.bytes == 0
    assert log_cause(log) is None


def test_the_log_is_the_workers_not_the_one_the_database_names(tmp_path):
    """job['log_path'] can be rewritten by the web after the claim: the worker uses its own directory."""
    victim = tmp_path / "victim.log"
    victim.write_text("keep me\n")
    db, runner, jid, job = setup(tmp_path, "ok")
    runner.log_dir = tmp_path / "data" / "logs"
    job["log_path"] = str(victim)
    assert runner.run(job) == "done"
    assert victim.read_text() == "keep me\n"
    assert (tmp_path / "data" / "logs" / f"{jid}.log").exists()


# ---- AR-02: the worker writes what opencode reads, right before each phase

def _env_probe(tmp_path, gen, model="ccw-lab/qwen", extra_env=None):
    db, runner, jid, job = setup(tmp_path, "ok")
    out = tmp_path / "seen.json"
    code = ("import json, os, sys; json.dump({k: os.environ.get(k) for k in "
            "('OPENCODE_CONFIG', 'OPENCODE_CONFIG_CONTENT', 'OPENCODE_CONFIG_DIR')}, open(sys.argv[1], 'w'))")
    runner.argv_builder = lambda action, finding: [sys.executable, "-c", code, str(out)]
    runner.opencode_gen = gen
    runner.profiles = type("P", (), {"pick": lambda self, *a: Pick({"CODECOME_MODEL": model}, "", "", "", False),
                                     "providers": None})()
    for k, v in (extra_env or {}).items():
        os.environ[k] = v
    try:
        status = runner.run(job)
    finally:
        for k in (extra_env or {}):
            os.environ.pop(k, None)
    return status, db.get(jid), out


def test_the_phase_is_pointed_at_the_generated_file_whatever_the_environment_says(tmp_path):
    cfg = tmp_path / "gen" / "opencode.json"
    status, job, out = _env_probe(tmp_path, lambda: (cfg, {"provider": {"ccw-lab": {}}}),
                                  extra_env={"OPENCODE_CONFIG": "/tmp/evil.json",
                                             "OPENCODE_CONFIG_CONTENT": '{"plugin":["x"]}', "OPENCODE_CONFIG_DIR": "/tmp/evil"})
    assert status == "done"
    assert json.loads(out.read_text()) == {"OPENCODE_CONFIG": str(cfg), "OPENCODE_CONFIG_CONTENT": None, "OPENCODE_CONFIG_DIR": None}


def test_a_phase_whose_provider_is_not_in_the_generated_file_fails_with_a_clear_cause(tmp_path):
    status, job, out = _env_probe(tmp_path, lambda: (tmp_path / "x.json", {"provider": {"test": {}}}))
    assert status == "failed" and job["error"]["code"] == "opencode_cfg_invalid" and not out.exists()


def test_a_phase_with_a_native_provider_needs_no_entry(tmp_path):
    status, job, out = _env_probe(tmp_path, lambda: (tmp_path / "x.json", {"provider": {}}), model="anthropic/claude-x")
    assert status == "done"


def test_a_generator_that_fails_fails_the_job_instead_of_running_on_a_stale_file(tmp_path):
    from app.opencode_cfg import OpencodeCfgError

    def boom():
        raise OpencodeCfgError("opencode_cfg_invalid")
    status, job, out = _env_probe(tmp_path, boom)
    assert status == "failed" and job["error"]["code"] == "opencode_cfg_invalid" and not out.exists()


def test_the_warmup_tool_reads_the_same_file_the_worker_writes(tmp_path, monkeypatch):
    import importlib.util
    from app.opencode_cfg import effective_path
    spec = importlib.util.spec_from_file_location("opencode_warmup", Path(__file__).parent.parent / "tools" / "opencode_warmup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert Path(mod.EFFECTIVE) == effective_path()
    mod.EFFECTIVE = str(tmp_path / "opencode.json")
    monkeypatch.setenv("OPENCODE_CONFIG", "/tmp/evil.json")
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", "{}")
    assert "OPENCODE_CONFIG" not in mod.opencode_env("pw") and "OPENCODE_CONFIG_CONTENT" not in mod.opencode_env("pw")
    Path(mod.EFFECTIVE).write_text("{}")
    assert mod.opencode_env("pw")["OPENCODE_CONFIG"] == mod.EFFECTIVE
    os.unlink(mod.EFFECTIVE)
    os.symlink("/etc/passwd", mod.EFFECTIVE)  # a link is not ours to follow
    assert "OPENCODE_CONFIG" not in mod.opencode_env("pw")
