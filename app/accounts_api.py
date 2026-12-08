# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Users from the web (administrators) and "My account" (everybody), with their guards.

Responses never carry hashes, and a TOTP secret or recovery codes only once, to their owner.
Changes ask the acting person for their password (and code) again, with 403 on failure: a 401
would sign the front end out. Managing other accounts remembers that proof for ten minutes.
"""

from __future__ import annotations

import logging
import socket
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import accounts, totp
from .auth import BAD_CODE, LOCKED, MFA_REQUIRED, OK, hash_password

log = logging.getLogger("codecome.accounts")

STATUS = {"user_exists": 409, "user_not_found": 404, "last_admin": 409, "admin_pinned": 409,
          "users_file_malformed": 409, "settings_forbidden": 403}


class Proof(BaseModel):
    current_password: str | None = Field(default=None, max_length=256)
    code: str | None = Field(default=None, max_length=32)


class NewUser(Proof):
    name: str = Field(max_length=64)
    password: str = Field(max_length=1024)
    admin: bool = False


class NewPassword(Proof):
    password: str = Field(max_length=1024)


class Role(Proof):
    admin: bool


class Assignment(BaseModel):
    profile: str | None = Field(default=None, max_length=64)


class Removal(Proof):
    confirm: str = Field(max_length=64)


class Code(BaseModel):
    code: str = Field(max_length=32)


def build(*, get_auth, get_unit, api_error, require_user, profile_names, profile_problem) -> APIRouter:
    """`get_auth`/`get_unit` are called per request: main.auth and main.ADMINS can be replaced."""

    def same_origin_strict(request: Request) -> None:
        """Unlike same_origin, a request that does not say where it comes from is refused."""
        origin = request.headers.get("origin")
        if origin:
            ok = urlparse(origin).netloc == request.headers.get("host")
        else:
            ok = request.headers.get("sec-fetch-site") == "same-origin"
        if not ok:
            raise api_error(403, "origin_not_allowed")

    router = APIRouter(prefix="/api", dependencies=[Depends(require_user)])
    write = [Depends(same_origin_strict)]

    def ip_of(request: Request) -> str:
        return request.client.host if request.client else "?"

    def token_of(request: Request) -> str:
        return request.cookies.get(get_auth().cookie) or ""

    def note(request: Request, actor: str, action: str, target: str) -> None:
        log.warning("%s: by=%s ip=%s user=%s", action, actor, ip_of(request), target)

    def require_admin(user: str = Depends(require_user)) -> str:
        if not accounts.is_admin(get_auth().store, user, get_unit()):
            raise api_error(403, "settings_forbidden")
        return user

    def reauth(request: Request, user: str, proof: Proof, remembered: bool = False) -> None:
        """`remembered`: managing others, where a recent proof by this same session is enough.
        One's own password, two-step sign-in and recovery codes are asked every time."""
        if not proof.current_password:
            if remembered and get_auth().confirmed(token_of(request)):
                return
            raise api_error(403, "reauth_needed")
        result = get_auth().verify(ip_of(request), user, proof.current_password, proof.code)
        if result == OK:
            if remembered:
                get_auth().confirm(token_of(request))
            return
        log.warning("reauthentication failed (%s): user=%s ip=%s", result, user, ip_of(request))
        if result == LOCKED:
            raise api_error(429, "too_many_attempts")
        raise api_error(403, {MFA_REQUIRED: "mfa_required", BAD_CODE: "bad_code"}.get(result, "reauth_failed"))

    def apply(mutate, keep: tuple[str, str] | None = None) -> None:
        """`keep` = (user, token): the session that survives a change of one's own credentials."""
        try:
            if keep:
                get_auth().change_keeping(mutate, *keep)
            else:
                get_auth().change(mutate)
        except accounts.Refused as e:
            raise api_error(STATUS.get(e.code, 400), e.code)
        except (OSError, ValueError) as e:
            log.error("users file could not be written: %s", e)
            raise api_error(500, "users_file_unavailable")

    def as_admin(actor: str, change):
        """The actor's role is checked again inside the file lock, together with the guards."""
        def mutate(raw: dict) -> None:
            store = accounts.parse(raw)
            if actor not in store.users or not accounts.is_admin(store, actor, get_unit()):
                raise accounts.Refused("settings_forbidden")
            change(raw)
        return mutate

    def checked_password(password: str) -> str:
        problem = accounts.password_problem(password)
        if problem:
            raise api_error(400, problem, min=accounts.PASSWORD_MIN)
        return hash_password(password)

    def other(actor: str, name: str, code: str) -> None:
        if actor == name:
            raise api_error(400, code)

    # --- everybody ---
    @router.get("/me")
    def me(request: Request, user: str = Depends(require_user)):
        store = get_auth().store
        return {"user": user, "admin": accounts.is_admin(store, user, get_unit()),
                "mfa": store.totp(user) is not None, "recovery_left": len(store.recovery(user)),
                "sessions": get_auth().count_sessions(user),
                "confirmed": get_auth().confirmed(token_of(request))}

    @router.put("/account/password", dependencies=write)
    def own_password(body: NewPassword, request: Request, user: str = Depends(require_user)):
        reauth(request, user, body)
        hashed = checked_password(body.password)
        apply(lambda raw: accounts.set_password(raw, user, hashed), keep=(user, token_of(request)))
        note(request, user, "password changed", user)
        return {"ok": True}

    @router.post("/account/sessions/revoke-others", dependencies=write)
    def revoke_others(request: Request, user: str = Depends(require_user)):
        n = get_auth().revoke_user(user, keep=token_of(request))
        note(request, user, "other sessions closed", user)
        return {"closed": n}

    @router.post("/account/mfa/start", dependencies=write)
    def mfa_start(body: Proof, request: Request, user: str = Depends(require_user)):
        if get_auth().store.totp(user):
            raise api_error(409, "mfa_already_on")
        reauth(request, user, body)
        secret = totp.new_secret()
        get_auth().start_enrolment(token_of(request), secret)
        return {"secret": secret, "uri": totp.uri(secret, user, socket.gethostname().split(".")[0])}

    @router.post("/account/mfa/confirm", dependencies=write)
    def mfa_confirm(body: Code, request: Request, user: str = Depends(require_user)):
        auth = get_auth()
        secret = auth.pending_secret(token_of(request))
        if not secret:
            raise api_error(409, "mfa_not_started")
        if auth.locked(ip_of(request), user):
            raise api_error(429, "too_many_attempts")
        step = totp.verify(secret, body.code, 0, auth._now())
        if step is None:
            auth._fail(ip_of(request), user)
            raise api_error(403, "bad_code")
        codes = totp.new_recovery_codes()

        def enrol(raw: dict) -> None:
            if accounts.parse(raw).totp(user):
                raise accounts.Refused("mfa_already_on")
            meta = accounts.user_meta(raw, user)
            meta["totp"] = {"secret": secret, "last_step": step, "since": int(auth._now())}
            meta["recovery"] = [totp.recovery_hash(c) for c in codes]
        apply(enrol, keep=(user, token_of(request)))
        auth.end_enrolment(token_of(request))
        note(request, user, "MFA enabled", user)
        return {"recovery_codes": codes}

    def need_mfa(user: str) -> None:
        if not get_auth().store.totp(user):
            raise api_error(409, "mfa_not_on")

    @router.post("/account/mfa/disable", dependencies=write)
    def mfa_disable(body: Proof, request: Request, user: str = Depends(require_user)):
        need_mfa(user)
        reauth(request, user, body)
        apply(lambda raw: accounts.reset_mfa(raw, user), keep=(user, token_of(request)))
        note(request, user, "MFA disabled", user)
        return {"ok": True}

    @router.post("/account/mfa/recovery", dependencies=write)
    def mfa_recovery(body: Proof, request: Request, user: str = Depends(require_user)):
        need_mfa(user)
        reauth(request, user, body)
        codes = totp.new_recovery_codes()

        def renew(raw: dict) -> None:
            accounts.user_meta(raw, user)["recovery"] = [totp.recovery_hash(c) for c in codes]
        apply(renew)
        note(request, user, "recovery codes renewed", user)
        return {"recovery_codes": codes}

    # --- administrators ---
    @router.get("/users")
    def list_users(actor: str = Depends(require_admin)):
        auth, unit = get_auth(), get_unit()
        auth.reload()
        store = auth.store
        def given(n: str) -> dict:  # administrators choose theirs in Settings, nothing to assign
            if accounts.is_admin(store, n, unit):
                return {"profile": None, "profile_problem": None}
            return {"profile": store.profile(n), "profile_problem": profile_problem(store.profile(n))}

        return {"admins_managed": store.managed, "profiles": profile_names(),
                "users": [{**given(n), "name": n, "admin": accounts.is_admin(store, n, unit),
                           "admin_source": accounts.admin_source(store, n, unit), "pinned": n in unit,
                           "mfa": store.totp(n) is not None, "sessions": auth.count_sessions(n),
                           "you": n == actor} for n in sorted(store.users)]}

    @router.put("/users/{name}/profile", dependencies=write)
    def assign_profile(name: str, body: Assignment, request: Request, actor: str = Depends(require_admin)):
        """Not a credential: like editing profiles, it asks for no password."""
        if body.profile and body.profile not in profile_names():
            raise api_error(404, "profile_not_found")
        apply(as_admin(actor, lambda raw: accounts.set_profile(raw, name, body.profile)))
        note(request, actor, "profile assigned: " + (body.profile or "none"), name)
        return {"ok": True}

    @router.post("/users", dependencies=write, status_code=201)
    def create_user(body: NewUser, request: Request, actor: str = Depends(require_admin)):
        if not accounts.name_ok(body.name):
            raise api_error(400, "invalid_user_name")
        hashed = checked_password(body.password)
        reauth(request, actor, body, remembered=True)
        apply(as_admin(actor, lambda raw: accounts.add_user(raw, body.name, hashed, body.admin, get_unit())))
        get_auth().revoke_user(body.name)  # nothing left over from an earlier user of that name
        note(request, actor, "user created" + (" as admin" if body.admin else ""), body.name)
        return {"ok": True}

    @router.put("/users/{name}/password", dependencies=write)
    def set_user_password(name: str, body: NewPassword, request: Request, actor: str = Depends(require_admin)):
        other(actor, name, "use_account_page")
        hashed = checked_password(body.password)
        reauth(request, actor, body, remembered=True)
        apply(as_admin(actor, lambda raw: accounts.set_password(raw, name, hashed)))
        get_auth().revoke_user(name)
        note(request, actor, "password reset", name)
        return {"ok": True}

    @router.put("/users/{name}/admin", dependencies=write)
    def set_user_role(name: str, body: Role, request: Request, actor: str = Depends(require_admin)):
        if not body.admin:
            other(actor, name, "cannot_demote_self")
        reauth(request, actor, body, remembered=True)
        apply(as_admin(actor, lambda raw: accounts.set_admin(raw, name, body.admin, get_unit())))
        note(request, actor, "made admin" if body.admin else "admin removed", name)
        return {"ok": True}

    @router.post("/users/{name}/mfa/reset", dependencies=write)
    def reset_user_mfa(name: str, body: Proof, request: Request, actor: str = Depends(require_admin)):
        other(actor, name, "use_account_page")
        reauth(request, actor, body, remembered=True)
        apply(as_admin(actor, lambda raw: accounts.reset_mfa(raw, name)))
        get_auth().revoke_user(name)
        note(request, actor, "MFA reset", name)
        return {"ok": True}

    @router.post("/users/{name}/sessions/revoke", dependencies=write)
    def revoke_sessions(name: str, request: Request, actor: str = Depends(require_admin)):
        other(actor, name, "use_account_page")
        if name not in get_auth().users:
            raise api_error(404, "user_not_found")
        n = get_auth().revoke_user(name)
        note(request, actor, "sessions closed", name)
        return {"closed": n}

    @router.delete("/users/{name}", dependencies=write)
    def delete_user(name: str, body: Removal, request: Request, actor: str = Depends(require_admin)):
        other(actor, name, "cannot_delete_self")
        if body.confirm != name:
            raise api_error(422, "confirm_mismatch")
        reauth(request, actor, body, remembered=True)
        apply(as_admin(actor, lambda raw: accounts.delete_user(raw, name, get_unit())))
        get_auth().revoke_user(name)
        note(request, actor, "user deleted", name)
        return {"ok": True}

    return router
