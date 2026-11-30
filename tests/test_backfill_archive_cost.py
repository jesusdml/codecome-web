# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""tools/backfill_archive_cost.py: a one-off for archives made before cost_usd/models/tokens
existed in the card (docs/TODO.md) - simulated here by archiving with usage=None."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import gpgbox
from app.jobs import JobDB
from app.ledger import Ledger
from app.maintenance import make_handlers
from app.runner import Runner
from tests.test_archive import PASS, ws  # noqa: F401  (reuses the fixture)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "backfill_archive_cost.py"
pytestmark = [pytest.mark.real_src, pytest.mark.skipif(not gpgbox.available(), reason="needs gpg")]


def run_old_archive(root, data, store, db):
    """Archives WITHOUT a usage callback - exactly what an old version of this app did before
    cost_usd/models/tokens were ever computed, leaving them None in the card."""
    name = __import__("app.oneshot", fromlist=["put"]).put(data / "secrets", PASS)
    aid = db.enqueue_maintenance("archive", "ana", secret=name)
    h = make_handlers(root, data, store=store, db=db)  # no usage= at all
    Runner(db, root, maintenance=h, secrets_dir=data / "secrets").run(db.claim_next(data / "logs"))
    return db.get(aid)["result"]["archive"]


def test_backfill_fills_in_missing_fields_from_the_ledger(ws, tmp_path):
    root, data, store, db, jid = ws
    aid = run_old_archive(root, data, store, db)
    card_path = store / f"{aid}.json"
    before = json.loads(card_path.read_text())
    assert before["cost_usd"] is None and before["models"] == [] and before["tokens"] is None

    ledger = Ledger(data / "ledger.db")
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({"models": {"claude-sonnet-5-5": [
        {"valid_from": "2020-01-01", "input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}]}}))
    ledger.load_prices(prices)
    ledger.record(project="Demo App", user="ana", job_id=jid, finding=None, profile="api",
                 steps=[{"session_id": "s1", "part_id": 1, "provider": "anthropic", "model": "claude-sonnet-5-5",
                        "tokens": {"input": 1000, "output": 500}, "cost": 0.05}],
                 fallback_phase="1")

    out = subprocess.run([sys.executable, str(SCRIPT), aid, "--store", str(store), "--data", str(data), "--yes"],
                        input=PASS.decode() + "\n", capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stdout + out.stderr
    after = json.loads(card_path.read_text())
    assert after["cost_usd"] == 0.0105  # 1000 in * $3/1e6 + 500 out * $15/1e6
    assert after["models"] == ["claude-sonnet-5-5"]
    assert after["tokens"] == 1500


def test_backfill_leaves_an_already_complete_card_alone(ws, tmp_path):
    root, data, store, db, jid = ws
    name = __import__("app.oneshot", fromlist=["put"]).put(data / "secrets", PASS)
    aid = db.enqueue_maintenance("archive", "ana", secret=name)
    h = make_handlers(root, data, store=store, db=db, usage=lambda ids: (9.99, ["already-here"], 777))
    Runner(db, root, maintenance=h, secrets_dir=data / "secrets").run(db.claim_next(data / "logs"))
    aid = db.get(aid)["result"]["archive"]
    card_path = store / f"{aid}.json"
    before = card_path.read_text()

    out = subprocess.run([sys.executable, str(SCRIPT), aid, "--store", str(store), "--data", str(data), "--yes"],
                        input=PASS.decode() + "\n", capture_output=True, text=True, timeout=20)
    assert out.returncode == 0 and "nothing to do" in out.stdout
    assert card_path.read_text() == before


def test_backfill_refuses_a_wrong_password(ws, tmp_path):
    root, data, store, db, jid = ws
    aid = run_old_archive(root, data, store, db)
    out = subprocess.run([sys.executable, str(SCRIPT), aid, "--store", str(store), "--data", str(data), "--yes"],
                        input="not-the-password\n", capture_output=True, text=True, timeout=20)
    assert out.returncode != 0
    card = json.loads((store / f"{aid}.json").read_text())
    assert card["cost_usd"] is None  # untouched


def test_backfill_unknown_archive_id(tmp_path):
    out = subprocess.run([sys.executable, str(SCRIPT), "nope-20261101-000000", "--store", str(tmp_path),
                        "--data", str(tmp_path)], capture_output=True, text=True, timeout=10)
    assert out.returncode != 0
