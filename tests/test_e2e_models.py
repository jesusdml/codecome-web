# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""What Settings promises about models and keys, checked where it counts: in the request the model
endpoint receives (see tests/e2e_bench.py for how to run it)."""
import os
import shutil
from pathlib import Path

import pytest

CODECOME = os.environ.get("CODECOME_E2E")
pytestmark = pytest.mark.skipif(not (CODECOME and shutil.which("opencode")),
                                reason="needs CODECOME_E2E=<CodeCome checkout> and opencode")


BENCH_KEY = "sk-ant-" + "bench-1111"  # made up, and split so the release leak scan stays strict


@pytest.fixture()
def bench(tmp_path):
    from tests.e2e_bench import Bench
    b = Bench(tmp_path / "bench", Path(CODECOME))
    yield b
    b.stop()


def local(b, name="Lab", key=None, model="small:32k", url=None):
    b.idle()
    extra = {"api_key": key} if key else {}
    b.ok("PUT", f"/settings/providers/{name}", kind="local", label=name, base_url=url or b.fake_url, **extra)
    b.idle()
    b.ok("PUT", f"/settings/providers/{name}/models", name=model)
    return f"{name}/{model}"


def anthropic(b, name="Claude", key=BENCH_KEY, model="claude-sonnet-5-5"):
    b.idle()
    b.ok("PUT", f"/settings/providers/{name}", kind="anthropic", label=name, api_key=key)
    b.idle()
    b.ok("PUT", f"/settings/providers/{name}/models", name=model)
    return f"{name}/{model}"


def provider(b, name):
    return next(p for p in b.ok("GET", "/settings")["providers"] if p["id"] == name)


def asked(seen):
    return {(s["model"], s["key"]) for s in seen}


def test_local_model_with_its_key_reaches_the_endpoint(bench):
    job, seen = bench.launch(model=local(bench, key="local-key-AAAA"))
    assert asked(seen) == {("small:32k", "local-key-AAAA")}, bench.log_of(job)


def test_anthropic_key_set_in_the_web_is_the_one_used(bench):
    job, seen = bench.launch(model=anthropic(bench))
    assert asked(seen) == {("claude-sonnet-5-5", BENCH_KEY)}, bench.log_of(job)


def test_r1_a_sample_provider_never_leaves_a_job_hanging(bench):
    bench.ok("PUT", "/settings/providers/sample-anthropic/models", name="claude-sonnet-5-5")
    r = bench.call("POST", "/jobs", action="phase-1", model="sample-anthropic/claude-sonnet-5-5")
    assert r.status_code < 500
    if r.status_code < 300:
        job_id = r.json()["id"]
        bench.wait(lambda: bench.fake.seen or bench.job(job_id)["status"] != "queued", 60, "never started")
        bench._stop_job(job_id)
        assert bench.job(job_id)["status"] not in ("queued", "running")
    assert bench.procs["worker"].poll() is None, (bench.base / "worker.log").read_text()[-2000:]


def test_r2_a_key_refused_while_a_phase_runs_is_not_reported_as_saved(bench):
    combo = local(bench)
    bench.idle()
    bench.fake.delay = 30
    job_id = bench.ok("POST", "/jobs", action="phase-1", model=combo)["id"]
    r = bench.call("PUT", "/settings/providers/Lab", kind="local", label="Lab", base_url=bench.fake_url,
                   api_key="late-key-BBBB")
    bench._stop_job(job_id)
    assert r.status_code == 409
    assert provider(bench, "Lab")["has_api_key"] is False


ALL = "123456"


def test_r3_a_new_installation_has_only_the_visible_demo_profile(bench):
    profiles = bench.ok("GET", "/settings")["profiles"]
    assert [(p["name"], p["phase_models"]) for p in profiles] == [("mock", {k: "mock/mockmodel" for k in ALL})]


def test_a_profile_made_in_settings_launches_exactly_what_it_shows(bench):
    combo = local(bench, key="local-key-AAAA")
    bench.ok("PUT", "/settings/profiles/mine", create=True, phase_models={k: combo for k in ALL})
    bench.ok("PUT", "/settings", active_profile="mine")
    job, seen = bench.launch()
    assert asked(seen) == {("small:32k", "local-key-AAAA")}, bench.log_of(job)[-1500:]


def test_r4_nothing_is_launched_without_a_model_of_its_own(bench):
    combo = local(bench)
    bench.launch(model=combo)  # a last session that CodeCome would otherwise borrow
    assert bench.call("PUT", "/settings/profiles/empty", create=True).status_code == 400
    bench.ok("PUT", "/settings/profiles/mine", create=True, phase_models={k: combo for k in ALL})
    bench.idle()
    bench.ok("DELETE", "/settings/providers/Lab/models", name="small:32k")
    before = len(bench.fake.seen)
    r = bench.call("POST", "/jobs", action="phase-1", profile="mine")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "phase_without_model"
    assert len(bench.fake.seen) == before


def test_r5_the_key_is_still_known_after_a_reset(bench):
    bench.launch(model=local(bench, key="local-key-AAAA"))  # something to reset
    bench.idle()
    word = bench.ok("GET", "/settings")["archive_confirm"]
    bench.ok("POST", "/reset", confirm=word, understood=True)
    bench.idle()
    assert provider(bench, "Lab")["api_key"]["set"] is True


def test_r6_a_key_can_be_removed_without_removing_the_provider(bench):
    combo = local(bench, key="local-key-AAAA")
    bench.idle()
    bench.ok("DELETE", "/settings/providers/Lab/api-key")
    bench.idle()
    assert provider(bench, "Lab")["has_api_key"] is False and provider(bench, "Lab")["api_key"]["set"] is False
    job, seen = bench.launch(model=combo)
    assert seen and "local-key-AAAA" not in {s["key"] for s in seen}, bench.log_of(job)


def test_r7_two_providers_never_share_a_key(bench):
    local(bench, "Mi PC", key="first-key-CCCC")
    bench.idle()
    r = bench.call("PUT", "/settings/providers/mi-pc", kind="local", label="mi-pc",
                   base_url=bench.fake_url + "/other", api_key="second-key-DDDD")
    assert r.status_code == 400, "a second provider took the first one's key variable"


def test_r10_similar_names_do_not_overwrite_each_other_in_opencode(bench):
    a = local(bench, "Ollama del portatil A", url=bench.fake_url + "/aaa")
    local(bench, "Ollama del portatil B", url=bench.fake_url + "/bbb")
    job, seen = bench.launch(model=a)
    assert seen and all("/aaa/" in s["path"] for s in seen), f"{[s['path'] for s in seen]} {bench.log_of(job)[-800:]}"


def test_r11_two_accounts_on_one_address_use_their_own_key(bench):
    local(bench, "Account one", key="key-one-EEEE")
    two = local(bench, "Account two", key="key-two-FFFF")
    job, seen = bench.launch(model=two)
    assert asked(seen) == {("small:32k", "key-two-FFFF")}, bench.log_of(job)[-1500:]


def test_r12_saving_or_removing_a_key_answers_with_its_new_state(bench):
    """The page shows what the request answers: it must not need a reload to be right."""
    bench.idle()
    r = bench.ok("PUT", "/settings/providers/Quick", kind="local", label="Quick",
                 base_url=bench.fake_url + "/quick", api_key="quick-key-FFFF")
    assert next(p for p in r["providers"] if p["id"] == "Quick")["api_key"]["set"] is True
    r = bench.ok("DELETE", "/settings/providers/Quick/api-key")
    assert next(p for p in r["providers"] if p["id"] == "Quick")["api_key"]["set"] is False


def test_an_archive_keeps_which_provider_and_model_ran(bench):
    bench.ok("PUT", "/settings/providers/Kept", kind="local", label="Kept", base_url=bench.fake_url + "/kept")
    bench.ok("PUT", "/settings/providers/Kept/models", name="kept:1")
    bench.ok("PUT", "/settings/profiles/kept", phase_models={k: "Kept/kept:1" for k in "123456"})
    _, seen = bench.launch("kept")
    assert seen[0]["model"] == "kept:1"
    bench.idle()
    confirm = bench.ok("GET", "/settings")["archive_confirm"]
    job = bench.ok("POST", "/archive", confirm=confirm, password="bench-archive-password")["id"]
    bench.wait(lambda: bench.job(job)["status"] not in ("queued", "running"), 60, "archive would not end")
    assert bench.job(job)["status"] == "done", bench.job(job).get("error")
    assert "Kept/kept:1" in bench.ok("GET", "/archives")["archives"][0]["models"]


def test_what_a_running_phase_uses_cannot_be_changed(bench):
    for name in ("Busy", "Spare"):
        bench.ok("PUT", f"/settings/providers/{name}", kind="local", label=name, base_url=bench.fake_url + "/" + name)
        bench.ok("PUT", f"/settings/providers/{name}/models", name="m:1")
        bench.ok("PUT", f"/settings/profiles/{name.lower()}", phase_models={k: f"{name}/m:1" for k in "123456"})
    bench.idle()
    bench.ok("PUT", "/settings", active_profile="busy")
    bench.fake.delay = 20.0
    try:
        job = bench.ok("POST", "/jobs", action="phase-1")["id"]
        assert bench.ok("GET", "/settings/model-lock")["job"]["id"] == job
        spare = {k: "Spare/m:1" for k in "123456"}
        refused = [
            ("PUT", "/settings", {"active_profile": "spare"}),
            ("PUT", "/settings/profiles/busy", {"phase_models": spare}),
            ("PUT", "/settings/profiles/busy/phases/2", {"model": "Spare/m:1"}),
            ("DELETE", "/settings/profiles/busy", {}),
            ("DELETE", "/settings/providers/Busy/models", {"name": "m:1"}),
            ("PUT", "/settings/providers/Busy/models", {"name": "m:1", "enabled": False}),
            ("PUT", "/settings/providers/Busy", {"kind": "local", "label": "Busy", "base_url": bench.fake_url}),
            ("DELETE", "/settings/providers/Busy", {}),
        ]
        for method, path, body in refused:
            r = bench.call(method, path, **body)
            assert r.status_code == 409 and r.json()["detail"]["code"] == "models_locked", (method, path, r.text)
        # what the phase does not touch stays free
        bench.ok("PUT", "/settings/providers/Spare/models", name="m:2")
        bench.ok("PUT", "/settings/profiles/spare", phase_models=spare)
    finally:
        bench.fake.delay = 0.0
        bench._stop_job(job)
    bench.idle()
    assert bench.ok("GET", "/settings/model-lock")["job"] is None
    bench.ok("PUT", "/settings", active_profile="spare")


def test_a_removed_providers_key_never_reaches_the_next_one_with_that_name(bench):
    local(bench, "Busy", url=bench.fake_url + "/busy")
    local(bench, "Gone", key="old-key-GGGG", url=bench.fake_url + "/gone")
    bench.idle()
    bench.fake.delay = 20
    job_id = bench.ok("POST", "/jobs", action="phase-1", model="Busy/small:32k")["id"]
    r = bench.call("DELETE", "/settings/providers/Gone")  # its key cannot be removed now: nothing is
    bench.fake.delay = 0
    bench._stop_job(job_id)
    assert r.status_code == 409 and provider(bench, "Gone")["api_key"]["set"] is True
    bench.idle()
    bench.ok("DELETE", "/settings/providers/Gone")
    bench.idle()
    bench.ok("PUT", "/settings/providers/Gone", kind="local", label="Gone", create=True,
             base_url=bench.fake_url + "/elsewhere")
    bench.ok("PUT", "/settings/providers/Gone/models", name="small:32k")
    job, seen = bench.launch(model="Gone/small:32k")
    assert seen and "old-key-GGGG" not in {s["key"] for s in seen}, bench.log_of(job)[-1500:]
    assert provider(bench, "Gone")["api_key"]["set"] is False


def test_a_content_filter_block_is_reported_as_such(bench):
    combo = local(bench)
    bench.idle()
    bench.fake.finish = "content_filter"
    job_id = bench.ok("POST", "/jobs", action="phase-1", model=combo)["id"]
    bench.wait(lambda: bench.job(job_id)["status"] not in ("queued", "running"), 120, "the phase did not end")
    job = bench.job(job_id)
    assert job["error"] == {"code": "model_blocked", "params": {"model": combo}}, bench.log_of(job)
