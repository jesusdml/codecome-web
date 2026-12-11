# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""CC-0004: a second-order untrusted agent-written finding file must never 500 the read views,
whatever front matter it carries (NaN/Infinity scalars, YAML alias bombs, oversized bodies)."""
import json
import math
import os

import pytest
import yaml

from app import itemdb
from app.itemdb import FINDING_MAX, FindingNotFound, ItemDB
from tests.test_audit import finding, put


def test_nan_scalar_is_coerced_not_raised(tmp_path):
    finding(tmp_path, "PENDING", "CC-9001")
    put(tmp_path, "itemdb/findings/PENDING/CC-9001-x.md",
        '---\nid: "CC-9001"\ntitle: "x"\nseverity: "LOW"\nfiles: .nan\n---\nbody\n')
    f = ItemDB(tmp_path).get_finding("CC-9001")
    s = f.summary()
    assert s["files"] == []  # a non-list "files" is dropped, never a bare NaN
    json.dumps(s, allow_nan=False)  # must not raise, unlike the real FastAPI renderer would


def test_nan_in_nested_meta_becomes_null(tmp_path):
    put(tmp_path, "itemdb/findings/PENDING/CC-9002-x.md",
        '---\nid: "CC-9002"\ntitle: "x"\nseverity: "LOW"\ncvss_v4:\n  score: .nan\n---\nbody\n')
    d = ItemDB(tmp_path).get_finding("CC-9002").detail()
    assert d["meta"]["cvss_v4"]["score"] is None
    json.dumps(d, allow_nan=False)


def test_yaml_alias_bomb_is_refused_not_expanded(tmp_path):
    # A handful of aliased layers would otherwise blow up exponentially once something walks it.
    body = "a0: &a0 [1,1,1,1,1,1,1,1,1]\n"
    for i in range(1, 8):
        body += f"a{i}: &a{i} [*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1},*a{i - 1}]\n"
    body += "files: *a7\n"
    put(tmp_path, "itemdb/findings/PENDING/CC-9003-x.md", f'---\nid: "CC-9003"\ntitle: "x"\nseverity: "LOW"\n{body}---\nbody\n')
    finding(tmp_path, "PENDING", "CC-9009")  # a sibling, well-formed finding
    findings = ItemDB(tmp_path).list_findings()
    assert [f.id for f in findings] == ["CC-9009"]  # the bomb is skipped, not partially expanded,
    # and - the actual point of this finding - it never breaks the list for everyone else


def test_oversized_finding_file_refused(tmp_path):
    put(tmp_path, "itemdb/findings/PENDING/CC-9004-x.md",
        '---\nid: "CC-9004"\ntitle: "x"\nseverity: "LOW"\n---\n' + "x" * (FINDING_MAX + 1))
    assert ItemDB(tmp_path).list_findings() == []  # skipped, does not break the list


def test_huge_string_is_truncated(tmp_path):
    put(tmp_path, "itemdb/findings/PENDING/CC-9005-x.md",
        '---\nid: "CC-9005"\ntitle: "' + "y" * 5000 + '"\nseverity: "LOW"\n---\nbody\n')
    s = ItemDB(tmp_path).get_finding("CC-9005").summary()
    assert len(s["title"]) <= 500


def test_control_finding_still_round_trips(tmp_path):
    finding(tmp_path, "CONFIRMED", "CC-0001", sev="HIGH")
    f = ItemDB(tmp_path).get_finding("CC-0001")
    assert f.summary()["severity"] == "HIGH" and f.detail()["body"] == "body\n"


def test_no_alias_loader_rejects_plain_yaml_aliases():
    from app.itemdb import _NoAliasLoader
    try:
        yaml.load("a: &a [1]\nb: *a\n", Loader=_NoAliasLoader)
        assert False, "expected a YAMLError"
    except yaml.YAMLError:
        pass


def test_finding_symlink_swapped_in_is_not_followed(tmp_path, monkeypatch):
    finding(tmp_path, "PENDING", "CC-0001")
    secret = tmp_path / "secret"
    secret.write_text("TOPSECRET")
    listed = itemdb._names

    def swap_after_listing(fd):
        names = listed(fd)
        for n in names:
            p = tmp_path / "itemdb/findings/PENDING" / n
            p.unlink()
            p.symlink_to(secret)
        return names

    monkeypatch.setattr(itemdb, "_names", swap_after_listing)
    assert ItemDB(tmp_path).list_findings() == []
    with pytest.raises(FindingNotFound):
        ItemDB(tmp_path).raw_finding("CC-0001")


@pytest.mark.parametrize("level", ["itemdb", "itemdb/findings", "itemdb/findings/PENDING"])
def test_linked_folder_is_ignored(tmp_path, level):
    finding(tmp_path / "elsewhere", "PENDING", "CC-0001")
    link = tmp_path / "ws" / level
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "elsewhere" / level)
    assert ItemDB(tmp_path / "ws").list_findings() == []


def test_hardlinked_finding_is_skipped(tmp_path):
    finding(tmp_path, "PENDING", "CC-0001")
    secret = tmp_path / "secret"
    secret.write_text("TOPSECRET")
    os.link(secret, tmp_path / "itemdb/findings/PENDING/CC-0002.md")
    assert [f.id for f in ItemDB(tmp_path).list_findings()] == ["CC-0001"]


def test_fifo_finding_does_not_block(tmp_path):
    finding(tmp_path, "PENDING", "CC-0001")
    os.mkfifo(tmp_path / "itemdb/findings/PENDING/CC-0002.md")
    assert [f.id for f in ItemDB(tmp_path).list_findings()] == ["CC-0001"]


def test_windows_line_ends_still_parse(tmp_path):
    p = tmp_path / "itemdb/findings/PENDING/CC-0007.md"
    p.parent.mkdir(parents=True)
    p.write_bytes(b'---\r\ntitle: "crlf"\r\n---\r\nbody\r\n')
    assert ItemDB(tmp_path).get_finding("CC-0007").summary()["title"] == "crlf"
