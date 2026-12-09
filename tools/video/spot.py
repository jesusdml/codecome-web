#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Records the short promotional spot (no voice: big captions that follow the pointer) of CodeCome Web
against the INVENTED demo data of tools/seed_demo.py. Nothing real is touched: a throwaway demo dir, a
throwaway user with a random password, a local server on 127.0.0.1.

The machinery lives here and does not change between versions; WHAT is shown lives in
tools/video/scenes.py (one `scenes(r)` function). For a new version, edit scenes.py and re-run:

    tools/video/make-spot.sh                  # -> media/codecome-web-<version>-spot.mp4 + a contact sheet

Needs a Python with Playwright and its Chromium (SPOT_PYTHON, PLAYWRIGHT_BROWSERS_PATH), ffmpeg, and
CodeCome's tools/ for real readiness gates (CODECOME_TOOLS; optional).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = ROOT / ".venv" / "bin" / "python"
USER = "ana"  # the demo's user (seed_demo.py writes jobs as "ana")

# A visible pointer (headless video has none) and the caption box that travels WITH it, so the eye never
# has to jump. Light theme and English unless a scene changes them.
INIT = """
try { if (!sessionStorage.getItem('spot')) { localStorage.setItem('lang', '__LANG__');
  localStorage.setItem('theme', 'light'); sessionStorage.setItem('spot', '1'); } } catch (e) {}
window.addEventListener('DOMContentLoaded', () => {
  const c = document.createElement('div'); c.id = '__cur';
  Object.assign(c.style, {position:'fixed', left:'0', top:'0', width:'22px', height:'22px', marginLeft:'-11px', marginTop:'-11px',
    borderRadius:'50%', border:'3px solid #f18f1d', background:'rgba(241,143,29,.18)', zIndex:2147483646, pointerEvents:'none',
    transition:'transform .06s linear, background .15s'});
  document.body.appendChild(c);
  const cap = document.createElement('div'); cap.id = '__cap';
  Object.assign(cap.style, {position:'fixed', left:'0px', top:'0px', zIndex:2147483647, pointerEvents:'none', maxWidth:'560px',
    padding:'11px 20px 11px 16px', borderLeft:'6px solid #f18f1d', borderRadius:'10px', background:'rgba(11,13,16,.88)',
    color:'#fff', font:'800 26px/1.2 Inter, system-ui, sans-serif', letterSpacing:'-.01em', opacity:'0',
    transition:'opacity .35s ease, left .45s cubic-bezier(.2,.7,.2,1), top .45s cubic-bezier(.2,.7,.2,1)',
    boxShadow:'0 10px 32px rgba(0,0,0,.35)'});
  const sub = document.createElement('div'); sub.id = '__sub';
  Object.assign(sub.style, {font:'500 16px/1.3 Inter, system-ui, sans-serif', color:'#f6c48a', marginTop:'3px'});
  cap.appendChild(document.createElement('span')); cap.appendChild(sub);
  document.body.appendChild(cap);
  window.__mx = window.__mx || innerWidth / 2; window.__my = window.__my || innerHeight / 2;
  window.__place = () => {
    const r = cap.getBoundingClientRect();
    let x = window.__mx + 26, y = window.__my + 30;
    if (x + r.width > innerWidth - 12) x = Math.max(12, window.__mx - r.width - 26);
    if (y + r.height > innerHeight - 12) y = window.__my - r.height - 30;
    cap.style.left = x + 'px'; cap.style.top = y + 'px';
  };
  document.addEventListener('mousemove', e => {
    c.style.transform = `translate(${e.clientX}px, ${e.clientY}px)`;
    window.__mx = e.clientX; window.__my = e.clientY; window.__place();
  }, true);
  document.addEventListener('mousedown', () => { c.style.background = 'rgba(241,143,29,.6)'; }, true);
  document.addEventListener('mouseup', () => { c.style.background = 'rgba(241,143,29,.18)'; }, true);
});
"""

CAPTION = """([t, s]) => { const c = document.getElementById('__cap'); if (!c) return;
  c.firstChild.textContent = t; document.getElementById('__sub').textContent = s || '';
  window.__place && window.__place(); c.style.opacity = t ? '1' : '0'; }"""

