#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""One-off: backfill cost_usd/models/tokens into an OLD archive's <id>.json card, for an archive
made before those fields existed in this app (docs/TODO.md "Archived cost/models missing on old
archives"). This need disappears over time - every archive made from now on already carries them.

Never trusts the live jobs.db (rescue, if it ever happened, clears the "which jobs belong to this
archive" tag there) - instead reads the archive's OWN frozen `web/jobs.json` snapshot (the exact
job ids CodeCome's worker put in that archive, verified against the archive's own manifest), then
asks the LIVE ledger for their cost/models/tokens - the ledger is never touched by archive/reset/
rescue, so those rows are still there if the jobs ran after ledger-tracking existed. If they ran
before THAT existed either, there is genuinely nothing to backfill.

Only ever ADDS a field that is missing (None) - never overwrites one the card already has.

Usage:
    sudo -u codecome .venv/bin/python tools/backfill_archive_cost.py ARCHIVE_ID
        [--store /opt/codecome-archives] [--data /opt/codecome-web/data] [--yes]

Run as the worker user (or anyone who can read the store and data/ledger.db) - the web user
normally cannot. Asks for the archive's own password (same one used to archive/rescue it) unless
piped on stdin.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import gpgbox  # noqa: E402
from app.ledger import Ledger  # noqa: E402

ID_RE = __import__("re").compile(r"^[a-z0-9][a-z0-9-]{0,62}-\d{8}-\d{6}$")


def read_archive_jobs(enc: Path, password: bytes) -> list[dict]:
    """Decrypts just enough to read web/jobs.json, checked against web/manifest.json if present -
    nothing is written to disk, nothing is restored."""
    manifest = None
    jobs_data = None
    jobs_raw = None
    with gpgbox.decrypt_from(enc, password) as r, tarfile.open(fileobj=r, mode="r|gz") as tf:
        for m in tf:
            if m.name == "web/manifest.json":
                manifest = json.loads(tf.extractfile(m).read())
            elif m.name == "web/jobs.json":
                jobs_raw = tf.extractfile(m).read()
                jobs_data = json.loads(jobs_raw)
    if jobs_data is None:
        sys.exit("No web/jobs.json in that archive - cannot tell which jobs it covers.")
    if manifest is not None and "web/jobs.json" in manifest:
        want = manifest["web/jobs.json"].get("sha256")
        got = hashlib.sha256(jobs_raw).hexdigest()
        if want and want != got:
            sys.exit("web/jobs.json does not match the archive's own manifest - refusing to trust it.")
    if not isinstance(jobs_data, list):
        sys.exit("web/jobs.json has an unexpected shape.")
    return jobs_data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("archive_id")
    ap.add_argument("--store", default=os.environ.get("CODECOME_ARCHIVES", "/opt/codecome-archives"))
    ap.add_argument("--data", default=os.environ.get("CODECOME_DATA", "/opt/codecome-web/data"))
    ap.add_argument("--yes", action="store_true", help="write without asking for confirmation")
    args = ap.parse_args()

    if not ID_RE.match(args.archive_id):
        sys.exit(f"Not a valid archive id: {args.archive_id}")
    store = Path(args.store)
    enc, card_path = store / f"{args.archive_id}.tar.gz.gpg", store / f"{args.archive_id}.json"
    if not enc.is_file() or not card_path.is_file():
        sys.exit(f"Archive {args.archive_id} not found in {store}")

    card = json.loads(card_path.read_text(encoding="utf-8"))
    # "models" was never None in the old card shape - a never-computed one just stayed the []
    # default (app/archive.py), indistinguishable at a glance from "genuinely no models used",
    # which real usage never produces (every phase job calls at least one). Treat both the same.
    missing = [k for k in ("cost_usd", "models", "tokens") if card.get(k) is None or card.get(k) == []]
    if not missing:
        print(f"{args.archive_id}: already has cost_usd/models/tokens - nothing to do.")
        return
    print(f"{args.archive_id}: missing {', '.join(missing)}")

    if sys.stdin.isatty():
        password = getpass.getpass(f"Password for archive {args.archive_id}: ").encode()
    else:
        password = sys.stdin.readline().rstrip("\n").encode()

    try:
        jobs_data = read_archive_jobs(enc, password)
    except gpgbox.GpgError as e:
        sys.exit(f"Could not decrypt: {e.code}")
    job_ids = [j["id"] for j in jobs_data if isinstance(j, dict) and isinstance(j.get("id"), int)]
    if not job_ids:
        sys.exit("No job ids found inside the archive's own jobs.json.")
    print(f"Archive covers {len(job_ids)} job(s): {job_ids}")

    ledger = Ledger(Path(args.data) / "ledger.db", readonly=True)
    total = ledger.usage(job_ids=job_ids)["total"]
    by_model = ledger.usage(job_ids=job_ids, group="model")["groups"]
    cost = round(total["cost"], 4)
    tokens = sum(total["tokens"].values())
    models = [str(g["key"])[:60] for g in by_model][:6]
    print(f"Computed from the ledger: cost_usd={cost}  tokens={tokens}  models={models}")
    if total["steps"] == 0:
        print("Warning: the ledger has NO rows for these job ids - these jobs predate ledger "
              "tracking, or ran before it existed. The numbers above would be all zero/empty; "
              "nothing meaningful to backfill.")
        return

    if not args.yes:
        ans = input("Write these into the archive's card (only the fields it's missing)? [y/N] ")
        if not ans.lower().startswith("y"):
            print("Not written.")
            return

    if card.get("cost_usd") is None:
        card["cost_usd"] = cost
    if card.get("models") is None or card.get("models") == []:
        card["models"] = models
    if card.get("tokens") is None:
        card["tokens"] = tokens
    tmp = card_path.with_name(f".{card_path.name}.tmp")
    tmp.write_text(json.dumps(card, indent=1, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o640)
    os.replace(tmp, card_path)
    print(f"Updated {card_path}")


if __name__ == "__main__":
    main()
