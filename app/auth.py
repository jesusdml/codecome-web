# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Authentication: users in a file (scrypt, optional TOTP) + sessions kept by the server.

No external dependencies. Passwords are never stored in clear and never travel through chat.
The cookie is a random id; the server keeps only its SHA-256, in memory, so signing out,
changing a password or restarting the web really ends the session.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from pathlib import Path

from . import accounts, totp

log = logging.getLogger("codecome.accounts")

_N, _R, _P = 2**14, 8, 1
COOKIE = "cc_session"
SECURE_COOKIE = "__Host-cc_session"  # with TLS: the browser ties it to this host alone
SESSION_TTL = 8 * 3600
IDLE_TTL = 3600
MAX_PER_USER = 10
MAX_SESSIONS = 1000
CONFIRM_TTL = 600  # seconds, counted from the password (and code), not extended by use
PENDING_TTL = 600  # an MFA enrolment not confirmed in this time is forgotten
MAX_FAILS = 5
LOCKOUT_S = 300
# CC-0005: the per-(ip,user) lockout key is attacker-controlled (a fresh username per request
# keeps it unlocked forever), so a per-IP cap - independent of which username was tried - is
# checked first and short-circuits before the expensive scrypt call.
IP_MAX_FAILS = 50
MAX_TRACKED = 100_000  # upper bound on the lockout table size, so a flood cannot grow it forever

OK, BAD, LOCKED, MFA_REQUIRED, BAD_CODE = "ok", "bad", "locked", "mfa_required", "bad_code"


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (
        _N, _R, _P, base64.b64encode(salt).decode(), base64.b64encode(dk).decode(),
    )