END = """([title, line, foot]) => { const e = document.createElement('div');
  Object.assign(e.style, {position:'fixed', inset:'0', zIndex:2147483647, display:'flex', flexDirection:'column',
    alignItems:'center', justifyContent:'center', gap:'14px', background:'radial-gradient(circle at 30% 20%, #173a7a, #0b0d10 70%)',
    color:'#fff', font:'800 64px/1.1 Inter, system-ui, sans-serif', opacity:'0', transition:'opacity .5s ease', textAlign:'center'});
  const mk = (txt, css) => { const d = document.createElement('div'); d.textContent = txt; d.style.cssText = css; return d; };
  const t = document.createElement('div'); const sq = mk('\\u25A0 ', 'display:inline;color:#f18f1d'); t.appendChild(sq);
  t.appendChild(document.createTextNode(title)); e.appendChild(t);
  e.appendChild(mk(line, 'font:500 26px Inter,system-ui;color:#c9c6bd;max-width:1100px'));
  e.appendChild(mk(foot, 'font:500 20px JetBrains Mono,monospace;color:#8a8f99;margin-top:18px'));
  document.body.appendChild(e); requestAnimationFrame(() => { e.style.opacity = '1'; }); }"""


class Rec:
    """What a scene can do. Every move is slow enough for the caption to follow."""

    def __init__(self, page, base: str, password: str, version: str):
        self.p, self.base, self.version = page, base, version
        self._pw = password
        self.t0 = time.monotonic()
        self.marks: list[dict] = []

    # -- timeline
    def mark(self, name: str) -> None:
        self.marks.append({"scene": name, "t": round(time.monotonic() - self.t0, 2)})

    def wait(self, ms: int) -> None:
        self.p.wait_for_timeout(ms)

    # -- captions and pointer
    def cap(self, title: str = "", sub: str = "") -> None:
        self.p.evaluate(CAPTION, [title, sub])

    def to(self, sel: str, dx: float = 0, dy: float = 0, steps: int = 35, nth: int = 0, scroll: bool = True) -> None:
        """Glide to the centre of an element (+ offset). Scrolls it into view first, smoothly enough."""
        loc = self.p.locator(sel).nth(nth)
        if scroll:
            loc.scroll_into_view_if_needed()
        box = loc.bounding_box()
        if not box:
            raise RuntimeError(f"not visible: {sel} #{nth}")
        self.p.mouse.move(box["x"] + box["width"] / 2 + dx, box["y"] + box["height"] / 2 + dy, steps=steps)

    def click(self, sel: str, nth: int = 0, **kw) -> None:
        self.to(sel, nth=nth, **kw)
        self.wait(200)
        self.p.mouse.down(); self.p.mouse.up()

    def wheel(self, dy: int, steps: int = 12) -> None:
        for _ in range(steps):
            self.p.mouse.wheel(0, dy / steps)
            self.wait(30)

    def scroll_to(self, sel: str, block: str = "center") -> None:
        self.p.evaluate("([s, b]) => document.querySelector(s).scrollIntoView({block: b, behavior: 'smooth'})", [sel, block])
        self.wait(700)

    def top(self) -> None:
        self.p.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})"); self.wait(500)

    # -- navigation (in-app hash routes: the caption survives)
    def go(self, route: str, wait_for: str | None = None) -> None:
        self.p.evaluate("r => { location.hash = '#' + r; }", route)
        if wait_for:
            self.p.wait_for_selector(wait_for)
        self.wait(250)

    def pretend_empty_src(self, on: bool = True) -> None:
        """The browser sees an empty src/ (the 'start an audit' screen) without touching the demo."""
        def handler(route):
            r = route.fetch(); data = r.json(); data["src_empty"] = True
            route.fulfill(response=r, json=data)
        if on:
            self.p.route("**/api/settings", handler)
        else:
            self.p.unroute("**/api/settings")

    def login(self) -> None:
        self.p.locator("input[name=u]").click()
        self.p.keyboard.type(USER, delay=90); self.p.keyboard.press("Enter")
        self.p.keyboard.type(self._pw, delay=30); self.wait(300); self.p.keyboard.press("Enter")
        self.p.wait_for_selector(".hero")

    def end_card(self, title: str, line: str, foot: str, ms: int = 2800) -> None:
        self.cap("")
        self.p.evaluate(END, [title, line, foot]); self.wait(ms)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def app_version() -> str:
    sys.path.insert(0, str(ROOT))
    from app import __version__
    return __version__


def load_scenes(path: Path):
    spec = importlib.util.spec_from_file_location("spot_scenes", path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def encode(webm: Path, out: Path, start: float, end: float) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(webm),
                    "-c:v", "libx264", "-preset", "slow", "-crf", "24", "-pix_fmt", "yuv420p", "-r", "25", "-an",
                    "-movflags", "+faststart", str(out)], check=True)


