"""Authentification : sessions longues, passkeys (WebAuthn), mot de passe de secours."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, Request, Response
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from . import db
from .config import settings

COOKIE = "sillon_session"


# --- sessions ---------------------------------------------------------------
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(response: Response, label: str | None = None) -> None:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=settings.session_days)
    with db.connect() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now.isoformat(),))
        conn.execute(
            "INSERT INTO sessions(token_hash, created_at, expires_at, last_seen, label) VALUES(?, ?, ?, ?, ?)",
            (_hash(token), now.isoformat(), expires.isoformat(), now.isoformat(), (label or "")[:120]),
        )
    response.set_cookie(
        COOKIE, token, max_age=settings.session_days * 86400, httponly=True,
        secure=settings.cookie_secure, samesite="lax", path="/",
    )


def destroy_session(request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        with db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
    response.delete_cookie(COOKIE, path="/")


def session_valid(request: Request) -> bool:
    token = request.cookies.get(COOKIE)
    if not token:
        return False
    now = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT expires_at FROM sessions WHERE token_hash = ?", (_hash(token),)
        ).fetchone()
        if not row or row["expires_at"] < now:
            return False
        conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, _hash(token)))
    return True


def require_user(request: Request) -> None:
    if not session_valid(request):
        raise HTTPException(401, "Connexion requise")


def require_user_or_key(request: Request) -> None:
    """Pour la tuile Homepage : session ou en-tête X-API-Key."""
    key = request.headers.get("x-api-key", "")
    if settings.api_key and key and hmac.compare_digest(key, settings.api_key):
        return
    require_user(request)


# --- anti force brute -------------------------------------------------------
_fails: dict[str, list[float]] = {}
WINDOW = 15 * 60
MAX_PER_IP = 5
MAX_GLOBAL = 30


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _recent(key: str) -> list[float]:
    cutoff = time.time() - WINDOW
    hits = [t for t in _fails.get(key, []) if t > cutoff]
    _fails[key] = hits
    return hits


def check_rate(request: Request) -> None:
    if len(_recent(client_ip(request))) >= MAX_PER_IP or len(_recent("*")) >= MAX_GLOBAL:
        raise HTTPException(429, "Trop de tentatives. Réessaie dans 15 minutes.")


def record_failure(request: Request) -> None:
    now = time.time()
    _fails.setdefault(client_ip(request), []).append(now)
    _fails.setdefault("*", []).append(now)


def check_password(candidate: str) -> bool:
    if not settings.password:
        return False
    return hmac.compare_digest(candidate.encode(), settings.password.encode())


# --- passkeys ---------------------------------------------------------------
_challenges: dict[str, tuple[bytes, float]] = {}


def _put_challenge(challenge: bytes) -> str:
    now = time.time()
    for k, (_, exp) in list(_challenges.items()):
        if exp < now:
            del _challenges[k]
    cid = secrets.token_urlsafe(16)
    _challenges[cid] = (challenge, now + 300)
    return cid


def _pop_challenge(cid: str) -> bytes:
    item = _challenges.pop(cid or "", None)
    if not item or item[1] < time.time():
        raise HTTPException(400, "Demande expirée, recommence.")
    return item[0]


def _user_id() -> bytes:
    value = db.get_meta("webauthn_user_id")
    if not value:
        value = bytes_to_base64url(secrets.token_bytes(16))
        db.set_meta("webauthn_user_id", value)
    return base64url_to_bytes(value)


def list_passkeys() -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT credential_id, name, created_at, last_used FROM passkeys ORDER BY created_at"
        ).fetchall()]


def delete_passkey(credential_id: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM passkeys WHERE credential_id = ?", (credential_id,))


def registration_options() -> dict[str, Any]:
    existing = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(p["credential_id"])) for p in list_passkeys()]
    opts = generate_registration_options(
        rp_id=settings.rp_id,
        rp_name="Sillon",
        user_name="sillon",
        user_display_name="Ma collection de vinyles",
        user_id=_user_id(),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        exclude_credentials=existing,
    )
    return {"challenge_id": _put_challenge(opts.challenge), "options": json.loads(options_to_json(opts))}


def register(challenge_id: str, credential: dict[str, Any], name: str) -> None:
    challenge = _pop_challenge(challenge_id)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.rp_id,
            expected_origin=settings.origins,
        )
    except Exception as exc:
        raise HTTPException(400, f"Passkey refusée : {exc}") from exc
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO passkeys(credential_id, public_key, sign_count, name, created_at) VALUES(?, ?, ?, ?, ?)",
            (bytes_to_base64url(verified.credential_id), verified.credential_public_key,
             verified.sign_count, (name or "Passkey")[:60], db.now_iso()),
        )


def authentication_options() -> dict[str, Any]:
    opts = generate_authentication_options(
        rp_id=settings.rp_id,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    return {"challenge_id": _put_challenge(opts.challenge), "options": json.loads(options_to_json(opts))}


def authenticate(challenge_id: str, credential: dict[str, Any]) -> None:
    challenge = _pop_challenge(challenge_id)
    cred_id = credential.get("id") or ""
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM passkeys WHERE credential_id = ?", (cred_id,)).fetchone()
    if not row:
        raise HTTPException(401, "Passkey inconnue sur ce serveur.")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.rp_id,
            expected_origin=settings.origins,
            credential_public_key=row["public_key"],
            credential_current_sign_count=row["sign_count"],
        )
    except Exception as exc:
        raise HTTPException(401, "Passkey refusée.") from exc
    with db.connect() as conn:
        conn.execute(
            "UPDATE passkeys SET sign_count = ?, last_used = ? WHERE credential_id = ?",
            (verified.new_sign_count, db.now_iso(), cred_id),
        )
