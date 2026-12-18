# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Tests YARA rules. The model writes them; this decides, the same way every time.

A rule is "tested" when it matches at least one of the exploit's own files and none of the project's
code; "failed" otherwise. With nothing to match, or no code to stay silent on, it is "untested",
never good. That is all "tested" means: it says nothing about false positives anywhere else.

The rules come from an agent that read untrusted material, so: no includes, no modules, bounded
size, time and number, and every file is read without following links.
"""
from __future__ import annotations

import os
import re
import stat
import time
from pathlib import Path

import yara

from .docs import DocError, read_safe

MAX_RULES_BYTES = 64 * 1024
MAX_RULES = 20
MAX_SAMPLES = 20
MAX_FILE = 5 * 1024 * 1024
MAX_CLEAN_FILES = 5000
MAX_CLEAN_BYTES = 300 * 1024 * 1024
TIMEOUT_S = 10
BUDGET_S = 120  # all the files of one check: the worker takes one job at a time
SHOWN = 5  # false hits listed per rule

# Comments, strings and regexes are skipped whole, so only real keywords are seen. (In YARA "/" always
# opens a comment or a regex: integer division is written "\".)
_TOKENS = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|/(?:\\.|[^/\\\n])+/|[A-Za-z_]\w*', re.S)


class RuleError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def compile_rules(source: str):
    if len(source.encode("utf-8", "replace")) > MAX_RULES_BYTES:
        raise RuleError("yara_too_large")
    if any(m.group(0) in ("import", "include") for m in _TOKENS.finditer(source)):
        raise RuleError("yara_not_allowed", "import and include are not accepted")
    try:
        rules = yara.compile(source=source, includes=False)
    except yara.Error as e:
        raise RuleError("yara_does_not_compile", str(e)[:200])
    names = [r.identifier for r in rules if not r.is_private]
    if not names:
        raise RuleError("yara_no_rules")
    if len(names) > MAX_RULES:
        raise RuleError("yara_too_many_rules")
    return rules, names


def _matches(rules, data: bytes, deadline: float) -> set[str]:
    left = deadline - time.monotonic()
    if left <= 0:
        raise RuleError("yara_too_slow")
    try:
        return {m.rule for m in rules.match(data=data, timeout=max(1, min(TIMEOUT_S, int(left))))}
    except yara.TimeoutError:
        raise RuleError("yara_too_slow")
    except yara.Error as e:
        raise RuleError("yara_match_failed", str(e)[:200])


def _samples(base: Path, names: list[str]) -> list[tuple[str, bytes]]:
    """The exploit's files, by path relative to the finding's evidence folder."""
    if len(names) > MAX_SAMPLES:
        raise RuleError("yara_too_many_samples")
    out, root = [], base.resolve()
    for name in names:
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise RuleError("yara_bad_sample", name[:100])
        path = base / rel
        try:
            if not path.parent.resolve().is_relative_to(root):
                raise DocError("doc_unreadable")
            data = read_safe(path, MAX_FILE)
        except (DocError, OSError, ValueError):
            raise RuleError("yara_bad_sample", name[:100])
        out.append((name, data))
    return out


def _clean_files(root: Path):
    """(relative path, bytes or None if it was not scanned) of every regular file under `root`."""
    count = total = 0
    for folder, dirs, files in os.walk(root):  # never follows links to folders
        dirs.sort()
        for name in sorted(files):
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode):
                    continue
                if count >= MAX_CLEAN_FILES or total + st.st_size > MAX_CLEAN_BYTES:
                    yield rel, None
                    continue
                data = read_safe(path, MAX_FILE)
            except (DocError, OSError):
                yield rel, None
                continue
            count, total = count + 1, total + len(data)
            yield rel, data


def verify(source: str, evidence: Path, samples: list[str], clean_root: Path) -> dict:
    """`samples` are the files under `evidence` that the rules are meant to catch."""
    rules, names = compile_rules(source)
    hits = {n: [] for n in names}
    false_hits = {n: [] for n in names}
    found = _samples(evidence, samples)
    deadline = time.monotonic() + BUDGET_S
    for sample, data in found:
        for rule in _matches(rules, data, deadline) & hits.keys():
            hits[rule].append(sample)
    scanned = skipped = 0
    if clean_root.is_dir() and not clean_root.is_symlink():
        for rel, data in _clean_files(clean_root):
            if data is None:
                skipped += 1
                continue
            scanned += 1
            for rule in _matches(rules, data, deadline) & false_hits.keys():
                false_hits[rule].append(rel)

    out = []
    for n in names:
        if false_hits[n]:
            status, reason = "failed", "matches_clean_code"
        elif not found:
            status, reason = "untested", "no_samples"
        elif not hits[n]:
            status, reason = "failed", "misses_the_samples"
        elif not scanned:
            status, reason = "untested", "no_clean_code"
        else:
            status, reason = "tested", None
        out.append({"name": n, "status": status, "reason": reason, "hits": hits[n],
                    "false_hits": false_hits[n][:SHOWN], "false_count": len(false_hits[n])})
    statuses = {r["status"] for r in out}
    status = "failed" if "failed" in statuses else "untested" if "untested" in statuses else "tested"
    return {"status": status, "rules": out, "samples": len(found), "clean_files": scanned, "skipped_files": skipped}