def contact_sheet(video: Path, out: Path, every: float = 2.0) -> None:
    """One frame every `every` seconds in a 4-column grid: to review the cut without playing it."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf",
                    f"fps=1/{every},scale=480:-1,tile=4x6:padding=6:margin=6:color=white", "-frames:v", "1", str(out)],
                   check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenes", type=Path, default=Path(__file__).with_name("scenes.py"))
    ap.add_argument("--out", type=Path, help="default: media/codecome-web-<version>-spot.mp4")
    ap.add_argument("--tools-from", type=Path, default=os.environ.get("CODECOME_TOOLS") or None,
                    help="CodeCome tools/ (real readiness gates in the demo)")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway demo dir and raw .webm")
    a = ap.parse_args()

    version = app_version()
    out = a.out or ROOT / "media" / f"codecome-web-{version}-spot.mp4"
    scenes = load_scenes(a.scenes)
    work = Path(tempfile.mkdtemp(prefix="cc-spot-"))
    demo, procs = work / "demo", []
    try:
        seed = [str(VENV_PY), str(ROOT / "tools" / "seed_demo.py"), str(demo)]
        subprocess.run(seed + (["--tools-from", str(a.tools_from)] if a.tools_from else []), check=True)
        password = secrets.token_urlsafe(18)
        env = {**os.environ, "CODECOME_USERS": str(demo / "data" / "users.json")}
        subprocess.run([str(VENV_PY), str(ROOT / "tools" / "adduser.py"), "--password-stdin", USER],
                       input=password + "\n", text=True, check=True, env=env, stdout=subprocess.DEVNULL)
        # Two people who are not administrators, each with an audit profile (Settings -> Users).
        for name, profile in (("laura", "Hybrid"), ("marcos", "All Claude")):
            subprocess.run([str(VENV_PY), str(ROOT / "tools" / "adduser.py"), "--password-stdin", name],
                           input=secrets.token_urlsafe(18) + "\n", text=True, check=True, env=env, stdout=subprocess.DEVNULL)
            subprocess.run([str(VENV_PY), "-c", "import sys; from pathlib import Path; from app import accounts; "
                            "from app.auth import Auth; a = Auth({}, users_path=Path(sys.argv[1])); a.reload(); "
                            "a.change(lambda raw: accounts.set_profile(raw, sys.argv[2], sys.argv[3]))",
                            env["CODECOME_USERS"], name, profile], cwd=ROOT, check=True, env=env)
        port = free_port()
        env.update(CODECOME_ADMINS=USER, CODECOME_ROOT=str(demo / "workspace"), CODECOME_DATA=str(demo / "data"),
                   CODECOME_PROVIDERS=str(demo / "config" / "providers.json"),
                   CODECOME_PROFILES=str(demo / "config" / "profiles.json"))
        log = open(work / "web.log", "w")
        procs.append(subprocess.Popen(seed[:2] + [str(demo), "--beat"], stdout=log, stderr=log))
        procs.append(subprocess.Popen([str(ROOT / ".venv" / "bin" / "uvicorn"), "app.main:app", "--host", "127.0.0.1",
                                       "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=log))
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); break
            except OSError:
                time.sleep(0.25)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 720}, bypass_csp=True,
                                      record_video_dir=str(work / "video"), record_video_size={"width": 1280, "height": 720},
                                      locale="en-US", color_scheme="light")
            ctx.add_init_script(INIT.replace("__LANG__", getattr(scenes, "LANG", "en")))
            page = ctx.new_page()
            t_open = time.monotonic()
            page.goto(base + "/"); page.wait_for_selector("input[name=u]"); page.wait_for_timeout(300)
            r = Rec(page, base, password, version)
            start = time.monotonic() - t_open
            scenes.scenes(r)
            end = time.monotonic() - t_open
            webm = Path(page.video.path())
            ctx.close(); browser.close()

        encode(webm, out, start + 0.1, end)
        aux = ROOT / "docs" / "video"  # review aids stay private (docs/ is never published)
        aux.mkdir(parents=True, exist_ok=True)
        sheet = aux / out.with_suffix(".sheet.png").name
        contact_sheet(out, sheet)
        timeline = {"version": version, "duration": round(end - start, 2),
                    "scenes": [{**m, "t": round(m["t"] - (start - (r.t0 - t_open)), 2)} for m in r.marks]}
        (aux / out.with_suffix(".timeline.json").name).write_text(json.dumps(timeline, indent=1) + "\n")
        print(json.dumps({"video": str(out), "sheet": str(sheet), **timeline}, indent=1))
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        if a.keep:
            print("kept", work)
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
