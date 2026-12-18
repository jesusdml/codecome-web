# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""app/owasp.py: the CWE table and what is made of odd headers."""
import pytest

from app import owasp


def test_every_cwe_is_in_one_category_with_the_published_counts():
    counts = [sum(c == code for c in owasp.CWE.values()) for code, _ in owasp.CATEGORIES]
    assert counts == [40, 16, 6, 32, 37, 39, 36, 14, 5, 24] and len(owasp.CWE) == 249


@pytest.mark.parametrize("value,expected", [
    ("CWE-79", ["A05"]), (862, ["A01"]), (["CWE-798", "cwe-0502", "CWE-502"], ["A07", "A08"]),
    ("CWE-209", ["A10"]), ("CWE-477", []), (None, []), (True, []), (10**100, []), (["x", {}, -1], []),
])
def test_categorize(value, expected):
    assert owasp.categorize(value) == expected
