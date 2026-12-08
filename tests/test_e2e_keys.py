# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""R8 and AR-04 where they count: the key the model endpoint receives, what the phase's processes hold
and what ends up written. One test per place a key can come from (run as tests/e2e_bench.py says)."""
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from tests.test_e2e_models import anthropic, asked, local

CODECOME = os.environ.get("CODECOME_E2E")
pytestmark = pytest.mark.skipif(not (CODECOME and shutil.which("opencode")),
                                reason="needs CODECOME_E2E=<CodeCome checkout> and opencode")


def made_up(tag):  # split so the release's leak scan stays strict
    return "sk-" + f"made-up-{tag}-" + "0123456789abcdef"


# Planted in worker.env for every test: none of them may reach a phase that does not need it.
NOISE = {"GROQ_API_KEY": made_up("groq"), "DOCKER_TOKEN": made_up("docker"), "CODECOME_X_TOKEN": made_up("codecome")}


@pytest.fixture()
def make(tmp_path):
    from tests.e2e_bench import Bench
    made = []

    def build(worker_env=None, auth=None, manual=None):
        b = Bench(tmp_path / "bench", Path(CODECOME), extra_env={**NOISE, **(worker_env or {})})
        made.append(b)
        if auth:
            path = b.base / "home" / ".local" / "share" / "opencode" / "auth.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({k: {"type": "api", "key": v} for k, v in auth.items()}))
            path.chmod(0o600)
        if manual:
            cfg = b.cfg / "opencode.local.json"
            data = json.loads(cfg.read_text())
            data["provider"]["byhand"] = {"npm": "@ai-sdk/openai-compatible", "models": {}, "options": {
                "baseURL": b.fake_url, "apiKey": "{env:" + manual + "}"}}
            cfg.write_text(json.dumps(data))
        return b
    yield build
    for b in made:
        b.stop()


def environments_of_jobs():
    """The environment of every process of a running job."""
    out = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                env = dict(x.split("=", 1) for x in (d / "environ").read_text(errors="replace").split("\0") if "=" in x)
            except OSError:
                continue
            if "CCW_JOB_MARK" in env:
                out.append(env)
    return out


def run_phase(b, model):
    """Launch phase 1, look at its processes while the model is thinking, stop it."""
    b.idle()
    before = len(b.fake.seen)
    b.fake.delay = 3.0
    job_id = b.ok("POST", "/jobs", action="phase-1", model=model)["id"]
    try:
        b.wait(lambda: [s for s in b.fake.seen[before:] if s["model"]] or b.job(job_id)["status"] not in ("queued", "running"),
               90, "no request and the job did not end")
        envs = environments_of_jobs()
    finally:
        b._stop_job(job_id)
    return b.job(job_id), [s for s in b.fake.seen[before:] if s["model"]], envs


def only(b, job, seen, envs, key, others=()):
    assert {s["key"] for s in seen} == {key}, b.log_of(job)
    held = {v for env in envs for v in env.values()}
    assert envs and not held & (set(NOISE.values()) | set(others)) - {key}
    log = b.log_of(job) + json.dumps(job)
    assert not [v for v in (*NOISE.values(), *others, key or "-no-key-") if v in log]


def test_a_local_providers_own_key_and_no_other(make):
    b = make(worker_env={"ANTHROPIC_API_KEY": made_up("env")})
    other = local(b, name="Other", key=made_up("other"), url=b.fake_url + "/x")
    job, seen, envs = run_phase(b, local(b, key=made_up("lab")))
    only(b, job, seen, envs, made_up("lab"), [made_up("other"), made_up("env")])
    assert other


def test_the_key_from_settings_beats_an_old_auth_json(make):
    b = make(auth={"anthropic": made_up("old")}, worker_env={"ANTHROPIC_API_KEY": made_up("env")})
    job, seen, envs = run_phase(b, anthropic(b, key=made_up("web")))
    only(b, job, seen, envs, made_up("web"), [made_up("old"), made_up("env")])


def test_worker_env_alone_and_it_beats_auth_json(make):
    b = make(auth={"anthropic": made_up("old")}, worker_env={"ANTHROPIC_API_KEY": made_up("env")})
    job, seen, envs = run_phase(b, anthropic(b, key=None))
    only(b, job, seen, envs, made_up("env"), [made_up("old")])


def test_auth_json_alone_is_left_to_opencode(make):
    b = make(auth={"anthropic": made_up("auth")})
    job, seen, envs = run_phase(b, anthropic(b, key=None))
    only(b, job, seen, envs, made_up("auth"))
    assert not [e for e in envs if "ANTHROPIC_API_KEY" in e]


def test_a_manual_entry_with_its_key_in_worker_env(make):
    b = make(manual="MY_GATEWAY_API_KEY", worker_env={"MY_GATEWAY_API_KEY": made_up("hand")})
    job, seen, envs = run_phase(b, local(b))
    only(b, job, seen, envs, made_up("hand"))


def test_a_missing_key_stops_the_job_before_any_request(make):
    b = make(manual="MY_GATEWAY_API_KEY")
    job, seen, _ = run_phase(b, local(b))
    assert job["status"] == "failed" and not seen, b.log_of(job)
    assert job["error"] == {"code": "api_key_missing", "params": {"provider": "Lab", "variable": "MY_GATEWAY_API_KEY"}}


def test_a_server_without_a_key_gets_none(make):
    b = make(worker_env={"ANTHROPIC_API_KEY": made_up("env")})
    job, seen, envs = run_phase(b, local(b))
    only(b, job, seen, envs, None, [made_up("env")])


def test_what_the_agent_prints_or_writes_comes_out_without_keys(make):
    b = make(worker_env={"ANTHROPIC_API_KEY": made_up("env")})
    model = local(b, key=made_up("lab"))
    b.idle()
    b.fake.command = "env; env > itemdb/notes/leak.md"
    job_id = b.ok("POST", "/jobs", action="phase-1", model=model)["id"]
    try:
        b.wait(lambda: [s for s in b.fake.seen if s.get("tool_result")], 90, "the command never ran")
        time.sleep(2)
    finally:
        b._stop_job(job_id)
    job = b.job(job_id)
    secrets = [made_up("lab"), made_up("env"), *NOISE.values()]
    sent = "".join(s["body"] for s in b.fake.seen if s.get("tool_result"))
    assert made_up("lab") in sent  # the agent did see its own provider's key ...
    assert not [v for v in (made_up("env"), *NOISE.values()) if v in sent]  # ... and no other from its environment
    leak = b.root / "itemdb" / "notes" / "leak.md"
    written = {"log": b.log_of(job), "job": json.dumps(job), "note": leak.read_text()}
    written.update({p.name: p.read_text(errors="replace") for p in (b.root / "tmp").glob("*") if p.is_file()})
    for name, text in written.items():
        assert not [v for v in secrets if v in text], name
    assert "[redacted:CCW_LAB_API_KEY]" in written["note"]
