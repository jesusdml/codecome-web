# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Findings grouped by OWASP Top 10:2025, from each finding's CWE. Pure: no I/O.

The CWE lists are those of each category's page at https://top10.owasp.org/2025/ ("List of Mapped
CWEs", read 2026-12-18), (c) 2021-2025 OWASP Top 10 Team, CC BY 3.0. A grouping, never a statement
of coverage or compliance.
"""
from __future__ import annotations

import re

EDITION = "2025"
_TABLE = (
    ("A01", "Broken Access Control",
     "22 23 36 59 61 65 200 201 219 276 281 282 283 284 285 352 359 377 379 402 424 425 441 497 538 540 548 552 "
     "566 601 615 639 668 732 749 862 863 918 922 1275"),
    ("A02", "Security Misconfiguration", "5 11 13 15 16 260 315 489 526 547 611 614 776 942 1004 1174"),
    ("A03", "Software Supply Chain Failures", "447 1035 1104 1329 1357 1395"),
    ("A04", "Cryptographic Failures",
     "261 296 319 320 321 322 323 324 325 326 327 328 329 330 331 332 334 335 336 337 338 340 342 347 523 757 759 "
     "760 780 916 1240 1241"),
    ("A05", "Injection",
     "20 74 76 77 78 79 80 83 86 88 89 90 91 93 94 95 96 97 98 99 103 104 112 113 114 115 116 129 159 470 493 500 "
     "564 610 643 644 917"),
    ("A06", "Insecure Design",
     "73 183 256 266 269 286 311 312 313 316 362 382 419 434 436 444 451 454 472 501 522 525 539 598 602 628 642 "
     "646 653 656 657 676 693 799 807 841 1021 1022 1125"),
    ("A07", "Authentication Failures",
     "258 259 287 288 289 290 291 293 294 295 297 298 299 300 302 303 304 305 306 307 308 309 346 350 384 521 613 "
     "620 640 798 940 941 1390 1391 1392 1393"),
    ("A08", "Software or Data Integrity Failures", "345 353 426 427 494 502 506 509 565 784 829 830 915 926"),
    ("A09", "Security Logging and Alerting Failures", "117 221 223 532 778"),
    ("A10", "Mishandling of Exceptional Conditions",
     "209 215 234 235 248 252 274 280 369 390 391 394 396 397 460 476 478 484 550 636 703 754 755 756"),
)
CATEGORIES = tuple((code, name) for code, name, _ in _TABLE)
CWE = {int(n): code for code, _, numbers in _TABLE for n in numbers.split()}


def cwes(value) -> list[str]:
    """The numbers in a finding's `cwe`, written as CWE-78, 78 or a list of either."""
    found = set()
    for item in (value if isinstance(value, list) else [value])[:50]:
        # A huge YAML integer cannot even be turned into text.
        if isinstance(item, int) and not isinstance(item, bool) and 0 < item < 10**6:
            found.add(str(item))
        elif isinstance(item, str) and (m := re.fullmatch(r"(?:CWE-)?(\d{1,6})", item.strip()[:20].upper())):
            found.add(str(int(m.group(1))))
    return sorted(found, key=int)


def categorize(value) -> list[str]:
    """The category codes of a finding's `cwe`, in order; none for a CWE OWASP does not list."""
    return sorted({CWE[int(n)] for n in cwes(value) if int(n) in CWE})
