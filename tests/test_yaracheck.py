# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""app/yaracheck.py: what counts as a tested rule, and what a hostile rules file cannot do."""
import pytest

from app import yaracheck
from app.yaracheck import RuleError, verify

GOOD = 'rule planted_git_config { strings: $a = "fsmonitor = .git/" condition: $a }'


@pytest.fixture()
def ws(tmp_path):
    ev, src = tmp_path / "evidence", tmp_path / "src"
    (ev / "exploits").mkdir(parents=True)
    (src / "app").mkdir(parents=True)
    (ev / "exploits/config").write_text("[core]\n\tfsmonitor = .git/x.sh\n")
    (src / "app/main.py").write_text("print('hello')\n")
    return ev, src


def run(ws, source, samples=("exploits/config",)):
    return verify(source, ws[0], list(samples), ws[1])


def test_matches_the_exploit_and_stays_silent_on_the_code(ws):
    r = run(ws, GOOD)
    assert r["status"] == "tested" and r["samples"] == 1 and r["clean_files"] == 1
    assert r["rules"][0]["hits"] == ["exploits/config"] and r["rules"][0]["false_hits"] == []


@pytest.mark.parametrize("source,reason", [
    ("rule everything { condition: true }", "matches_clean_code"),
    ('rule nothing { strings: $a = "not there" condition: $a }', "misses_the_samples"),
    ('rule code { strings: $a = "hello" condition: $a }', "matches_clean_code"),
])
def test_a_rule_that_does_not_discriminate_fails(ws, source, reason):
    r = run(ws, source)
    assert r["status"] == "failed" and r["rules"][0]["reason"] == reason


def test_one_bad_rule_does_not_hide_behind_a_good_one(ws):
    r = run(ws, GOOD + "\nrule everything { condition: true }")
    assert r["status"] == "failed" and [x["status"] for x in r["rules"]] == ["tested", "failed"]


def test_without_samples_or_code_it_is_untested_never_good(ws, tmp_path):
    assert run(ws, GOOD, samples=())["status"] == "untested"
    r = verify(GOOD, ws[0], ["exploits/config"], tmp_path / "no-such-folder")
    assert r["status"] == "untested" and r["rules"][0]["reason"] == "no_clean_code"


@pytest.mark.parametrize("source", [
    'include "/etc/passwd"\n' + GOOD,
    'import "pe"\n' + GOOD,
    'import /* a "comment" */ "pe"\n' + GOOD,
    'import // x\n "console"\nrule a { condition: console.log("x") }',
    'rule a { strings: $r = /a\\/*b/ condition: $r }\nimport "pe"',
])
def test_no_includes_and_no_modules(ws, source):
    with pytest.raises(RuleError) as e:
        run(ws, source)
    assert e.value.code == "yara_not_allowed"


def test_the_words_inside_strings_and_comments_are_fine(ws):
    source = '// import "pe"\nrule a { strings: $a = "import " $b = "include" $c = /import "x"/ condition: any of them }'
    assert run(ws, source)["rules"][0]["reason"] == "misses_the_samples"


@pytest.mark.parametrize("source,code", [
    ("rule broken {", "yara_does_not_compile"),
    ("private rule only { condition: true }", "yara_no_rules"),
    ("\n".join(f"rule r{i} {{ condition: false }}" for i in range(21)), "yara_too_many_rules"),
    ("//" + "x" * yaracheck.MAX_RULES_BYTES, "yara_too_large"),
])
def test_rules_that_are_not_accepted(ws, source, code):
    with pytest.raises(RuleError) as e:
        run(ws, source)
    assert e.value.code == code


def test_samples_cannot_leave_the_evidence_folder(ws, tmp_path):
    (tmp_path / "secret").write_text("fsmonitor = .git/")
    (ws[0] / "link").symlink_to(tmp_path / "secret")
    (ws[0] / "out").symlink_to(tmp_path)
    for name in ("../secret", str(tmp_path / "secret"), "link", "out/secret", "missing", ""):
        with pytest.raises(RuleError) as e:
            run(ws, GOOD, samples=(name,))
        assert e.value.code == "yara_bad_sample", name


def test_links_in_the_code_are_not_followed_and_big_files_are_counted(ws, tmp_path, monkeypatch):
    (tmp_path / "outside").write_text("fsmonitor = .git/")
    (ws[1] / "link").symlink_to(tmp_path / "outside")
    (ws[1] / "dirlink").symlink_to(tmp_path)
    monkeypatch.setattr(yaracheck, "MAX_FILE", 64)
    (ws[1] / "big.bin").write_bytes(b"x" * 100)
    r = run(ws, GOOD)
    assert r["status"] == "tested" and r["clean_files"] == 1 and r["skipped_files"] == 1


def test_the_whole_check_has_a_time_budget(ws, monkeypatch):
    monkeypatch.setattr(yaracheck, "BUDGET_S", 0)
    with pytest.raises(RuleError) as e:
        run(ws, GOOD)
    assert e.value.code == "yara_too_slow"
