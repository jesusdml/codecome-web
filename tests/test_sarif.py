# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""The findings exported as SARIF."""
import json
import time

import pytest

from app import sarif
from app.itemdb import ItemDB

from .test_api import anon, client  # noqa: F401  (fixtures)


def finding(root, status, fid, *, severity="HIGH", files=("src/app.py",), affected="`src/app.py:2`", extra=""):
    folder = root / "itemdb" / "findings" / status
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"id": fid, "title": f"Title {fid}", "severity": severity, "confidence": "HIGH",
            "cwe": ["CWE-78", "not-a-cwe"], "files": list(files), "symbols": ["f"]}
    head = "\n".join(f"{k}: {json.dumps(v)}" for k, v in meta.items())
    (folder / f"{fid}-x.md").write_text(
        f"---\n{head}\n{extra}---\n\n# Summary\n\nWhat happens.\n\n# Affected code\n\n{affected}\n\n"
        "```\n# not a heading\n```\n\n# Counter-analysis\n\nNot reachable.\n")


@pytest.fixture()
def root(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("import os\nos.system(x)\n")
    return tmp_path


def build(root, **kw):
    log = sarif.build(ItemDB(root).list_findings(), root, version="9.9.9", category="p", audit_id="p/1", **kw)
    return log, log["runs"][0]


def unnamed(result):
    """No real file: the one location says so (code scanning needs every result to have one)."""
    return ([x["physicalLocation"] for x in result["locations"]] == [
        {"artifactLocation": {"uri": "NO-FILE-NAMED", "uriBaseId": "SRCROOT"}, "region": {"startLine": 1}}]
        and result["properties"]["codecome"]["noFile"] and "names no file" in result["message"]["text"])


def test_shape_and_mapping(root):
    finding(root, "CONFIRMED", "CC-0001", extra='cvss_v4: {score: 9.3, vector: "CVSS:4.0/AV:N"}\n')
    log, run = build(root)
    assert log["version"] == "2.1.0"
    rule, result = run["tool"]["driver"]["rules"][0], run["results"][0]
    assert rule["id"] == result["ruleId"] == "CC-0001" and result["ruleIndex"] == 0
    assert rule["properties"]["security-severity"] == "9.3" and result["level"] == "error"
    assert "external/cwe/cwe-78" in rule["properties"]["tags"]
    assert run["taxonomies"][0]["taxa"] == [{"id": "78"}]
    loc = result["locations"][0]["physicalLocation"]
    assert loc == {"artifactLocation": {"uri": "app.py", "uriBaseId": "SRCROOT"}, "region": {"startLine": 2}}
    assert result["kind"] == "fail" and "suppressions" not in result
    assert result["properties"]["codecome"]["proof"] == "validated"
    assert run["automationDetails"]["id"] == "codecome/p/"


def test_states(root):
    finding(root, "PENDING", "CC-0001")
    finding(root, "REJECTED", "CC-0002")
    finding(root, "DUPLICATE", "CC-0003")
    assert [r["ruleId"] for r in build(root)[1]["results"]] == ["CC-0001"]
    results = {r["ruleId"]: r for r in build(root, statuses=("PENDING", "REJECTED"))[1]["results"]}
    assert set(results) == {"CC-0001", "CC-0002"}
    assert results["CC-0002"]["suppressions"] == [
        {"kind": "external", "status": "accepted", "justification": "Not reachable."}]
    assert [r["ruleId"] for r in build(root, statuses=("DUPLICATE",))[1]["results"]] == ["CC-0003"]


def test_location_fingerprint_follows_the_line_not_its_number(root):
    finding(root, "PENDING", "CC-0001")
    before = build(root)[1]["results"][0]
    (root / "src" / "app.py").write_text("import os\n\n\n    os.system(x)\n")
    finding(root, "PENDING", "CC-0001", affected="`src/app.py:4`")
    after = build(root)[1]["results"][0]
    assert before["partialFingerprints"] == after["partialFingerprints"]
    assert before["fingerprints"] == after["fingerprints"]


@pytest.mark.parametrize("path", ["src/../secret", "/etc/passwd", "src/missing.py", "src/link", "src/dir/x",
                                  "secret", "src\\app.py", "src/a\u202eb"])
def test_only_real_files_under_src(root, tmp_path, path):
    (tmp_path / "secret").write_text("key\n")
    (root / "src" / "link").symlink_to(tmp_path / "secret")
    (root / "src" / "dir").symlink_to(tmp_path)
    finding(root, "PENDING", "CC-0001", files=[path], affected=f"`{path}:1`")
    result = build(root)[1]["results"][0]
    assert unnamed(result) and "partialFingerprints" not in result


def test_paths_and_lines_as_real_findings_write_them(root):
    """No src/ in front, and "(lines N-M)" under the file instead of file:N."""
    (root / "src" / "app").mkdir()
    for name in ("redact.py", "runner.py"):
        (root / "src" / "app" / name).write_text("one\ntwo\nthree\nfour\n")
    finding(root, "PENDING", "CC-0001", files=["app/redact.py", "app/runner.py"],
            affected="- `app/redact.py`:\n  - `Redactor.text()` (lines 2-3): splits\n- `app/gone.py`: (line 4)\n"
                     "- `app/runner.py`:\n  - `run()`: calls `os.mkdir` (line 3)")
    result = build(root)[1]["results"][0]
    main = result["locations"][0]["physicalLocation"]
    assert main["artifactLocation"]["uri"] == "app/redact.py" and main["region"] == {"startLine": 2}
    assert [r["physicalLocation"]["artifactLocation"]["uri"] for r in result["relatedLocations"]] == ["app/runner.py"]


def test_a_project_with_its_own_src_folder(root):
    (root / "src" / "src").mkdir()
    (root / "src" / "src" / "a.c").write_text("x\n")
    finding(root, "PENDING", "CC-0001", files=["src/a.c"], affected="`src/a.c:1`")
    loc = build(root)[1]["results"][0]["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "src/a.c" and loc["region"] == {"startLine": 1}


def test_a_line_past_the_end_is_dropped(root):
    finding(root, "PENDING", "CC-0001", affected="`src/app.py:999`")
    assert "region" not in build(root)[1]["results"][0]["locations"][0]["physicalLocation"]


def test_hostile_text_goes_out_clean_and_short(root):
    finding(root, "PENDING", "CC-0001")
    path = next((root / "itemdb/findings/PENDING").iterdir())
    path.write_text(path.read_text().replace('"Title CC-0001"', json.dumps("a\u202eb\x1b[31m" + "z" * 900))
                    .replace('"HIGH"', '["x"]', 1))
    run = build(root)[1]
    text = run["results"][0]["message"]["text"]
    assert text.startswith("ab\\[31m") and len(text) == 301  # one escaped bracket
    assert run["results"][0]["level"] == "warning"  # no usable severity
    json.dumps(run, allow_nan=False).encode("utf-8")


def test_hard_link_is_not_followed(root, tmp_path):
    (tmp_path / "secret").write_text("key\n")
    (root / "src" / "hard").hardlink_to(tmp_path / "secret")
    finding(root, "PENDING", "CC-0001", files=["src/hard"], affected="`src/hard:1`")
    assert unnamed(build(root)[1]["results"][0])


def test_odd_header_values_and_the_count_of_results_without_location(root):
    finding(root, "PENDING", "CC-0001", affected="nothing")
    path = next((root / "itemdb/findings/PENDING").iterdir())
    path.write_text(path.read_text().replace('["CWE-78", "not-a-cwe"]', "89").replace('["src/app.py"]', '"src/app.py"'))
    finding(root, "PENDING", "CC-0002", files=[], affected="nothing")
    run = build(root)[1]
    assert run["taxonomies"][0]["taxa"] == [{"id": "78"}, {"id": "89"}] and not unnamed(run["results"][0])
    assert run["properties"]["codecome"]["resultsWithoutFile"] == 1


def test_uri_is_percent_encoded(root):
    (root / "src" / "a b#é.py").write_text("x\n")
    finding(root, "PENDING", "CC-0001", files=["src/a b#é.py"], affected="nothing cited")
    uri = build(root)[1]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri == "a%20b%23%C3%A9.py"


def test_empty_audit_is_a_valid_log(root):
    assert build(root)[1]["results"] == []


def test_download(client):  # noqa: F811
    r = client.get("/api/findings.sarif")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/sarif+json")
    assert r.headers["content-disposition"].endswith('-codecome.sarif"')
    assert r.headers["cache-control"] == "no-store"
    ids = {x["ruleId"] for x in r.json()["runs"][0]["results"]}
    assert "CC-0002" in ids
    assert {x["ruleId"] for x in client.get("/api/findings.sarif?status=CONFIRMED").json()["runs"][0]["results"]} \
        == {"CC-0002"}
    assert client.get("/api/findings.sarif?status=nope").status_code == 400


def test_download_needs_a_session(anon):  # noqa: F811
    assert anon.get("/api/findings.sarif").status_code == 401


def test_absurd_header_values_do_not_break_the_export(root):
    huge = "0x" + "f" * 5000  # parses as an integer too long to be written out
    finding(root, "PENDING", "CC-0001", extra=f"created_at: {huge}\ncvss_v4: {{score: {huge}}}\nlanguage: security\n"
                                              "category: security\nupdated_at: 2026-01-02\n")
    run = build(root)[1]
    tags = run["tool"]["driver"]["rules"][0]["properties"]["tags"]
    assert len(tags) == len(set(tags)) <= sarif.MAX_TAGS
    extra = run["results"][0]["properties"]["codecome"]
    assert "created_at" not in extra and extra["updated_at"] == "2026-01-02"
    json.dumps(run, allow_nan=False)


def test_a_padded_heading_and_an_id_the_agent_made_up(root):
    finding(root, "PENDING", "CC-0001")
    path = next((root / "itemdb/findings/PENDING").iterdir())
    text = path.read_text()
    path.write_text(text + "\n# a" + " " * 200_000 + "b\n")
    path.with_name("CC-x.md").write_text(text.replace("CC-0001", "evil\\u202e id"))
    started = time.monotonic()
    assert [r["ruleId"] for r in build(root)[1]["results"]] == ["CC-0001"]
    assert time.monotonic() - started < 2
