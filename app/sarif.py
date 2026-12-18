# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The findings as SARIF 2.1.0, for code scanning tools and vulnerability managers.

Read-only and without a model. Everything taken from itemdb/ was written by an agent that read
untrusted code: it goes out as plain text, stripped of control and direction characters and cut to
size; a location is only given for a file that really exists under src/, opened without following
links; no evidence, exploit or recording leaves.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from datetime import date
from pathlib import Path

from .itemdb import ID_RE, Finding, _open_dir
from .owasp import cwes as _cwes

SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
INFORMATION_URI = "https://github.com/jesusdml/codecome-web"
# A duplicate's original is already there; code scanning shows a rejected one as open, ignoring its suppression.
DEFAULT_STATUSES = ("PENDING", "CONFIRMED", "EXPLOITED")
_LEVEL = {"CRITICAL": "error", "HIGH": "error", "MEDIUM": "warning", "LOW": "note", "INFO": "note"}
_SCORE = {"CRITICAL": 9.5, "HIGH": 8.0, "MEDIUM": 5.5, "LOW": 2.0}
_CONFIDENCE = {"CONFIRMED": ("very-high", 100), "HIGH": ("high", 90), "MEDIUM": ("medium", 60), "LOW": ("low", 30)}
_PROOF = {"EXPLOITED": "exploited", "CONFIRMED": "validated", "PENDING": "hypothesis"}
SRC_MAX = 2 * 1024 * 1024
# Code scanning rejects the whole file if one result has no location: a finding that names no file that
# exists gets this one, which says so instead of blaming a real file.
NO_FILE = "NO-FILE-NAMED"
READ_BUDGET = 100 * 1024 * 1024
MAX_TAGS = 20  # what code scanning takes per rule
# C0/C1 controls (but tab and newline), zero-width and bidirectional overrides ("Trojan Source").
_BAD_CHARS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff\ud800-\udfff]")
_FENCE = re.compile(r"^\s*(```|~~~)")
# A file as the model writes it: in backticks (`app/a.py`, `a.py:12-20`) or a bare src/ path...
_REF = re.compile(r"`([\w.@+\-/]{1,300})(?::(\d{1,7})(?:-\d{1,7})?)?`|(?<![\w./`-])(src/[\w.@+\-/]{1,300})(?::(\d{1,7}))?")
_LINES = re.compile(r"\blines?\s+(\d{1,7})", re.IGNORECASE)  # ...and its lines as "(lines 34-47)" after it


def clean(value, limit: int = 1000) -> str:
    # Only what a header can sensibly hold: a huge integer cannot even be turned into text.
    if isinstance(value, bool) or not isinstance(value, (str, int, float, date)):
        return ""
    if isinstance(value, int) and value.bit_length() > 64:
        return ""
    return _BAD_CHARS.sub("", str(value)[: limit * 2]).strip()[:limit]


def _message(text: str) -> str:
    """In a SARIF message `[x](1)` is a link: literal brackets are escaped."""
    return text.replace("[", "\\[").replace("]", "\\]")


def _texts(value, limit: int = 300) -> list[str]:
    if not isinstance(value, list):
        value = [value] if isinstance(value, str) else []
    return [t for t in (clean(v, limit) for v in value[:50]) if t]


def sections(body: str) -> dict[str, str]:
    """The body split at its level-1 headings; a `#` inside a code block is not one."""
    out: dict[str, list[str]] = {}
    name, fenced = "", False
    for line in body.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        # No regex: a heading padded with thousands of spaces made one backtrack for minutes.
        if not fenced and line[:1] == "#" and line[1:2].isspace() and (heading := line[1:].strip()):
            name = heading[:200].lower()
            out.setdefault(name, [])
        else:
            out.setdefault(name, []).append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def candidates(path: str) -> list[str]:
    """Where under src/ a written path may be. CodeCome's findings name files relative to the audited
    code (`app/a.py`), sometimes with `src/` in front; anything that is not a plain path gives none."""
    if not isinstance(path, str) or len(path) > 300 or _BAD_CHARS.search(path) or "\\" in path:
        return []
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if path.startswith("/") or not parts or ".." in parts:
        return []
    out = ["/".join(parts[1:])] if parts[0] == "src" and len(parts) > 1 else []
    return out + ["/".join(parts)]  # a project may have its own src/ inside


