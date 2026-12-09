# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""A failed phase says why: which cause is read from where, and which one wins."""
import json
from pathlib import Path

import pytest

from app.monitor import TranscriptTail, error_cause, log_cause
from app.runner import CAUSES, Runner

LOCALES = Path(__file__).resolve().parent.parent / "app" / "locales"
CREDIT = {"name": "APIError", "data": {"statusCode": 400, "message":
          "Your credit balance is too low to access the Anthropic API."}}


@pytest.mark.parametrize("error,cause", [
    (CREDIT, "no_credit"),
    ({"name": "APIError", "data": {"statusCode": 429, "message": "Rate", "responseBody": '{"code":"insufficient_quota"}'}}, "no_credit"),
    ({"name": "APIError", "data": {"statusCode": 401, "message": "invalid x-api-key"}}, "key_rejected"),
    ({"name": "ProviderAuthError", "data": {}}, "key_rejected"),
    ({"name": "ContextOverflowError", "data": {"message": "too big"}}, "context_too_small"),
    ({"name": "APIError", "data": {"message": "prompt is too long: 210000 tokens"}}, "context_too_small"),
    ({"name": "MessageOutputLengthError", "data": {}}, "output_limit"),
    ({"name": "APIError", "data": {"statusCode": 529, "message": "Overloaded"}}, None),
    ({"name": "APIError", "data": "not an object"}, None),
    ("text", None), (None, None),
])
def test_error_cause(error, cause):
    assert error_cause(error) == cause


@pytest.mark.parametrize("line,cause", [
    ("reason: CodeCome observed output budget exhaustion (finish reason 'length'). The", "output_limit"),
    ("reason: CodeCome observed the model/provider stop mid-turn with finish reason 'tool-calls' after 57", "cut_off"),
    ("reason: Phase 5 reported terminal finish reason 'stop', but required durable artifacts were not", "no_result"),
    ("reason: something else", None),
    ("the audited code prints: CodeCome observed output budget exhaustion", None),
])
def test_log_cause(tmp_path, line, cause):
    log = tmp_path / "1.log"
    log.write_text("Phase 5 did not complete cleanly (exit code 2)\n  " + line.replace(" ", " \x1b[31m", 1) + "\n")
    assert log_cause(log) == cause


def why(tmp_path, events, line=""):
    tail = TranscriptTail(tmp_path)
    for e in events:
        tail._on_event(e, 1.0)
    log = tmp_path / "1.log"
    log.write_text(line)
    runner = Runner.__new__(Runner)
    runner.clock, runner.profiles = (lambda: 2.0), None
    return json.loads(runner._why_failed(2, tail, log, "anthropic/claude-x"))


def failed(error):
    return {"type": "session.error", "properties": {"error": error}}


def step(reason):
    return {"type": "message.part.updated", "properties": {"part": {"type": "step-finish", "reason": reason}}}


CUT = "  reason: CodeCome observed the model/provider stop mid-turn with finish reason 'tool-calls' after 3"


def test_no_credit_wins_over_the_cut_off_codecome_reports(tmp_path):
    got = why(tmp_path, [step("tool-calls"), failed(CREDIT)], CUT)
    assert got == {"code": "no_credit", "params": {"model": "anthropic/claude-x"}}


def test_an_error_the_run_recovered_from_is_not_blamed(tmp_path):
    assert why(tmp_path, [failed(CREDIT), step("stop")], CUT)["code"] == "cut_off"


def test_error_in_the_message_and_in_a_retry_are_read_too(tmp_path):
    msg = {"type": "message.updated", "properties": {"info": {"id": "m", "error": CREDIT}}}
    assert why(tmp_path, [msg])["code"] == "no_credit"
    retry = {"type": "session.status", "properties": {"status": {"type": "retry", "message": "insufficient_quota"}}}
    assert why(tmp_path, [retry])["code"] == "no_credit"


def test_unknown_failures_still_give_the_exit_code(tmp_path):
    assert why(tmp_path, [], "boom") == {"code": "exit_code", "params": {"code": 2}}


def test_every_cause_has_text_and_advice_in_every_language():
    for f in LOCALES.glob("*.json"):
        texts = json.loads(f.read_text(encoding="utf-8"))
        for cause in CAUSES:
            assert "{model}" in texts[f"error.{cause}"] and texts[f"error.{cause}.hint"], (f.name, cause)


@pytest.mark.parametrize("message,status,cause", [
    ("Cannot connect to API: ECONNREFUSED: Unable to connect.", None, "unreachable"),
    ("getaddrinfo ENOTFOUND lab.invalid", None, "unreachable"),
    ("connect ETIMEDOUT", None, "unreachable"),
    ("upstream said ECONNREFUSED", 502, None),  # with a status, somebody did answer
])
def test_nobody_answering_is_a_cause_of_its_own(message, status, cause):
    data = {"message": message, **({"statusCode": status} if status else {})}
    assert error_cause({"name": "APIError", "data": data}) == cause


@pytest.mark.parametrize("message,status,cause", [
    ("Too Many Requests", 429, "rate_limited"),
    ("whatever the provider says", 429, "rate_limited"),
    ("Rate limit exceeded, try later", None, "rate_limited"),
    ("insufficient_quota", 429, "no_credit"),  # waiting would not help
    ("rate limit", 500, None),
])
def test_too_many_requests_is_a_cause_of_its_own(message, status, cause):
    data = {"message": message, **({"statusCode": status} if status else {})}
    assert error_cause({"name": "APIError", "data": data}) == cause
