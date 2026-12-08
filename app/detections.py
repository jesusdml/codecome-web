# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Reading the detection rules of a finding (written by app/detect.py), for the web.

The folder sits where agents write, so nothing in it is taken on trust: no links, bounded sizes, and
only known fields with the right type come out. All text is shown as text.
"""
from __future__ import annotations

import json
from pathlib import Path

from .docs import DocError, read_safe
from .itemdb import validate_id

FOLDER = "detections"
RULES_FILE, RESULT_FILE = "rules.yar", "result.json"
MAX_RESULT = 256 * 1024
MAX_RULES_TEXT = 64 * 1024
STATUSES = ("tested", "failed", "untested", "not_applicable")


def _str(v, limit=300) -> str:
    return v[:limit] if isinstance(v, str) else ""


def _int(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _strs(v, count=20) -> list[str]:
    return [_str(s) for s in v[:count] if isinstance(s, str)] if isinstance(v, list) else []


def _file(root: Path, finding_id: str, name: str, limit: int) -> bytes | None:
    evidence = Path(root) / "itemdb" / "evidence"
    base = evidence / validate_id(finding_id)
    if evidence.is_symlink() or base.is_symlink() or (base / FOLDER).is_symlink():
        return None
    try:
        return read_safe(base / FOLDER / name, limit)
    except (DocError, OSError):
        return None


def rules_bytes(root: Path, finding_id: str) -> bytes | None:
    return _file(root, finding_id, RULES_FILE, MAX_RULES_TEXT)


def read_result(root: Path, finding_id: str) -> dict | None:
    raw = _file(root, finding_id, RESULT_FILE, MAX_RESULT)
    try:
        d = json.loads(raw) if raw else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(d, dict) or d.get("status") not in STATUSES:
        return None
    rules = [{"name": _str(r.get("name"), 128), "status": r["status"], "reason": _str(r.get("reason"), 40),
              "hits": _strs(r.get("hits")), "false_hits": _strs(r.get("false_hits")), "false_count": _int(r.get("false_count"))}
             for r in (d.get("rules") if isinstance(d.get("rules"), list) else [])[:20]
             if isinstance(r, dict) and r.get("status") in STATUSES]
    created = d.get("created_at")
    text = rules_bytes(root, finding_id)
    return {"status": d["status"], "reason": _str(d.get("reason"), 1000), "error": _str(d.get("error"), 40),
            "detail": _str(d.get("detail")), "model": _str(d.get("model"), 120), "by": _str(d.get("by"), 80),
            "created_at": created if isinstance(created, (int, float)) else None,
            "samples": _strs(d.get("samples")), "clean_files": _int(d.get("clean_files")),
            "skipped_files": _int(d.get("skipped_files")), "rules": rules,
            "source": text.decode("utf-8", "replace") if text else None}
