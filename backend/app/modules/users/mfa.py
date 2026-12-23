# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Second factor for password sign-in: TOTP (RFC 6238), recovery codes, lockout, policy.

Flow: a correct password for a user with TOTP on (or whose role must use it)
returns an ``MfaChallengeResponse`` holding a short-lived ``mfa`` token instead
of a token pair. ``POST /auth/mfa/verify`` exchanges that token plus a code for
the pair. ``app.dependencies`` accepts only ``type == "access"``, so the
challenge token opens nothing else. SSO, refresh and the desktop bootstrap do
not pass through here.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import struct
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.jwt_keys import decode_jwt, encode_jwt
from app.modules.users.models import User, UserMfa

logger = logging.getLogger(__name__)

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_WINDOW = 1  # one step either side for clock drift
RECOVERY_CODE_COUNT = 10
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
CHALLENGE_MINUTES = 5
SETUP_MINUTES = 15
ISSUER = "OpenConstructionERP"
POLICY_FILENAME = "mfa_policy.json"
KNOWN_ROLES = ("admin", "manager", "editor", "viewer")


# ── RFC 4226 / 6238 ────────────────────────────────────────────────────────


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret_b32: str) -> bytes:
    s = secret_b32.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key: bytes, counter: int, digits: int = TOTP_DIGITS, digest: str = "sha1") -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), digest).digest()
    offset = mac[-1] & 0x0F
    code = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code % 10**digits).zfill(digits)


def totp_step(at: float | None = None) -> int:
    return int((time.time() if at is None else at) // TOTP_PERIOD)


def totp_match(secret_b32: str, code: str, *, at: float | None = None, after_step: int = 0) -> int | None:
    """The time step ``code`` belongs to, or None. Steps at or before ``after_step`` are refused (replay)."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    key = _key(secret_b32)
    now = totp_step(at)
    for step in range(now - TOTP_WINDOW, now + TOTP_WINDOW + 1):
        if step > after_step and hmac.compare_digest(hotp(key, step), code):
            return step
    return None


def provisioning_uri(secret_b32: str, account: str) -> str:
    label = quote(f"{ISSUER}:{account}")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(ISSUER)}&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"
    )


# ── Recovery codes ──────────────────────────────────────────────────────────


def _norm_recovery(code: str) -> str:
    return "".join(ch for ch in (code or "").lower() if ch.isalnum())


def _hash_recovery(code: str) -> str:
    return hashlib.sha256(_norm_recovery(code).encode("ascii")).hexdigest()


def new_recovery_codes() -> tuple[list[str], list[str]]:
    """Plain codes (shown once) and their hashes (stored). 50 bits each, xxxxx-xxxxx."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    plain = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(alphabet) for _ in range(10))
        plain.append(f"{raw[:5]}-{raw[5:]}")
    return plain, [_hash_recovery(c) for c in plain]


# ── Policy ──────────────────────────────────────────────────────────────────


def _policy_path(data_dir: Path | None = None) -> Path:
    from app.core.demo_seed import resolve_data_dir

    return (Path(data_dir) if data_dir is not None else resolve_data_dir()) / POLICY_FILENAME


def required_roles(settings: Any, data_dir: Path | None = None) -> frozenset[str]:
    """Roles that must use a second factor: the admin's saved choice, else the setting."""
    try:
        data = json.loads(_policy_path(data_dir).read_text(encoding="utf-8"))
        roles = data.get("required_roles") if isinstance(data, dict) else None
        if isinstance(roles, list):
            return frozenset(r for r in roles if r in KNOWN_ROLES)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        # Fail closed: an unreadable policy file must not switch MFA off for admins.
        logger.warning("Unreadable %s, requiring MFA for admin only", POLICY_FILENAME)
        return frozenset({"admin"})
    raw = getattr(settings, "mfa_required_roles", "") or ""
    return frozenset(r.strip().lower() for r in raw.split(",") if r.strip().lower() in KNOWN_ROLES)


def save_required_roles(roles: list[str], data_dir: Path | None = None) -> frozenset[str]:
    clean = sorted({r for r in roles if r in KNOWN_ROLES})
    path = _policy_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"required_roles": clean}), encoding="utf-8")
    tmp.replace(path)
    return frozenset(clean)