class _Sources:
    """The audited files, opened one level at a time without following links. Only the answers are
    kept, never the files, and no more than READ_BUDGET bytes are read for one export."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.budget = READ_BUDGET
        self.found: dict[str, bool] = {}
        self.cited: dict[tuple[str, int], str | None] = {}

    def exists(self, rel: str) -> bool:
        if rel not in self.found:
            self.found[rel] = self._read(rel, False) is not None
        return self.found[rel]

    def line(self, rel: str, number: int) -> str | None:
        """That line, stripped, or None when the file has no such line (or is too big to look)."""
        if (rel, number) not in self.cited:
            data = self._read(rel, True) if self.budget > 0 else None
            lines = data.split(b"\n") if data else []
            self.cited[rel, number] = (lines[number - 1].decode("utf-8", "replace").strip()
                                       if 1 <= number <= len(lines) else None)
        return self.cited[rel, number]

    def _read(self, rel: str, content: bool) -> bytes | None:
        """None when there is no such regular file; its bytes when asked for and small enough."""
        parts = ["src", *rel.split("/")]
        fd = _open_dir(self.root)
        try:
            for name in parts[:-1]:
                if fd is None:
                    return None
                child = _open_dir(name, fd)
                os.close(fd)
                fd = child
            if fd is None:
                return None
            f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(f, "rb") as handle:
                st = os.fstat(handle.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:  # a hard link to something else
                    return None
                if not content or st.st_size > SRC_MAX:
                    return b""
                data = handle.read(SRC_MAX)
                self.budget -= len(data)
                return data
        except (OSError, ValueError):
            return None
        finally:
            if fd is not None:
                os.close(fd)


def locate(finding: Finding, body: dict[str, str], sources: _Sources) -> tuple[list[tuple[str, int | None]], str]:
    """(files, the cited line's text). The first file is the primary one: the first of the header's
    that the "Affected code" section gives an existing line of, else the first there is."""
    def resolve(path: str) -> str | None:
        return next((c for c in candidates(path) if sources.exists(c)), None)

    text = body.get("affected code", "")[:20000]
    refs = [(m.start(), m.group(1) or m.group(3), m.group(2) or m.group(4)) for m in _REF.finditer(text)][:100]
    events = sorted(refs + [(m.start(), None, m.group(1)) for m in list(_LINES.finditer(text))[:100]],
                    key=lambda e: e[0])
    cited, current = [], None  # "lines N" belongs to the last file named before it
    for _, path, line in events:
        if path is None:
            if current:
                cited.append((current, int(line)))
            continue
        path = path.rstrip(".")
        if rel := resolve(path):
            current = rel
            cited.append((rel, int(line) if line else None))
        elif "/" in path:
            current = None  # another file, one that is not there
    files = finding.meta.get("files")
    files = [files] if isinstance(files, str) else files if isinstance(files, list) else []
    listed = [(rel, None) for p in files[:50] if isinstance(p, str) and (rel := resolve(p))]
    found: dict[str, int | None] = {}
    content: dict[str, str] = {}
    # The header's order is the finding's own: its first file is the primary one.
    for rel, line in listed + cited:
        found.setdefault(rel, None)
        if line is not None and found[rel] is None and (at := sources.line(rel, line)) is not None:
            found[rel], content[rel] = line, at
    out = sorted(found.items(), key=lambda kv: kv[1] is None)[:20]  # one with a line goes first
    return out, content.get(out[0][0], "") if out else ""


def _uri(rel: str) -> str:
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "/-._~@+") else
                   "".join(f"%{b:02X}" for b in c.encode("utf-8", "surrogateescape")) for c in rel)
    return safe


def _physical(rel: str, line: int | None) -> dict:
    loc = {"artifactLocation": {"uri": _uri(rel), "uriBaseId": "SRCROOT"}}
    if line is not None:
        loc["region"] = {"startLine": line}
    return {"physicalLocation": loc}


def _score(severity: str, cvss) -> float | None:
    if severity == "INFO":
        return None
    score = cvss.get("score") if isinstance(cvss, dict) else None
    if isinstance(score, (int, float)) and not isinstance(score, bool) and 0.1 <= score <= 10:  # NaN fails too
        return float(score)
    return _SCORE.get(severity)


def _sha(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8", "surrogatepass")).hexdigest()


def build(findings: list[Finding], root: Path, *, version: str, category: str, audit_id: str,
          marks: dict | None = None, statuses: tuple[str, ...] = DEFAULT_STATUSES) -> dict:
    """The SARIF log: one run, one rule per finding (the tools take the severity from the rule)."""
    sources = _Sources(root)
    rules, results, cwes, seen = [], [], set(), set()
    for f in sorted(findings, key=lambda f: f.id):
        # An id that is not CC-n comes from a header the agent wrote: it could say anything.
        if f.status not in statuses or f.id in seen or not ID_RE.fullmatch(f.id):
            continue
        seen.add(f.id)
        meta, body = f.meta, sections(f.body)
        severity = clean(meta.get("severity"), 20).upper()
        level = _LEVEL.get(severity, "warning")
        cvss = meta.get("cvss_v4")
        score = _score(severity, cvss)
        cwe = _cwes(meta.get("cwe"))
        cwes.update(cwe)
        confidence = clean(meta.get("confidence"), 20).upper()
        title = clean(meta.get("title"), 300) or f.id
        files, content = locate(f, body, sources)

        tags = (["security"] if severity != "INFO" else []) + [f"external/cwe/cwe-{n}" for n in cwe]
        tags += [t for t in (clean(meta.get("category"), 60), clean(meta.get("language"), 30)) if t]
        props: dict = {"tags": list(dict.fromkeys(tags))[:MAX_TAGS]}
        if score is not None:
            props["security-severity"] = f"{score:.1f}"
        if confidence in _CONFIDENCE:
            props["precision"] = _CONFIDENCE[confidence][0]
        summary = clean(body.get("summary"), 2000) or title
        help_text = "\n\n".join(f"{head}: {text}" for head, text in (
            ("Impact", clean(body.get("impact"), 2000)),
            ("Remediation", clean(body.get("remediation idea"), 3000))) if text) or summary
        rule = {"id": f.id, "shortDescription": {"text": title}, "fullDescription": {"text": summary[:1000]},
                "help": {"text": help_text}, "defaultConfiguration": {"level": level}, "properties": props}
        if cwe:
            rule["relationships"] = [{"target": {"id": n, "toolComponent": {"name": "CWE"}},
                                      "kinds": ["superset"]} for n in cwe]
        rules.append(rule)

        extra: dict = {"status": f.status}
        if f.status in _PROOF:
            extra["proof"] = _PROOF[f.status]
        for key in ("confidence", "category", "created_at", "updated_at"):
            if value := clean(meta.get(key), 100):
                extra[key] = value
        for key in ("sources", "sinks", "entry_points"):
            if values := _texts(meta.get(key)):
                extra[key] = values
        if isinstance(cvss, dict) and (vector := clean(cvss.get("vector"), 300)):
            extra["cvss_v4"] = vector
        exploitation = meta.get("exploitation")
        if isinstance(exploitation, dict):
            for key in ("severity_before", "severity_after"):
                if value := clean(exploitation.get(key), 20):
                    extra[key] = value
        # Who accepted it stays here: an account name has no use outside.
        assumed = [{"phase": ph, "at": m.get("at"), "reason": clean(m.get("reason"), 1000)}
                   for (fid, ph), m in sorted((marks or {}).items()) if fid == f.id]
        if assumed:
            extra["assumed"] = assumed

        result = {"ruleId": f.id, "ruleIndex": len(rules) - 1, "kind": "fail", "level": level,
                  "message": {"text": _message(title)},
                  "fingerprints": {"codecome/finding/v1": _sha(audit_id, f.id)},
                  "properties": {"codecome": extra}}
        if confidence in _CONFIDENCE:
            result["rank"] = _CONFIDENCE[confidence][1]
        main_loc = _physical(*(files[0] if files else (NO_FILE, 1)))
        if symbols := _texts(meta.get("symbols")):
            main_loc["logicalLocations"] = [{"fullyQualifiedName": s} for s in symbols[:10]]
        result["locations"] = [main_loc]
        if not files:
            extra["noFile"] = True
            result["message"]["text"] += " (The finding names no file in the code.)"
        else:
            if len(files) > 1:
                result["relatedLocations"] = [{"id": i, **_physical(*x)} for i, x in enumerate(files[1:], 1)]
            if content:
                result["partialFingerprints"] = {
                    "codecome/location/v1": _sha(files[0][0], ",".join(cwe), content)}
        if f.status in ("REJECTED", "DUPLICATE"):
            why = body.get("counter-analysis") or body.get("validation result") or ""
            result["suppressions"] = [{"kind": "external", "status": "accepted",
                                       "justification": clean(why, 1000) or
                                       ("Rejected" if f.status == "REJECTED" else "Duplicate")}]
        results.append(result)

    driver: dict = {"name": "CodeCome Web", "semanticVersion": version, "informationUri": INFORMATION_URI,
                    "rules": rules}
    run: dict = {"tool": {"driver": driver},
                 "automationDetails": {"id": f"codecome/{category}/"},
                 "originalUriBaseIds": {"SRCROOT": {"description": {"text": "Root of the audited source code."}}},
                 "columnKind": "utf16CodeUnits",
                 "properties": {"codecome": {"resultsWithoutFile": sum(
                     r["properties"]["codecome"].get("noFile", False) for r in results)}},
                 "results": results}
    if cwes:
        driver["supportedTaxonomies"] = [{"name": "CWE"}]
        run["taxonomies"] = [{"name": "CWE", "organization": "MITRE",
                              "shortDescription": {"text": "Common Weakness Enumeration"},
                              "taxa": [{"id": n} for n in sorted(cwes, key=int)]}]
    return {"$schema": SCHEMA, "version": "2.1.0", "runs": [run]}
