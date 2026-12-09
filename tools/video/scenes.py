# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""What the spot shows, for the CURRENT version (tools/video/spot.py runs `scenes(r)`).

Edit THIS file for each release: captions, order, the end card. The demo data come from
tools/seed_demo.py (an audit halfway through: 3 phases done on a local model, CC-0002 exploited with a
recording, CC-0001 confirmed, CC-0003 validating right now). Keep it ~45 s and read-only: never Save,
Launch or Archive anything (the demo is throwaway anyway, but the video should not show it).
"""

LANG = "en"


def scenes(r):
    p = r.p
    v = r.version

    r.mark("login")
    p.mouse.move(520, 300, steps=1)
    r.cap(f"CodeCome Web {v}", "the web face of CodeCome")
    r.wait(700)
    r.login(); r.wait(500)

    r.mark("journey")
    r.cap("The whole audit on one page", "six phases · live state · one click to launch")
    r.to(".hero h1", dx=-60, dy=10, steps=30); r.wait(1300)
    r.to(".hero .term-card", dx=-40, dy=-20, steps=30); r.wait(1500)

    r.mark("hybrid")
    r.cap("")
    r.scroll_to("figure.chart", block="center")
    r.to("figure.chart", dx=-120, dy=-40, steps=35)
    r.cap("Local models where it reads", "phases 1–3 on Ollama: $0.00")
    r.wait(1700)
    r.to("figure.chart", dx=60, dy=55, steps=25)
    r.cap("Claude where it proves", "validation and exploit on Sonnet / Opus")
    r.wait(1700)

    r.mark("matrix")
    r.cap("")
    r.scroll_to("table.matrix", block="center")
    r.to("table.matrix tr", nth=1, dx=-200, steps=35)
    r.cap("Validate and exploit, finding by finding", "real readiness gates · emergency stop")
    r.wait(1400)
    r.to("table.matrix tr", nth=3, dx=120, steps=30); r.wait(1300)

    r.mark("finding")
    r.cap("")
    r.go("/finding/CC-0002", wait_for="figure.cast pre.term")
    r.top()
    r.to(".hero .heroactions .btn", dx=-20, steps=30)
    r.cap("Every finding to PDF or Markdown", "with its evidence and remediation")
    r.wait(1500)
    r.scroll_to("figure.cast", block="center")
    r.to("figure.cast .ctrl .btn.primary", steps=30)
    r.cap("…and the exploit, replayed", "the recording of the proof of concept")
    p.locator("figure.cast select").select_option("4")
    r.click("figure.cast .ctrl .btn.primary", steps=8)
    r.wait(2600)

    r.mark("rules")
    r.cap("")
    r.scroll_to(".detections", block="center")
    r.to(".detections h3", dx=40, steps=30)
    r.cap("New: detection rules (YARA)", "written by a model, tested against the exploit")
    r.wait(1500)
    r.to(".detections .detrules li", dx=-60, steps=25); r.wait(1500)

    r.mark("profiles")
    r.cap("")
    r.go("/settings/models", wait_for=".profilerow")
    r.scroll_to(".profilerow", block="center")
    r.to(".profilerow:has-text('Hybrid')", dx=-300, steps=30)
    r.cap("Your providers, your profiles", "mix any model, phase by phase")
    r.wait(900)
    r.click(".profilerow:has-text('Hybrid') button:has-text('Edit')", steps=25)
    p.wait_for_selector(".modal .phasegrid")
    r.to(".modal .phasegrid", dx=-80, dy=-30, steps=30); r.wait(2000)
    r.click(".modal .modalbtns button:has-text('Close')", steps=25)
    r.wait(300)

    r.mark("users")
    r.cap("")
    r.go("/settings/users", wait_for=".userprofile")
    r.scroll_to(".userlist", block="center")
    r.to(".userrow:has-text('laura') .userprofile", steps=30)
    r.cap("New: accounts for your team", "each person audits with the profile you give them")
    r.wait(1900)
    r.to(".userrow:has-text('marcos') .userprofile", steps=20)
    r.cap("Two-step sign-in included", "any authenticator app")
    r.wait(1700)

    r.mark("start")
    r.cap("")
    r.pretend_empty_src()
    r.go("/", wait_for=".hero .heroactions")
    r.top()
    r.to(".hero .heroactions .btn.ondark", steps=35)
    r.cap("Try it in one click", "sample project + mock model: no GPU, no key, no cost")
    r.wait(2200)
    r.pretend_empty_src(False)

    r.mark("end")
    r.end_card(f"CodeCome Web {v}",
               "Team accounts · Two-step sign-in · Detection rules · Hybrid models · One-step installer",
               "for CodeCome · codecome.ai · GPL-3.0 / AGPL-3.0")
