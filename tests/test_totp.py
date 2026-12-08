# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import base64

import pytest

from app import totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize("when,expected", [  # RFC 6238 appendix B (SHA-1), last 6 of the 8 digits
    (59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"),
    (2000000000, "279037"), (20000000000, "353130")])
def test_rfc_vectors(when, expected):
    assert totp.code_at(RFC_SECRET, when // 30) == expected
    assert totp.verify(RFC_SECRET, expected, 0, when) == when // 30


def test_window_of_one_step_and_no_replay():
    secret, now = totp.new_secret(), 1_000_000.0
    step = int(now) // 30
    for delta in (-1, 0, 1):
        assert totp.verify(secret, totp.code_at(secret, step + delta), 0, now) == step + delta
    for delta in (-2, 2):
        assert totp.verify(secret, totp.code_at(secret, step + delta), 0, now) is None
    assert totp.verify(secret, totp.code_at(secret, step), step, now) is None  # used already


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "１２３４５６", None])
def test_malformed_codes(code):
    assert totp.verify(RFC_SECRET, code or "", 0, 59) is None


def test_recovery_codes():
    codes = totp.new_recovery_codes()
    assert len(set(codes)) == 10 and all(len(c) == 11 and c[5] == "-" for c in codes)
    hashes = [totp.recovery_hash(c) for c in codes]
    assert totp.match_recovery(codes[3].lower().replace("-", " "), hashes) == hashes[3]
    assert totp.match_recovery("AAAAA-AAAAA", hashes) is None


def test_uri_names_no_host():
    assert totp.uri("ABC", "ana", "my-box").startswith("otpauth://totp/CodeCome%20Web:ana@my-box?secret=ABC&")
    u = totp.uri("ABC", "ana")
    assert u.startswith("otpauth://totp/CodeCome%20Web:ana?secret=ABC&issuer=CodeCome%20Web")