def password_tag(user: User) -> str:
    """Ties a short-lived token to the password: a reset or change invalidates it."""
    return hashlib.sha256(user.hashed_password.encode()).hexdigest()[:16]


# ── Challenge token ─────────────────────────────────────────────────────────


def create_challenge_token(user: User, settings: Any, *, purpose: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": "openconstructionerp",
        "sub": str(user.id),
        "iat": now,
        "exp": now + timedelta(minutes=CHALLENGE_MINUTES),
        "type": "mfa",
        "purpose": purpose,  # "verify" or "enrol"
        "jti": uuid.uuid4().hex,
        "pwd": password_tag(user),
    }
    return encode_jwt(payload, settings)


def _invalid_challenge() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "auth.mfa_challenge_invalid", "message": "Sign-in step expired. Sign in again."},
    )


async def user_from_challenge(session: AsyncSession, token: str, settings: Any, *, purpose: str) -> User:
    try:
        payload = decode_jwt(token, settings)
    except Exception as exc:  # noqa: BLE001 - any decode failure is the same 401
        raise _invalid_challenge() from exc
    if payload.get("type") != "mfa" or payload.get("purpose") != purpose:
        raise _invalid_challenge()
    try:
        user = await session.get(User, uuid.UUID(str(payload.get("sub"))))
    except (ValueError, TypeError) as exc:
        raise _invalid_challenge() from exc
    if user is None or not user.is_active:
        raise _invalid_challenge()
    if payload.get("pwd") != password_tag(user):
        raise _invalid_challenge()
    return user


# ── Store ───────────────────────────────────────────────────────────────────


async def get_mfa(session: AsyncSession, user_id: uuid.UUID) -> UserMfa | None:
    return (await session.execute(select(UserMfa).where(UserMfa.user_id == user_id))).scalar_one_or_none()


async def get_or_create_mfa(session: AsyncSession, user_id: uuid.UUID) -> UserMfa:
    row = await get_mfa(session, user_id)
    if row is None:
        row = UserMfa(user_id=user_id, totp_enabled=False, totp_last_step=0, recovery_code_hashes=[], failed_attempts=0)
        session.add(row)
        await session.flush()
    return row


async def lock_mfa(session: AsyncSession, user_id: uuid.UUID) -> UserMfa:
    """The user's row, created if missing and locked until commit: one factor check or change at a time."""
    if await get_mfa(session, user_id) is None:
        try:
            async with session.begin_nested():
                await get_or_create_mfa(session, user_id)
        except IntegrityError:
            logger.debug("MFA row for user %s was created by a parallel request", user_id)
    stmt = select(UserMfa).where(UserMfa.user_id == user_id).with_for_update()
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one()


def is_enabled(row: UserMfa | None) -> bool:
    return bool(row and row.totp_enabled and row.totp_secret)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def assert_not_locked(row: UserMfa) -> None:
    until = _aware(row.locked_until)
    if until is not None and until > datetime.now(UTC):
        retry = max(1, int((until - datetime.now(UTC)).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "auth.mfa_locked", "message": "Too many wrong codes. Try again later."},
            headers={"Retry-After": str(retry)},
        )


async def record_failure(session: AsyncSession, row: UserMfa) -> None:
    row.failed_attempts = (row.failed_attempts or 0) + 1
    if row.failed_attempts >= MAX_FAILED_ATTEMPTS:
        row.locked_until = datetime.now(UTC) + timedelta(minutes=LOCKOUT_MINUTES)
        row.failed_attempts = 0
        logger.warning("MFA locked for user %s after %d wrong codes", row.user_id, MAX_FAILED_ATTEMPTS)
    await session.flush()


