# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Passkeys (WebAuthn) as a second factor beside TOTP.

The ceremony challenge travels in a short-lived signed state token (``type``
``webauthn``) instead of a server-side store, so any worker can finish what
another started. The relying party is the site's own host unless
``WEBAUTHN_RP_ID`` / ``WEBAUTHN_ORIGINS`` say otherwise (proxies, desktop).
"""

from __future__ import annotations

import base64
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.core.jwt_keys import decode_jwt, encode_jwt
from app.modules.users import mfa as _mfa
from app.modules.users.models import User, UserWebAuthnCredential

STATE_MINUTES = 5
MAX_PASSKEYS = 10
RP_NAME = "OpenConstructionERP"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def relying_party(settings: Any, request: Request) -> tuple[str, list[str]]:
    """The RP id and the origins a ceremony may come from."""
    rp_id = (getattr(settings, "webauthn_rp_id", "") or "").strip().lower()
    configured = [
        o.strip().rstrip("/") for o in (getattr(settings, "webauthn_origins", "") or "").split(",") if o.strip()
    ]
    if not rp_id:
        rp_id = (request.url.hostname or "").lower()
    if configured:
        return rp_id, configured
    origin = (request.headers.get("origin") or "").rstrip("/")
    host = (urlparse(origin).hostname or "").lower()
    if origin and (host == rp_id or host.endswith("." + rp_id)):
        return rp_id, [origin]
    return rp_id, [f"{request.url.scheme}://{request.url.netloc}"]


def _bad(code: str, message: str, http: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=http, detail={"code": code, "message": message})


def _state(user: User, settings: Any, *, purpose: str, challenge: bytes, rp_id: str) -> str:
    now = datetime.now(UTC)
    return encode_jwt(
        {
            "iss": "openconstructionerp",
            "sub": str(user.id),
            "iat": now,
            "exp": now + timedelta(minutes=STATE_MINUTES),
            "type": "webauthn",
            "purpose": purpose,
            "ch": _b64(challenge),
            "rp": rp_id,
            "jti": uuid.uuid4().hex,
        },
        settings,
    )


def _read_state(token: str, settings: Any, *, user: User, purpose: str, rp_id: str) -> bytes:
    try:
        payload = decode_jwt(token, settings)
    except Exception as exc:  # noqa: BLE001
        raise _bad("auth.passkey_state_invalid", "The passkey request expired. Try again.") from exc
    if (
        payload.get("type") != "webauthn"
        or payload.get("purpose") != purpose
        or payload.get("sub") != str(user.id)
        or payload.get("rp") != rp_id
    ):
        raise _bad("auth.passkey_state_invalid", "The passkey request expired. Try again.")
    return _unb64(payload["ch"])


async def list_passkeys(session: AsyncSession, user_id: uuid.UUID) -> list[UserWebAuthnCredential]:
    stmt = select(UserWebAuthnCredential).where(UserWebAuthnCredential.user_id == user_id)
    return list((await session.execute(stmt.order_by(UserWebAuthnCredential.created_at))).scalars().all())


async def passkey_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    stmt = select(func.count()).select_from(UserWebAuthnCredential).where(UserWebAuthnCredential.user_id == user_id)
    return int((await session.execute(stmt)).scalar_one())


def _descriptors(creds: list[UserWebAuthnCredential]) -> list[PublicKeyCredentialDescriptor]:
    return [PublicKeyCredentialDescriptor(id=_unb64(c.credential_id)) for c in creds]


async def registration_options(session: AsyncSession, settings: Any, request: Request, user: User) -> dict[str, Any]:
    rp_id, _origins = relying_party(settings, request)
    existing = await list_passkeys(session, user.id)
    if len(existing) >= MAX_PASSKEYS:
        raise _bad("auth.passkey_limit", "Remove a passkey before adding another.", status.HTTP_409_CONFLICT)
    challenge = secrets.token_bytes(32)
    opts = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_id=user.id.bytes,
        user_name=user.email,
        user_display_name=user.full_name or user.email,
        challenge=challenge,
        exclude_credentials=_descriptors(existing),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    return {
        "options": json.loads(options_to_json(opts)),
        "state": _state(user, settings, purpose="register", challenge=challenge, rp_id=rp_id),
    }


async def register(
    session: AsyncSession,
    settings: Any,
    request: Request,
    user: User,
    *,
    state: str,
    credential: dict[str, Any],
    name: str,
) -> list[str] | None:
    """Store a verified passkey. Returns fresh recovery codes when it is the account's first factor."""
    rp_id, origins = relying_party(settings, request)
    challenge = _read_state(state, settings, user=user, purpose="register", rp_id=rp_id)
    try:
        verified = verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origins
        )
    except Exception as exc:  # noqa: BLE001 - the library raises several types for one outcome
        raise _bad("auth.passkey_invalid", "The passkey could not be verified.") from exc
    cred_id = _b64(verified.credential_id)
    taken = await session.execute(
        select(UserWebAuthnCredential.id).where(UserWebAuthnCredential.credential_id == cred_id)
    )
    if taken.first() is not None:
        raise _bad("auth.passkey_exists", "This passkey is already registered.", status.HTTP_409_CONFLICT)
    row = await _mfa.get_or_create_mfa(session, user.id)
    first_factor = not _mfa.is_enabled(row) and await passkey_count(session, user.id) == 0
    transports = credential.get("response", {}).get("transports") or []
    session.add(
        UserWebAuthnCredential(
            user_id=user.id,
            credential_id=cred_id,
            public_key=_b64(verified.credential_public_key),
            sign_count=verified.sign_count,
            transports=[t for t in transports if isinstance(t, str)][:8],
            name=(name or "").strip()[:100] or "Passkey",
        )
    )
    codes = None
    if first_factor:
        codes = await _mfa.regenerate_recovery_codes(session, row)
    await session.flush()
    return codes


