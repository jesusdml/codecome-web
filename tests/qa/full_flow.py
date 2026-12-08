# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""QA: the whole flow (upload sample, phases 1-6 with the mock model, assume, report, costs, archive,
rescue, reset) with the real CodeCome and opencode. Run with no network, from the source tree:
    CODECOME_E2E=<CodeCome> unshare -rn sh -c "ip link set lo up; python tests/qa/full_flow.py <workdir>"
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
from tests.e2e_bench import Bench  # noqa: E402

base = Path(sys.argv[1])
shutil.rmtree(base, ignore_errors=True)
b = Bench(base, Path(os.environ["CODECOME_E2E"]))
mock = subprocess.Popen([sys.executable, "tools/mock_llm.py", "--script", "config/mock/phase1.json",
                         "--port", "18080", "--rate", "0"], cwd=REPO,
                        stdout=open(base / "mock.log", "wb"), stderr=subprocess.STDOUT)


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""), flush=True)


def wait_job(i, seconds=400):
    b.wait(lambda: b.job(i)["status"] not in ("queued", "running"), seconds, f"job {i} did not end")
    return b.job(i)


def run(action, finding=None):
    r = b.call("POST", "/jobs", action=action, finding=finding)
    if r.status_code >= 300:
        print("REFUSED", action, finding, r.status_code, r.text[:600], flush=True)
        return None
    j = wait_job(r.json()["id"])
    print(f"JOB {j['id']} {action} {finding or ''} -> {j['status']} {j.get('error') or ''} "
          f"model={((j.get('live') or {}).get('agent') or {}).get('model')} produced={len(j['produced'] or [])}", flush=True)
    if j["status"] != "done":
        print(b.log_of(j)[-2500:], flush=True)
    return j