def _wrong_code() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "auth.mfa_code_invalid", "message": "The code is not valid."},
    )


async def check_code(session: AsyncSession, row: UserMfa, code: str, *, allow_recovery: bool = True) -> str:
    """Accept a TOTP or (once) a recovery code; count and lock on failure. Returns the method used."""
    assert_not_locked(row)
    secret = decrypt_secret(row.totp_secret) if row.totp_secret else None
    step = totp_match(secret, code, after_step=row.totp_last_step or 0) if secret else None
    if step is not None:
        row.totp_last_step = step
        row.failed_attempts = 0
        await session.flush()
        return "totp"
    if allow_recovery:
        digest = _hash_recovery(code)
        hashes = list(row.recovery_code_hashes or [])
        match = next((h for h in hashes if hmac.compare_digest(h, digest)), None)
        if match is not None and _norm_recovery(code):
            hashes.remove(match)
            row.recovery_code_hashes = hashes
            row.failed_attempts = 0
            await session.flush()
            return "recovery"
    await record_failure(session, row)
    # The flush above must survive the 401 the caller raises next.
    await session.commit()
    raise _wrong_code()


def _pending_value(secret: str, user: User) -> str | None:
    expires = int(time.time()) + SETUP_MINUTES * 60
    return encrypt_secret(f"{expires}:{password_tag(user)}:{secret}")


def _pending_secret(stored: str | None, user: User) -> str | None:
    """The secret of an open setup. A bare secret, stored before starting one took the password, does not count."""
    parts = (decrypt_secret(stored) or "").split(":")
    if len(parts) != 3 or not parts[0].isdigit() or int(parts[0]) < time.time() or parts[1] != password_tag(user):
        return None
    return parts[2]


async def begin_totp_setup(session: AsyncSession, user: User) -> dict[str, str]:
    row = await get_or_create_mfa(session, user.id)
    secret = new_secret()
    row.totp_pending_secret = _pending_value(secret, user)
    await session.flush()
    return {"secret": secret, "otpauth_uri": provisioning_uri(secret, user.email)}


async def confirm_totp_setup(session: AsyncSession, user: User, code: str, *, keep_recovery: bool = False) -> list[str]:
    """Turn TOTP on once ``code`` proves the app holds the pending secret.

    Returns fresh recovery codes, or none when ``keep_recovery`` and the account still has unused ones.
    """
    row = await lock_mfa(session, user.id)
    assert_not_locked(row)
    pending = _pending_secret(row.totp_pending_secret, user)
    if not pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "auth.mfa_setup_not_started", "message": "Start the authenticator setup first."},
        )
    step = totp_match(pending, code)
    if step is None:
        await record_failure(session, row)
        await session.commit()
        raise _wrong_code()
    row.totp_secret = encrypt_secret(pending)
    row.totp_pending_secret = None
    row.totp_enabled = True
    row.totp_last_step = step
    row.failed_attempts = 0
    if keep_recovery and row.recovery_code_hashes:
        await session.flush()
        return []
    return await regenerate_recovery_codes(session, row)


async def disable(session: AsyncSession, row: UserMfa, *, keep_recovery: bool = False) -> None:
    """Turn TOTP off; recovery codes stay only while another factor (a passkey) remains."""
    row.totp_enabled = False
    row.totp_secret = None
    row.totp_pending_secret = None
    if not keep_recovery:
        row.recovery_code_hashes = []
    row.totp_last_step = 0
    row.failed_attempts = 0
    row.locked_until = None
    await session.flush()


async def regenerate_recovery_codes(session: AsyncSession, row: UserMfa) -> list[str]:
    plain, hashes = new_recovery_codes()
    row.recovery_code_hashes = hashes
    await session.flush()
    return plain
