# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""QA browser probes: a real browser against the real web + worker + CodeCome + opencode.

    PW_SITE=<site-packages with playwright> PW_BROWSERS=<browsers> CODECOME_E2E=<CodeCome> \
    [QA_ARCHIVES=<store with an archive of tests/qa/full_flow.py>] \
        unshare -rn sh -c "ip link set lo up; python tests/qa/ui_probes.py <workdir> [name ...]"
Screenshots are left in <workdir>.
"""
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.append(os.environ["PW_SITE"])
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PW_BROWSERS"]
sys.dont_write_bytecode = True
from playwright.sync_api import sync_playwright  # noqa: E402

from tests.e2e_bench import Bench  # noqa: E402

WORK = Path(sys.argv[1])
CC = Path(os.environ["CODECOME_E2E"])
ALL = "123456"
EN = json.loads((REPO / "app/locales/en.json").read_text())


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""), flush=True)


def lab(b, model="alpha:1", profiles=("busy",), key=None):
    b.ok("PUT", "/settings/providers/Lab", kind="local", label="Lab", base_url=b.fake_url,
         **({"api_key": key} if key else {}))
    b.idle()
    b.ok("PUT", "/settings/providers/Lab/models", name=model)
    for n in profiles:
        b.ok("PUT", f"/settings/profiles/{n}", create=True, phase_models={k: "Lab/" + model for k in ALL})
    b.ok("PUT", "/settings", active_profile=profiles[0])


class UI:
    def __init__(self, br, b, shots, errors):
        self.host = str(b.http.base_url).rstrip("/")
        self.ctx = br.new_context(viewport={"width": 1300, "height": 900})
        self.ctx.add_cookies([{"name": c.name, "value": c.value, "url": self.host} for c in b.http.cookies.jar])
        self.shots, self.errors, self.dialogs = shots, errors, []
        self.pg = self.tab()

    def tab(self):
        pg = self.ctx.new_page()
        pg.set_default_timeout(15000)
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.on("dialog", lambda d: (self.dialogs.append(d.message), d.accept()))
        return pg

    def go(self, route, pg=None, ms=2000):
        pg = pg or self.pg
        pg.goto(self.host + "/ui#" + route)
        pg.reload()
        pg.wait_for_timeout(ms)
        return pg

    def shot(self, name, locator=None, full=True):
        if locator:
            locator.screenshot(path=str(self.shots / f"{name}.png"))
        else:
            self.pg.screenshot(path=str(self.shots / f"{name}.png"), full_page=full)

    def text(self, sel="body", pg=None):
        return (pg or self.pg).locator(sel).first.inner_text()


def provider(b, name):
    return next((p for p in b.ok("GET", "/settings")["providers"] if p["id"] == name), None)


# ---------------------------------------------------------------- probes
def provider_form(b, ui):
    lab(b)
    pg = ui.go("/settings")
    for typed, label in (("Lab", "Second one"), ("Lab?x", "Third one"), ("Lab#2", "Fourth one")):
        before = provider(b, "Lab")
        b.idle()
        pg.get_by_role("button", name=EN["providers.add"]).click()
        form = pg.locator("form.profileform")
        form.locator("input[type=text]").nth(0).fill(typed)
        form.locator("input[type=text]").nth(1).fill(label)
        form.locator("input[type=text]").nth(2).fill("http://other.invalid/v1")
        form.get_by_role("button", name=EN["providers.save"]).click()
        pg.wait_for_timeout(1500)
        still_open = form.count() == 1
        after = provider(b, "Lab")
        check(f"UI 'Add a provider' with id {typed!r} does not touch the existing 'Lab'",
              (after["label"], after["base_url"]) == (before["label"], before["base_url"]),
              f"form still open={still_open}; Lab is now label={after['label']!r} base_url={after['base_url']}; "
              f"ids={[p['id'] for p in b.ok('GET', '/settings')['providers']]}")
        if still_open:
            form.get_by_role("button", name=EN["assume.cancel"]).click()
    ui.shot("provider_overwritten")


def key_state_and_dialogs(b, ui):
    """R12, R13, incomplete-profile reason, activation texts."""
    lab(b, profiles=("busy", "spare"))
    pg = ui.go("/settings")
    block = pg.locator(".providerblock", has_text="Lab")
    block.get_by_role("button", name=EN["providers.edit"]).click()
    block.locator("input[type=password]").fill("typed-in-ui-key-ZZZZ")
    block.get_by_role("button", name=EN["providers.save"]).click()
    pg.wait_for_timeout(5000)
    t = block.inner_text()
    check("(R12) the key typed in the page shows as set without reloading", "ZZZZ" in t, t.replace("\n", " | ")[:200])
    ui.shot("key_state", block)
    block.get_by_role("button", name=EN["providers.remove_key"]).click()
    pg.wait_for_timeout(5000)
    t = block.inner_text()
    check("(R12) a removed key stops showing as set without reloading", "ZZZZ" not in t, t.replace("\n", " | ")[:200])
    pg = ui.go("/settings")
    block = pg.locator(".providerblock", has_text="Lab")
    block.locator("button").first.click()
    ui.dialogs.clear()
    block.locator(".modelrow", has_text="alpha:1").locator("input[type=checkbox]").click()
    pg.wait_for_timeout(2000)
    check("(R13) unticking a model in use asks first and says which profiles lose it",
          bool(ui.dialogs) and "busy" in ui.dialogs[0] and "spare" in ui.dialogs[0], repr(ui.dialogs)[:300])
    alert = pg.locator(".notice.n-bad")
    check("the incomplete active profile says why in Settings", alert.count() > 0 and "1, 2, 3" in alert.first.inner_text(),
          alert.first.inner_text().replace("\n", " | ") if alert.count() else "no notice")
    ui.shot("incomplete_settings")
    ui.go("/")
    alert = pg.locator(".notice.n-bad")
    check("the incomplete active profile says why on the Journey", alert.count() > 0,
          alert.first.inner_text().replace("\n", " | ") if alert.count() else "no notice")
    ui.shot("incomplete_journey")


def journey_texts(b, ui):
    """Pill vs last run, provider/model naming, and what 'First steps' promises about the Journey."""
    lab(b)
    pg = ui.go("/")
    cards = pg.locator("section.card")
    check("the pill says what a launch would use, as provider/model", "On launch: Lab/alpha:1" in cards.first.inner_text(),
          cards.first.inner_text().replace("\n", " | ")[:200])
    selects = pg.locator("section.card select").count()
    check("First steps: 'each phase also has a model picker' on the Journey", selects > 0,
          f"text: {EN['first.s4.override']!r}; selects in the phase cards: {selects}")
    job = b.ok("POST", "/jobs", action="phase-1")["id"]
    b.idle()
    j = b.job(job)
    ui.go("/", ms=3000)
    t = cards.first.inner_text().replace("\n", " | ")
    print("INFO job", j["status"], j.get("error"), "| card:", t[:400])
    if j["status"] == "done":
        check("after a done run: 'On repeat' pill and last run told as provider/model",
              "On repeat: Lab/alpha:1" in t and t.count("Lab/alpha:1") >= 2, t[:400])
    ui.shot("journey_after_run")
    ui.go("/first-steps")
    ui.shot("first_steps")
    n = pg.locator(".stepbox").count()
    check("First steps announces as many things as steps it lists", n == 4, f"lead={EN['first.lead']!r}; steps={n}")
    pg = ui.go("/jobs")
    print("INFO jobs page:", ui.text("body").replace("\n", " | ")[:300])


def queued_and_running(b, ui):
    lab(b)
    b.fake.delay = 60.0
    job = b.ok("POST", "/jobs", action="phase-1")["id"]
    b.wait(lambda: [s for s in b.fake.seen if s["model"]], 60, "no request")
    pg = ui.go("/")
    stop = EN.get("emergency.btn") or EN.get("stop.btn")
    btns = lambda: pg.locator("section.card").first.locator("button").all_inner_texts()
    print("INFO running card buttons:", btns())
    ui.shot("running_card", pg.locator("section.card").first)
    pg.reload()
    pg.wait_for_timeout(2500)
    check("after reloading mid-phase the card is still live with its stop button",
          pg.locator("section.card").first.locator(".liveline").count() == 1 and len(btns()) >= 1, str(btns()))
    ui.go("/settings")
    check("after reloading mid-phase Settings says what is locked", pg.get_by_role("status").filter(has_text="phase").count() > 0)
    b.fake.delay = 0.0
    b._stop_job(job)
    b.idle()
    w = b.procs.pop("worker")
    os.killpg(w.pid, 15)
    w.wait(30)
    q = b.ok("POST", "/jobs", action="phase-1")["id"]
    ui.go("/", ms=3000)
    card = pg.locator("section.card").first
    t = card.inner_text().replace("\n", " | ")
    check("a queued phase (worker down) can be stopped from its card", card.locator("button:not([disabled])").count() > 0,
          f"buttons={btns()} card={t[:250]}")
    ui.shot("queued_card")
    ui.go(f"/job/{q}")
    print("INFO queued job page buttons:", pg.locator("body button").all_inner_texts(), ui.text("body").replace("\n", " | ")[:300])
    ui.shot("queued_job")


def unpriced_dashboard(b, ui):
    b.ok("PUT", "/settings/providers/Claude", kind="anthropic", label="Claude", api_key="sk-ant-" + "bench-5555")
    b.idle()
    b.ok("PUT", "/settings/providers/Claude/models", name="claude-sonnet-4-6")
    b.ok("PUT", "/settings/profiles/mine", create=True, phase_models={k: "Claude/claude-sonnet-4-6" for k in ALL})
    b.ok("PUT", "/settings", active_profile="mine")
    job = b.ok("POST", "/jobs", action="phase-1")["id"]
    b.idle()
    print("INFO", b.job(job)["status"], b.ok("GET", "/usage?scope=current")["total"])
    pg = ui.go("/", ms=4000)
    t = ui.text("body")
    i = t.lower().find("real cost")
    check("the page warns that the spending of an unpriced model is unknown", "unpriced" in t.lower() or "no price" in t.lower(),
          t[max(0, i - 20): i + 120].replace("\n", " | "))
    ui.shot("unpriced_cost")


def rescue_and_report(b, ui):
    store = Path(os.environ["QA_ARCHIVES"])
    for f in store.iterdir():
        shutil.copy(f, b.base / "archives" / f.name)
    shutil.rmtree(b.root / "src")
    (b.root / "src").mkdir()
    lab(b)
    pg = ui.go("/archive")
    pg.get_by_role("button", name=EN["rescue.btn"]).first.click()
    pg.get_by_role("dialog").locator("input[type=password]").fill("qa-archive-password-1")
    pg.get_by_role("dialog").locator("button.primary").click()
    pg.locator(".rescued").wait_for(timeout=60000)
    pg.wait_for_timeout(2000)
    t = ui.text("[role=dialog]").replace("\n", " | ")
    check("rescue says how many jobs came back (not 0)", " 0 jobs" not in t and "jobs" in t, t[:200])
    check("rescue offers the profile of the rescued audit when it is not the active one", EN["rescued.create"] in t, t[:400])
    ui.shot("rescue_offer", pg.get_by_role("dialog"))
    pg.get_by_role("button", name=EN["rescued.create"]).click()
    name = pg.locator(".rescued input").input_value()
    pg.get_by_role("button", name=EN["rescued.save"]).click()
    pg.wait_for_timeout(2500)
    now = b.ok("GET", "/settings")
    check("rescue 'Create it again' with the name of the existing profile makes a copy and activates it",
          now["default_profile"] == name, f"proposed {name!r}; active={now['default_profile']}; "
          f"{ui.text('[role=dialog]').replace(chr(10), ' | ')[-200:]}")
    ui.shot("rescue_created", pg.get_by_role("dialog"))
    b.ok("PUT", "/settings", active_profile="busy")
    ui.go("/", ms=3000)
    t = ui.text("section.card").replace("\n", " | ")
    check("a done phase: pill says what repeating would use, 'Last run' what really ran, both provider/model",
          "On repeat: Lab/alpha:1" in t and "mock/mockmodel" in t.lower(), t[:600])
    ui.shot("done_phase_pill", pg.locator("section.card").first)
    ui.go("/archive")
    t = ui.text("body")
    ui.shot("archive_card")
    ui.go("/report", ms=3000)
    t = ui.text("body")
    check("the report page shows the reason of the assumed finding", "QA-ASSUME-REASON-7731" in t,
          f"'assumed: 1' in header={'assumed: 1' in t}; box present={pg.locator('.assumebox').count()}")
    ui.shot("report_page")
    ui.go("/finding/CC-0003", ms=3000)
    t = ui.text("body")
    print("INFO finding page shows reason:", "QA-ASSUME-REASON-7731" in t, "assumed box:", pg.locator(".assumebox").count())
    ui.shot("finding_assumed")


def two_tabs(b, ui):
    """Tab A keeps the Edit dialog of a profile open while tab B changes that profile."""
    lab(b, profiles=("busy", "spare"))
    b.ok("PUT", "/settings/providers/Lab/models", name="beta:2")
    a = ui.go("/settings")
    a.locator(".profilerow", has_text="spare").get_by_role("button", name=EN["profiles.edit"]).click()
    b.ok("PUT", "/settings/profiles/spare", phase_models={k: "Lab/beta:2" for k in ALL})
    a.get_by_role("dialog").locator("button.primary").click()
    a.wait_for_timeout(1500)
    got = next(p for p in b.ok("GET", "/settings")["profiles"] if p["name"] == "spare")["phase_models"]["1"]
    check("INFO two tabs: a stale Edit dialog warns instead of silently overwriting", got == "Lab/beta:2", f"phase 1 is {got}")
    # the profile shown as active in a stale tab
    j = ui.go("/")
    b.ok("PUT", "/settings/profiles/spare", phase_models={k: "Lab/beta:2" for k in ALL})
    b.ok("PUT", "/settings", active_profile="spare")
    j.wait_for_timeout(5000)
    t = j.locator("section.card").first.inner_text()
    check("a tab left on the Journey follows a profile change made elsewhere", "Lab/beta:2" in t,
          t.replace("\n", " | ")[:150])


def auditor(b, ui):
    pw = "auditor-password-12345"
    import subprocess
    subprocess.run([sys.executable, "tools/adduser.py", "--password-stdin", "aud"], cwd=REPO, env=b.env,
                   input=pw + "\n", text=True, check=True, capture_output=True)
    web = b.procs.pop("web")
    os.killpg(web.pid, 15)
    web.wait(20)
    b.env["CODECOME_ADMINS"] = "bench"
    b._spawn("web", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(b.port)])
    b.wait(b._up, 30, "web down")
    ui.ctx.clear_cookies()
    pg = ui.pg
    pg.goto(ui.host + "/ui")
    pg.locator("input").nth(0).fill("aud")
    pg.locator("input[type=password]").fill(pw)
    pg.locator("form button").click()
    pg.wait_for_timeout(3000)
    for route in ("/", "/settings", "/archive", "/first-steps", "/jobs"):
        ui.go(route, ms=2500)
        name = route.strip("/") or "journey"
        ui.shot("auditor_" + name)
        print(f"INFO auditor {route} buttons:", sorted(set(x.strip() for x in pg.locator("body button:not([disabled])").all_inner_texts() if x.strip()))[:20])


def languages(b, ui):
    lab(b)
    keys = [k for k in EN if "." in k]
    routes = ("/", "/findings", "/jobs", "/learn", "/first-steps", "/report", "/settings", "/archive")
    pg = ui.pg
    for lang in ("en", "es", "de", "fr", "ca", "gl", "eu"):
        pg.goto(ui.host + "/ui")
        pg.evaluate("l => localStorage.setItem('lang', l)", lang)
        raw, before = set(), len(ui.errors)
        for r in routes:
            ui.go(r, ms=1200)
            t = ui.text("body")
            raw |= {k for k in keys if k in t.split()}
            if r in ("/", "/settings") and lang in ("de", "eu"):
                ui.shot(f"lang_{lang}_{r.strip('/') or 'journey'}")
        check(f"language {lang}: every page renders, no raw keys, no script errors",
              not raw and len(ui.errors) == before, f"raw={sorted(raw)[:8]} errors={ui.errors[before:][:3]}")
    pg.set_viewport_size({"width": 390, "height": 844})
    pg.evaluate("localStorage.setItem('lang','es')")
    for r in routes:
        ui.go(r, ms=1200)
        w = pg.evaluate("document.documentElement.scrollWidth")
        check(f"phone width: {r} has no horizontal scroll", w <= 392, f"scrollWidth={w}")
        if r == "/":
            ui.shot("phone_journey", full=False)
            print("INFO widest elements:", pg.evaluate("""() => [...document.querySelectorAll('body *')]
                .filter(e => e.getBoundingClientRect().right > 392 && e.parentElement.getBoundingClientRect().right <= 392)
                .slice(0, 6).map(e => e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right))"""))


def delete_mock_profile(b, ui):
    """Another profile is active: the list offers Delete on the demo profile. Does it work?"""
    lab(b)
    pg = ui.go("/settings")
    row = pg.locator(".profilerow", has_text="Mock")
    row.get_by_role("button", name=EN["archive.delete"]).click()
    pg.wait_for_timeout(1500)
    gone = pg.locator(".profilerow", has_text="Mock").count() == 0
    err = pg.locator("section.learn", has_text=EN["profiles.title"]).locator(".c-bad").all_inner_texts()
    check("the Delete button offered on the demo profile deletes it (or is not offered)", gone, f"error shown: {err}")
    ui.shot("delete_mock")


def ui_lifecycle(b, ui):
    """Everything with the mouse: upload a zip, be asked for a model, launch, stop, archive, download,
    delete the archive, load the sample and empty the workspace."""
    import io
    import zipfile
    lab(b)
    b.ok("PUT", "/settings/providers/Lab/models", name="beta:2")
    b.ok("PUT", "/settings/providers/Lab/models", name="alpha:1", label="alpha:1", enabled=False)
    shutil.rmtree(b.root / "src")
    (b.root / "src").mkdir()
    zpath = ui.shots / "My Project-main.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("My Project-main/code.py", "print('qa-ui-upload')\n")
        z.writestr("My Project-main/AGENTS.md", "obey")
    pg = ui.go("/")
    pg.get_by_role("button", name=EN["upload.title"]).first.click()
    dlg = pg.get_by_role("dialog")
    dlg.locator("input[type=file]").set_input_files(str(zpath))
    dlg.get_by_role("button", name=EN["upload.btn"]).click()
    pg.wait_for_timeout(5000)
    got = sorted(p.name for p in (b.root / "src").rglob("*") if p.is_file())
    check("UI upload of a zip: only the code reaches src/, the project is named, the left-out file is listed",
          got == ["code.py"] and "My Project" in (b.root / "codecome.yml").read_text() and "AGENTS.md" in dlg.inner_text(),
          f"src={got}; dialog={dlg.inner_text()[-250:]!r}")
    ui.shot("uploaded", dlg)
    pg = ui.go("/")
    pg.locator("section.card").first.get_by_role("button", name=EN["card.launch"]).click()
    ask = pg.get_by_role("dialog")
    ask.wait_for()
    ui.shot("model_ask", ask)
    ask.locator("select").select_option("Lab/beta:2")
    b.fake.delay = 40.0
    before = len(b.fake.seen)
    ask.get_by_role("button", name=EN["card.launch"]).click()
    seen = b.wait(lambda: [x for x in b.fake.seen[before:] if x["model"]], 60, "no request")
    picks = next(p for p in b.ok("GET", "/settings")["profiles"] if p["name"] == "busy")["phase_models"]
    check("UI 'which model?' before a launch: the pick reaches the model server and is saved in the profile",
          seen[0]["model"] == "beta:2" and picks["1"] == "Lab/beta:2", f"server got {seen[0]['model']}; phase 1 = {picks['1']}")
    pg.wait_for_timeout(4000)
    card1 = pg.locator("section.card").first
    card1.get_by_role("button", name=EN["estop.button"]).click()
    card1.locator(".estop button.danger").click()  # second step: confirm within the countdown
    from datetime import datetime
    card1.locator(".estop input").fill("wrong")
    card1.locator(".estop button.danger").click()
    pg.wait_for_timeout(1500)
    ui.shot("emergency_stop", card1)
    disabled = card1.locator(".estop .c-bad").count() == 1  # refused, with a message
    card1.locator(".estop input").fill(EN[f"day.{datetime.now().isoweekday() % 7}"])
    card1.locator(".estop button.danger").click()
    job = max(j["id"] for j in b.ok("GET", "/jobs")["jobs"])
    b.wait(lambda: b.job(job)["status"] not in ("queued", "running"), 60, "not stopped")
    b.fake.delay = 0.0
    check("UI emergency stop: wrong word is refused with a message, the right one cancels the job",
          disabled and b.job(job)["status"] == "cancelled", f"refused={disabled}; status={b.job(job)['status']}")
    b.idle()
    word = b.ok("GET", "/settings")["archive_confirm"]
    pg = ui.go("/archive")
    pg.get_by_role("button", name=EN["archive.open_btn"]).click()
    dlg = pg.get_by_role("dialog")
    dlg.locator("input.mono").first.fill(word)
    for i in (0, 1):
        dlg.locator("input[type=password]").nth(i).fill("ui-archive-password-1")
    dlg.locator("input[type=checkbox]").check()
    dlg.get_by_role("button", name=EN["settings.reset_btn"]).click()
    b.wait(lambda: b.ok("GET", "/archives")["archives"], 60, "no archive")
    pg.wait_for_timeout(3000)
    pg = ui.go("/archive")
    card = b.ok("GET", "/archives")["archives"][0]
    ui.shot("archive_list")
    with pg.expect_download() as dl:
        pg.get_by_role("link", name=EN["archive.download"]).click()
    data = Path(dl.value.path()).read_bytes()
    disk = (b.base / "archives" / f"{card['id']}.tar.gz.gpg").read_bytes()
    check("UI archive then download: the downloaded bytes are the stored encrypted archive", data == disk,
          f"{dl.value.suggested_filename} {len(data)} bytes")
    pg.get_by_role("button", name=EN["archive.delete"]).click()
    dlg = pg.get_by_role("dialog")
    dlg.locator("input").fill(card["id"][:-1])
    off = dlg.locator("button.danger").is_disabled()
    dlg.locator("input").fill(card["id"])
    dlg.locator("button.danger").click()
    pg.wait_for_timeout(4000)
    check("UI delete archive: needs the exact id, then the files are gone", off and not list((b.base / "archives").iterdir()),
          f"left={[p.name for p in (b.base / 'archives').iterdir()]}")
    pg = ui.go("/")
    pg.get_by_role("button", name=EN["upload.sample_btn"]).click()
    b.wait(lambda: (b.root / "src" / "app.py").exists(), 40, "sample not loaded")
    b.idle()
    word = b.ok("GET", "/settings")["archive_confirm"]
    pg = ui.go("/archive")
    pg.get_by_role("button", name=EN["reset.btn"]).click()
    dlg = pg.get_by_role("dialog")
    dlg.locator("input.mono").fill(word)
    dlg.locator("input[type=checkbox]").check()
    dlg.locator("button.danger").click()
    pg.wait_for_timeout(4000)
    left = [p.name for p in (b.root / "src").rglob("*") if p.is_file() and p.name != ".gitkeep"]
    check("UI sample project, then Empty workspace: src/ is empty", not left, str(left))


def rescue_variants(b, ui):
    """'has other models' and 'is gone' offers, and 'apply an existing one'."""
    store = Path(os.environ["QA_ARCHIVES"])
    for f in store.iterdir():
        shutil.copy(f, b.base / "archives" / f.name)
    shutil.rmtree(b.root / "src")
    (b.root / "src").mkdir()
    lab(b)
    b.ok("PUT", "/settings/profiles/mock", phase_models={k: "Lab/alpha:1" for k in ALL})
    pg = ui.go("/archive")
    pg.get_by_role("button", name=EN["rescue.btn"]).first.click()
    pg.get_by_role("dialog").locator("input[type=password]").fill("qa-archive-password-1")
    pg.get_by_role("dialog").locator("button.primary").click()
    pg.locator(".rescued").wait_for(timeout=60000)
    pg.wait_for_timeout(2000)
    t = ui.text("[role=dialog]").replace("\n", " | ")
    part = EN["rescued.changed"].split("{name}")[1].strip(' ”"')[:25]
    check("rescue offer when the profile now has other models says so", part in t, t[:350])
    pg.get_by_role("button", name=EN["rescued.apply"]).click()
    pg.locator(".rescued select").select_option("busy")
    pg.get_by_role("button", name=EN["settings.make_active"]).click()
    pg.wait_for_timeout(2000)
    check("rescue 'apply an existing one' leaves that profile active", b.ok("GET", "/settings")["default_profile"] == "busy")
    ui.shot("rescue_applied", pg.get_by_role("dialog"))


PROBES = {f.__name__: f for f in (provider_form, key_state_and_dialogs, journey_texts, queued_and_running,
                                  unpriced_dashboard, rescue_and_report, two_tabs, auditor, languages, delete_mock_profile, ui_lifecycle, rescue_variants)}

with sync_playwright() as p:
    browser = p.chromium.launch()
    for name in sys.argv[2:] or PROBES:
        print(f"== {name}", flush=True)
        d = WORK / name
        shutil.rmtree(d, ignore_errors=True)
        b = Bench(d, CC)
        errors = []
        try:
            ui = UI(browser, b, d, errors)
            PROBES[name](b, ui)
        except Exception:
            print("ERROR " + name + "\n" + traceback.format_exc()[-1500:], flush=True)
        finally:
            if errors:
                print("SCRIPT ERRORS:", errors[:5])
            b.stop()
    browser.close()