def tree():
    out = {}
    for top in ("src", "itemdb", "runs"):
        for p in (b.root / top).rglob("*"):
            if p.is_file():
                out[p.relative_to(b.root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def holding(marker):
    hits = []
    for top in (b.root, b.data, base / "home"):
        for p in top.rglob("*"):
            if p.is_file() and ".venv" not in p.parts:
                try:
                    if marker in p.read_bytes():
                        hits.append(p.relative_to(base).as_posix())
                except OSError:
                    pass
    return hits


try:
    shutil.rmtree(b.root / "src"); (b.root / "src").mkdir()
    up = b.ok("POST", "/upload/sample")
    j = wait_job(b.ok("POST", f"/upload/{up['id']}/extract", project="QA flow")["id"])
    check("upload sample", j["status"] == "done" and (b.root / "src" / "app.py").exists(), json.dumps(j["result"]))
    check("project name reaches codecome.yml", "QA flow" in (b.root / "codecome.yml").read_text())
    for k in "123":
        run(f"phase-{k}")
    f = b.ok("GET", "/findings")
    print("COUNTS", f["counts"], [(x["id"], x["status"]) for x in f["findings"]], flush=True)
    pend = [x["id"] for x in f["findings"] if x["status"] == "PENDING"]
    assumed = pend[-1] if pend else None
    if assumed:
        r = b.call("POST", f"/findings/{assumed}/assume", phase="4", reason="QA-ASSUME-REASON-7731")
        check("assume phase 4", r.status_code == 200, r.text)
    for fid in pend[:-1]:
        run("phase-4", fid)
    for x in b.ok("GET", "/findings")["findings"]:
        if x["status"] == "CONFIRMED":
            run("phase-5", x["id"])
    print("COUNTS", b.ok("GET", "/findings")["counts"], flush=True)
    audit = b.ok("GET", "/audit")
    print("NEXT", audit["next"], flush=True)
    print("P6 launch", next(p for p in audit["phases"] if p["key"] == "6")["launch"], flush=True)
    run("phase-6")
    rep = b.call("GET", "/report")
    check("report view", rep.status_code == 200, rep.text[:200])
    md = b.http.get("/api/report.md").text
    (base / "report.md").write_text(md)
    if assumed:
        check("assume reason sent with the report view", "QA-ASSUME-REASON-7731" in rep.text)
        check("assumed finding mentioned in report.md", assumed in md, assumed)
        check("assume reason inside downloaded report.md", "QA-ASSUME-REASON-7731" in md)
        check("assume reason inside downloaded finding.md",
              "QA-ASSUME-REASON-7731" in b.http.get(f"/api/findings/{assumed}/finding.md").text)
        check("assume reason known to CodeCome (any file it reads)", not not [h for h in holding(b"QA-ASSUME-REASON-7731") if h.startswith("CodeCome/")])
        import re
        print("REPORT HEADINGS", re.findall(r"^#{1,3} .*", md, re.M)[:30], flush=True)
    j = b.ok("GET", "/jobs")["jobs"]
    u_real = b.ok("GET", "/usage?scope=current")["total"]
    u_sim = b.ok("GET", "/usage?scope=current&synthetic=true")["total"]
    check("mock spending kept out of real costs", u_real["steps"] == 0, str(u_real["steps"]))
    check("mock usage recorded as simulated", u_sim["steps"] > 0, f"steps={u_sim['steps']} tokens={u_sim['tokens']}")
    fin = b.ok("GET", "/findings")["findings"]
    for x in fin:
        if x["status"] == "EXPLOITED":
            d = b.ok("GET", f"/findings/{x['id']}")
            c = b.call("GET", f"/findings/{x['id']}/recording")
            check(f"recording of {x['id']}", d["has_cast"] or d["has_recording"], f"cast={d['has_cast']} http={c.status_code}")
    # ---- archive / rescue
    b.idle()
    before = tree()
    logs_before = sorted(p.name for p in (b.data / "logs").iterdir())
    pw = "qa-archive-password-1"
    word = b.ok("GET", "/settings")["archive_confirm"]
    a = wait_job(b.ok("POST", "/archive", confirm=word, password=pw)["id"])
    check("archive", a["status"] == "done", str(a.get("error") or a["result"]))
    card = b.ok("GET", "/archives")["archives"][0]
    print("CARD", {k: card.get(k) for k in ("project", "files", "jobs", "assumed", "cost_usd", "models", "tokens", "findings", "phases")}, flush=True)
    check("workspace empty after archive", b.ok("GET", "/settings")["src_empty"] and not b.ok("GET", "/findings")["findings"])
    gpg = subprocess.run(f"gpg --homedir {base}/home --batch --quiet --pinentry-mode loopback --passphrase {pw} -d {base}/archives/{card['id']}.tar.gz.gpg | tar tz", shell=True, capture_output=True, text=True)
    check("archive opens with plain gpg + tar (documented)", "workspace/src/app.py" in gpg.stdout, gpg.stderr[:200])
    bad = wait_job(b.ok("POST", f"/archives/{card['id']}/rescue", password="wrong-password-xx")["id"])
    check("rescue with a wrong password refused, workspace untouched", bad["status"] == "failed" and b.ok("GET", "/settings")["src_empty"], str(bad.get("error")))
    r = wait_job(b.ok("POST", f"/archives/{card['id']}/rescue", password=pw)["id"])
    check("rescue", r["status"] == "done", str(r.get("error") or r["result"]))
    after = tree()
    check("rescued files identical", before == after, f"{len(before)} vs {len(after)}; diff={sorted(set(before.items()) ^ set(after.items()))[:6]}")
    check("assumed mark back", assumed is None or b.ok("GET", f"/findings/{assumed}")["marks"].get("4", {}).get("reason") == "QA-ASSUME-REASON-7731")
    check("usage back in current audit", b.ok("GET", "/usage?scope=current&synthetic=true")["total"]["steps"] == u_sim["steps"])
    print("MODELS", b.ok("GET", "/audit/models"), flush=True)
    # ---- reset: "deleted for good"
    b.idle()
    marker = (REPO / "config/mock/sample-src/app.py").read_bytes()
    line = next(l.strip() for l in marker.splitlines() if l.strip().startswith((b"def ", b"class ")))
    print("MARKER", line, flush=True)
    word = b.ok("GET", "/settings")["archive_confirm"]
    z = wait_job(b.ok("POST", "/reset", confirm=word, understood=True)["id"])
    check("reset", z["status"] == "done", str(z.get("error") or z["result"]))
    left = holding(line)
    check("after reset no copy of the audited code is left", not left, f"{len(left)} files: {left[:12]}")
    logs_after = sorted(p.name for p in (b.data / "logs").iterdir())
    check("after reset the job outputs are deleted (reset.hint says so)", len(logs_after) <= 1, f"{len(logs_before)} before, {len(logs_after)} after")
    old = next(i for i in range(2, 12) if b.job(i)["action"].startswith("phase-"))
    t = b.http.get(f"/api/jobs/{old}/log", timeout=20).text
    check("after reset an old job's output is not served", "event: log" not in t, f"job {old}: {len(t)} bytes")
    print("TMP", sorted(p.relative_to(b.root).as_posix() for p in (b.root / "tmp").iterdir())[:15], flush=True)
finally:
    mock.terminate()
    b.stop()