def _verify_hash(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


# Hash for a non-existent user: same response time either way.
_DUMMY = hash_password(secrets.token_hex(8))


def _key_of(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class Auth:
    def __init__(self, users: dict, secret: bytes | None = None, *, secure_cookie: bool = False,
                 now=time.time, users_path: Path | None = None):
        # `secret` is no longer used (sessions are not signed); accepted so callers need not change.
        self.users_path, self._stamp, self._complaint = users_path, None, None
        self.store = accounts.parse(users)
        self.secure_cookie = secure_cookie
        self.cookie = SECURE_COOKIE if secure_cookie else COOKIE
        self._now = now
        self._fails: dict[str, tuple[int, float]] = {}
        self._ip_fails: dict[str, tuple[int, float]] = {}
        self._sessions: dict[str, dict] = {}
        self._lock = threading.RLock()  # requests run in threads

    @classmethod
    def from_env(cls, data_dir: Path) -> "Auth":
        data_dir.mkdir(parents=True, exist_ok=True)
        users_path = Path(os.environ.get("CODECOME_USERS", data_dir / "users.json"))
        a = cls({}, secure_cookie=os.environ.get("CODECOME_COOKIE_SECURE") == "1", users_path=users_path)
        a.reload()
        return a

    @property
    def users(self) -> dict[str, str]:
        return self.store.users

    def reload(self) -> None:
        """adduser.py writes the file while the web runs: read it again when it changed."""
        if self.users_path is None:
            return
        try:
            st = os.lstat(self.users_path)
            stamp = (st.st_mtime_ns, st.st_ino, st.st_size, st.st_mode, st.st_uid)
        except OSError:
            return
        if stamp == self._stamp:
            return
        try:
            store = accounts.parse(accounts.read_raw(self.users_path))
        except (OSError, ValueError) as e:  # untrusted, unreadable or half-written
            if str(e) != self._complaint:
                self._complaint = str(e)
                log.error("users file not loaded, keeping what was loaded before: %s", e)
            return
        if store.malformed:
            log.error('users file: the "#accounts" block is damaged; passwords work, roles and MFA do not')
        self.store, self._stamp, self._complaint = store, stamp, None

    def change(self, mutate):
        """Change the users file (or the in-memory map, in tests) and use the result at once."""
        if self.users_path is None:
            with self._lock:
                raw = dict(self.store.users)
                raw[accounts.META] = {"admins_managed": self.store.managed,
                                      "users": {n: dict(m) for n, m in self.store.meta.items()}}
                result = mutate(raw)
                self.store = accounts.parse(raw)
                return result

        result = accounts.update(self.users_path, mutate)
        self._stamp = None
        self.reload()
        return result

    def change_keeping(self, mutate, user: str, token: str) -> None:
        """A change of one's own credentials: the other sessions end, this one stays. Under the
        session lock, so a request arriving in between (the page polls) cannot find it stale."""
        with self._lock:
            self.change(mutate)
            self.revoke_user(user, keep=token)

    # --- attempt limit (per IP + user) ---
    def _key(self, ip: str, user: str) -> str:
        return f"{ip}|{user}"

    def _sweep(self, table: dict[str, tuple[int, float]]) -> None:
        """CC-0005: bound the lockout tables - drop entries whose window has fully elapsed
        once a table grows past MAX_TRACKED, so an unbounded-username flood cannot grow it
        forever (it was previously never evicted)."""
        if len(table) <= MAX_TRACKED:
            return
        now = self._now()
        for k in [k for k, (_, until) in table.items() if now >= until]:
            table.pop(k, None)

    def locked(self, ip: str, user: str) -> bool:
        n_ip, until_ip = self._ip_fails.get(ip, (0, 0.0))
        if n_ip >= IP_MAX_FAILS and self._now() < until_ip:
            return True  # CC-0005: per-IP cap, independent of the (attacker-chosen) username
        n, until = self._fails.get(self._key(ip, user), (0, 0.0))
        return n >= MAX_FAILS and self._now() < until

    def _fail(self, ip: str, user: str) -> None:
        k = self._key(ip, user)
        n, until = self._fails.get(k, (0, 0.0))
        if until and self._now() >= until:
            n = 0
        self._fails[k] = (n + 1, self._now() + LOCKOUT_S)
        n_ip, until_ip = self._ip_fails.get(ip, (0, 0.0))
        if until_ip and self._now() >= until_ip:
            n_ip = 0
        self._ip_fails[ip] = (n_ip + 1, self._now() + LOCKOUT_S)
        self._sweep(self._fails)
        self._sweep(self._ip_fails)

    # --- password and code ---
    def use_code(self, user: str, code: str) -> str | None:
        """Spend a one-time code or a recovery code: "totp", "recovery" or None. Never twice."""
        found: list[str] = []

        def spend(raw: dict) -> None:
            store = accounts.parse(raw)
            secret = store.totp(user)
            if not secret:
                raise accounts.Refused("bad_code")
            last = secret.get("last_step")
            step = totp.verify(secret["secret"], code, last if isinstance(last, int) else 0, self._now())
            if step is not None:
                accounts.user_meta(raw, user)["totp"]["last_step"] = step
                found.append("totp")
                return
            used = totp.match_recovery(code, store.recovery(user))
            if used is None:
                raise accounts.Refused("bad_code")
            accounts.user_meta(raw, user)["recovery"] = [h for h in store.recovery(user) if h != used]
            found.append("recovery")

        try:
            self.change(spend)
        except accounts.Refused:
            return None
        except (OSError, ValueError) as e:
            log.error("users file: a code could not be recorded, so it is not accepted: %s", e)
            return None
        return found[0]

    def verify(self, ip: str, user: str, password: str, code: str | None = None) -> str:
        """Password, plus the code for users with MFA. Failures count towards the lockout."""
        if self.locked(ip, user):
            return LOCKED
        self.reload()
        stored = self.store.users.get(user)
        if not (_verify_hash(password, stored or _DUMMY) and stored is not None):
            self._fail(ip, user)
            return BAD
        if self.store.totp(user):
            if not code:
                return MFA_REQUIRED  # not a failure: the form asks for the code next
            kind = self.use_code(user, code)
            if kind is None:
                self._fail(ip, user)
                return BAD_CODE
            if kind == "recovery":
                log.warning("recovery code used: user=%s ip=%s left=%d", user, ip, len(self.store.recovery(user)))
        self._fails.pop(self._key(ip, user), None)
        return OK

    def check_login(self, ip: str, user: str, password: str, code: str | None = None) -> bool:
        return self.verify(ip, user, password, code) == OK

    # --- sessions ---
    def make_token(self, user: str) -> str:
        self.reload()
        token = secrets.token_urlsafe(32)
        now = self._now()
        with self._lock:
            mine = sorted((s["created"], k) for k, s in self._sessions.items() if s["user"] == user)
            for _, k in mine[:max(0, len(mine) - MAX_PER_USER + 1)]:
                del self._sessions[k]
            if len(self._sessions) >= MAX_SESSIONS:
                for k in [k for k, s in self._sessions.items() if self._expired(s, now)]:
                    del self._sessions[k]
            while len(self._sessions) >= MAX_SESSIONS:
                del self._sessions[min(self._sessions, key=lambda k: self._sessions[k]["created"])]
            self._sessions[_key_of(token)] = {"user": user, "fp": self.store.fingerprint(user),
                                              "created": now, "seen": now}
        return token

    def _expired(self, session: dict, now: float) -> bool:
        return now >= session["created"] + SESSION_TTL or now >= session["seen"] + IDLE_TTL

    def read_token(self, token: str | None) -> str | None:
        """The user of a live session. A session that stopped being good is removed."""
        if not token:
            return None
        self.reload()
        key, now = _key_of(token), self._now()
        with self._lock:
            s = self._sessions.get(key)
            if s is None:
                return None
            if (self._expired(s, now) or s["user"] not in self.store.users
                    or self.store.fingerprint(s["user"]) != s["fp"]):
                del self._sessions[key]
                return None
            s["seen"] = now
            return s["user"]

    def revoke(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._sessions.pop(_key_of(token), None)

    def revoke_user(self, user: str, keep: str | None = None) -> int:
        """End the user's sessions (all, or all but `keep`). `keep` survives a credential change."""
        kept = _key_of(keep) if keep else None
        with self._lock:
            gone = [k for k, s in self._sessions.items() if s["user"] == user and k != kept]
            for k in gone:
                del self._sessions[k]
            if kept in self._sessions and self._sessions[kept]["user"] == user:
                self._sessions[kept]["fp"] = self.store.fingerprint(user)
                self._sessions[kept].pop("confirmed", None)  # new credentials: prove them again
        return len(gone)

    def count_sessions(self, user: str) -> int:
        now = self._now()
        with self._lock:
            return sum(1 for s in self._sessions.values() if s["user"] == user and not self._expired(s, now)
                       and s["fp"] == self.store.fingerprint(user))

    # --- MFA enrolment: the new secret stays in the session until a code proves it ---
    # --- "I have just proved who I am", for managing other people's accounts ---
    def confirm(self, token: str) -> None:
        with self._lock:
            s = self._sessions.get(_key_of(token))
            if s:
                s["confirmed"] = self._now() + CONFIRM_TTL

    def confirmed(self, token: str) -> bool:
        with self._lock:
            s = self._sessions.get(_key_of(token))
            return bool(s) and self._now() < s.get("confirmed", 0)

    def start_enrolment(self, token: str, secret: str) -> None:
        with self._lock:
            s = self._sessions.get(_key_of(token))
            if s:
                s["pending"] = (secret, self._now() + PENDING_TTL)

    def pending_secret(self, token: str) -> str | None:
        with self._lock:
            s = self._sessions.get(_key_of(token))
            if not s or "pending" not in s or self._now() >= s["pending"][1]:
                return None
            return s["pending"][0]

    def end_enrolment(self, token: str) -> None:
        with self._lock:
            s = self._sessions.get(_key_of(token))
            if s:
                s.pop("pending", None)