async def authentication_options(session: AsyncSession, settings: Any, request: Request, user: User) -> dict[str, Any]:
    rp_id, _origins = relying_party(settings, request)
    creds = await list_passkeys(session, user.id)
    if not creds:
        raise _bad("auth.passkey_none", "No passkey is registered for this account.", status.HTTP_409_CONFLICT)
    challenge = secrets.token_bytes(32)
    opts = generate_authentication_options(
        rp_id=rp_id,
        challenge=challenge,
        allow_credentials=_descriptors(creds),
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    return {
        "options": json.loads(options_to_json(opts)),
        "state": _state(user, settings, purpose="login", challenge=challenge, rp_id=rp_id),
    }


async def authenticate(
    session: AsyncSession,
    settings: Any,
    request: Request,
    user: User,
    *,
    state: str,
    credential: dict[str, Any],
) -> None:
    """Verify an assertion for ``user``; wrong ones count toward the same lockout as wrong codes."""
    row = await _mfa.get_or_create_mfa(session, user.id)
    _mfa.assert_not_locked(row)
    rp_id, origins = relying_party(settings, request)
    challenge = _read_state(state, settings, user=user, purpose="login", rp_id=rp_id)
    raw_id = str(credential.get("rawId") or credential.get("id") or "")
    stored = (
        await session.execute(
            select(UserWebAuthnCredential).where(
                UserWebAuthnCredential.user_id == user.id, UserWebAuthnCredential.credential_id == raw_id
            )
        )
    ).scalar_one_or_none()
    try:
        if stored is None:
            raise ValueError("unknown credential")
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origins,
            credential_public_key=_unb64(stored.public_key),
            credential_current_sign_count=stored.sign_count,
        )
    except Exception as exc:  # noqa: BLE001
        await _mfa.record_failure(session, row)
        await session.commit()
        raise _bad("auth.passkey_invalid", "The passkey could not be verified.", status.HTTP_401_UNAUTHORIZED) from exc
    stored.sign_count = verified.new_sign_count
    stored.last_used_at = datetime.now(UTC)
    row.failed_attempts = 0
    await session.flush()


async def delete_passkey(session: AsyncSession, user_id: uuid.UUID, passkey_id: uuid.UUID) -> None:
    stored = await session.get(UserWebAuthnCredential, passkey_id)
    if stored is None or stored.user_id != user_id:
        raise _bad("auth.passkey_not_found", "Passkey not found.", status.HTTP_404_NOT_FOUND)
    await session.delete(stored)
    await session.flush()
    row = await _mfa.get_mfa(session, user_id)
    if row is not None and not _mfa.is_enabled(row) and await passkey_count(session, user_id) == 0:
        await _mfa.disable(session, row)
