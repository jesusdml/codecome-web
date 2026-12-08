# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""One-time codes (RFC 6238 over RFC 4226) and recovery codes, standard library only.

SHA-1, 6 digits, 30 seconds: what every authenticator app accepts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

STEP_S, DIGITS, WINDOW = 30, 6, 1
ISSUER = "CodeCome Web"
RECOVERY_COUNT, RECOVERY_LEN = 10, 10
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def uri(secret: str, user: str, host: str = "") -> str:
    """`host` tells apart the entries of two installations in the same authenticator app."""
    issuer = quote(ISSUER)
    account = quote(user) + (f"@{quote(host)}" if host else "")
    return (f"otpauth://totp/{issuer}:{account}?secret={secret}&issuer={issuer}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_S}")


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    pos = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[pos:pos + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def verify(secret: str, code: str, last_step: int, now: float) -> int | None:
    """The time step the code belongs to, or None. A step already used never counts again."""
    code = code.replace(" ", "")
    if len(code) != DIGITS or not code.isascii() or not code.isdigit():
        return None
    current = int(now) // STEP_S
    for step in range(current - WINDOW, current + WINDOW + 1):
        try:
            match = hmac.compare_digest(code_at(secret, step), code)
        except (ValueError, struct.error):
            return None  # a secret broken by hand
        if match and step > last_step:
            return step
    return None


def new_recovery_codes() -> list[str]:
    codes = ["".join(secrets.choice(_B32) for _ in range(RECOVERY_LEN)) for _ in range(RECOVERY_COUNT)]
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def recovery_hash(code: str) -> str:
    plain = code.replace("-", "").replace(" ", "").upper()
    return hashlib.sha256(plain.encode("utf-8", "replace")).hexdigest()


def match_recovery(code: str, hashes: list[str]) -> str | None:
    wanted = recovery_hash(code)
    return next((h for h in hashes if hmac.compare_digest(h.encode(), wanted.encode())), None)
