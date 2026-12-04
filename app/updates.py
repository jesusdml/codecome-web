# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Is there a newer CodeCome Web? Asks GitHub for the latest release, only when an admin says so.

Runs in the WORKER (the web never makes outbound calls). One fixed URL, nothing about this
installation in the request, and it only READS: updating stays a command typed by whoever has root.
The release notes are text from outside: bounded here and rendered through the same safe Markdown
tree as everything else.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

REPOSITORY = "jesusdml/codecome-web"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
TIMEOUT_S = 10
MAX_BODY = 512 * 1024
MAX_NOTES = 20_000  # characters
TAG_RE = re.compile(r"^v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")


class UpdateError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail  # for the job log


def is_newer(latest: str, installed: str) -> bool:
    a, b = TAG_RE.match("v" + latest), TAG_RE.match("v" + installed)
    return bool(a and b) and tuple(map(int, a.groups())) > tuple(map(int, b.groups()))


def latest_release() -> dict:
    """{"latest": "1.2.3", "published": "2026-12-09", "notes": "…markdown…"}"""
    req = urllib.request.Request(LATEST_URL, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": "codecome-web"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            body = r.read(MAX_BODY + 1)
    except urllib.error.HTTPError as e:
        raise UpdateError("update_check_failed", f"HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("update_unreachable", type(e).__name__)
    try:
        if len(body) > MAX_BODY:
            raise ValueError("too large")
        data = json.loads(body)
        tag = TAG_RE.match(data["tag_name"])
        if tag is None:
            raise ValueError("unexpected tag")
        notes = data.get("body") or ""
        if not isinstance(notes, str):
            raise ValueError("unexpected notes")
        published = str(data.get("published_at") or "")[:10]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise UpdateError("update_bad_response", str(e)[:80])
    return {"latest": ".".join(tag.groups()), "published": published,
            "notes": notes.replace("\r\n", "\n")[:MAX_NOTES]}
