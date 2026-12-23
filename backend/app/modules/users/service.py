# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠User service - business logic for authentication and user management.

Stateless service layer. Handles:
- User registration & login (JWT)
- Password hashing & verification
- Token generation (access + refresh)
- API key management
- Role & permission resolution
"""

import asyncio  # noqa: F401 - reload trigger
import hashlib
import logging
import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.demo_accounts import DEMO_ACCOUNT_EMAILS
from app.core.email import get_email_service
from app.core.events import event_bus
from app.core.jwt_keys import decode_jwt, encode_jwt

_logger_ev = __import__("logging").getLogger(__name__ + ".events")


async def _safe_publish(name: str, data: dict, source_module: str = "") -> None:
    try:
        event_bus.publish_detached(name, data, source_module=source_module)
    except Exception:
        _logger_ev.debug("Event publish skipped: %s", name)


from app.modules.users import validators as key_rules
from app.modules.users.models import APIKey, User, UserSession
from app.modules.users.repository import (
    LOCAL_DESKTOP_OWNER_EMAIL,
    APIKeyRepository,
    UserRepository,
)
from app.modules.users.schemas import (
    AdminUserCreate,
    APIKeyCreate,
    APIKeyCreatedResponse,
    ChangePasswordRequest,
    DeleteAccountRequest,
    FirstRunResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    MfaChallengeResponse,
    MfaEnrolCompleteResponse,
    ResetPasswordRequest,
    ResetPasswordResponse,
    TokenResponse,
    UserCreate,
    UserPreferencesUpdate,
)
from app.modules.users.sso_enforce import assert_password_allowed

logger = logging.getLogger(__name__)


# ── Password utilities ─────────────────────────────────────────────────────


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a bcrypt hash."""
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def _is_usable_password_hash(hashed: str | None) -> bool:
    """True when ``hashed`` looks like a real bcrypt hash we can verify against.

    SSO / passwordless rows may carry an empty or sentinel value rather than a
    bcrypt digest. ``erase_account`` uses this to decide whether to require the
    current password or the typed confirmation phrase.
    """
    return bool(hashed) and (hashed.startswith("$2a$") or hashed.startswith("$2b$") or hashed.startswith("$2y$"))


# ── Token utilities ────────────────────────────────────────────────────────


def _new_jti() -> str:
    """A unique identifier for one issued token (RFC 7519 section 4.1.7).

    Every token we mint gets one. Nothing reads it yet, and no decode path
    requires it, so this is additive: tokens issued before it existed carry no
    ``jti`` and still validate exactly as they did.

    It is here because without it an issued token has no identity at all, so
    there is nothing a revocation list could name. Revoking a single session is
    not merely unimplemented today, it is inexpressible; the only lever is
    rotating the signing secret, which ends every session at once. Handing each
    token a name is the part of that fix which costs nothing and breaks
    nothing. One helper rather than three call-site expressions, so the three
    creators cannot drift apart later.
    """
    return uuid.uuid4().hex


def create_access_token(
    user: User,
    settings: Settings,
    extra_claims: dict | None = None,
    *,
    sid: str | None = None,
) -> str:
    """Create a JWT access token for a user.

    ``sid`` names the session this token belongs to, and a token that carries
    one can be revoked on its own. It is optional here on purpose, which is
    worth spelling out because the neighbouring ``issued_at`` argument in
    ``app.dependencies`` is deliberately the opposite. There the callers are
    doors, four of them, and a door that has not decided must fail to start.
    Here most callers are unit tests of this encoder that legitimately mint a
    bare token, and a token without a ``sid`` has to keep validating anyway -
    every session issued before the claim existed carries none. Requiring it
    would therefore buy nothing at the doors and cost twenty-three mechanical
    edits in tests that are not doors.

    What actually stops a session-less pair reaching a user is not this
    signature but :meth:`UserService._issue_token_pair`, the one place in the
    service that mints a pair, together with the test that walks every
    endpoint returning ``TokenResponse`` and resolves the ``sid`` it hands
    back. A signature can only be checked where somebody remembered to look;
    that test fails on any new endpoint that forgets.

    The token deliberately carries only identity claims (``sub``, ``email``,
    ``role``) - NOT the resolved permission list. Permissions are re-hydrated
    from the DB role on every request in ``get_current_user_payload`` (and the
    frontend reads them from ``GET /users/me``), so embedding them here was
    pure dead weight: for an admin it added ~12 KB, pushing the ``Authorization``
    header past the 16 KB limit of Node/Vite dev proxies and yielding HTTP 431
    ("Request Header Fields Too Large") on every authenticated call. See the
    re-hydration note in ``app/dependencies.py``.
    """
    now = datetime.now(UTC)
    payload = {
        "iss": "openconstructionerp",  # RFC 7519 issuer claim
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
        "type": "access",
        "jti": _new_jti(),
    }
    if sid:
        payload["sid"] = sid
    if extra_claims:
        payload.update(extra_claims)
    return encode_jwt(payload, settings)


def create_refresh_token(user: User, settings: Settings, *, sid: str | None = None) -> str:
    """Create a JWT refresh token for a user.

    Carries the same ``sid`` as the access token minted beside it, so revoking
    the session refuses both. See :func:`create_access_token` for why the
    argument is optional.
    """
    now = datetime.now(UTC)
    payload = {
        "iss": "openconstructionerp",
        "sub": str(user.id),
        "iat": now,
        "exp": now + timedelta(days=settings.jwt_refresh_expire_days),
        "type": "refresh",
        "jti": _new_jti(),
    }
    if sid:
        payload["sid"] = sid
    return encode_jwt(payload, settings)


# Password-reset token lifetime. Single source of truth: the token's actual
# expiry AND the "expires in N minutes" line in the reset email both read this,
# so they can never drift (the email used to advertise jwt_expire_minutes - 60 -
# while the token really expired in 15, so users got "link expired" early).
RESET_TOKEN_LIFETIME_MINUTES = 15


def create_reset_token(user: User, settings: Settings) -> str:
    """Create a JWT password-reset token (see RESET_TOKEN_LIFETIME_MINUTES)."""
    now = datetime.now(UTC)
    payload = {
        "iss": "openconstructionerp",
        "sub": str(user.id),
        "email": user.email,
        "iat": now,
        "exp": now + timedelta(minutes=RESET_TOKEN_LIFETIME_MINUTES),
        "type": "reset",
        "jti": _new_jti(),
    }
    return encode_jwt(payload, settings)


async def _reset_wording(locale: str | None) -> dict[str, str] | None:
    """The firm's published reset email wording, or ``None`` for the built-in mail. Never raises."""
    try:
        from app.database import async_session_factory
        from app.modules.doc_templates.kinds import PASSWORD_RESET_KEY
        from app.modules.doc_templates.service import resolved_email_blocks

        async with async_session_factory() as session:
            return await resolved_email_blocks(session, PASSWORD_RESET_KEY, locale)
    except Exception:  # noqa: BLE001 - the reset mail goes out with built-in wording
        logger.debug("password reset wording unavailable", exc_info=True)
        return None


#: How long a sign-up confirmation link stays valid. Long enough to survive a
#: weekend, since an administrator may be the one passing it on.
VERIFY_TOKEN_LIFETIME_HOURS = 72


def create_verify_token(user: User, settings: Settings) -> str:
    """Create a JWT that activates a self-registered account in ``email-verify`` mode."""
    now = datetime.now(UTC)
    payload = {
        "iss": "openconstructionerp",
        "sub": str(user.id),
        "email": user.email,
        "iat": now,
        "exp": now + timedelta(hours=VERIFY_TOKEN_LIFETIME_HOURS),
        "type": "verify_email",
        "jti": _new_jti(),
    }
    return encode_jwt(payload, settings)


async def _send_verification_email(to: str, verify_url: str, recipient_name: str) -> None:
    """Deliver a sign-up confirmation; never raises, the account is created either way."""
    from app.core.email import EmailMessage, template_email_verification

    subject, html = template_email_verification(recipient_name, verify_url, VERIFY_TOKEN_LIFETIME_HOURS)
    try:
        result = await get_email_service().send(
            EmailMessage(to=to, subject=subject, html_body=html, tags=["verify_email"]),
        )
    except Exception:
        logger.exception("Sign-up confirmation email to %s failed", to)
        return
    if not result.ok:
        logger.warning(
            "Sign-up confirmation email to %s was not delivered (%s); an administrator can copy the "
            "confirmation link from the Users page",
            to,
            result.reason,
        )


def _mail_configured(settings: Any) -> bool:
    """Whether the server can really deliver mail (server-wide, same for every address)."""
    from app.core.email.service import email_delivery_enabled

    try:
        return email_delivery_enabled(settings)
    except AttributeError:
        return True


async def _send_reset_email(
    to: str, reset_url: str, recipient_name: str, log_url: bool, locale: str | None = None
) -> None:
    """Deliver a password-reset email; never raises.

    Runs inline or as a background task after the response. Either way the
    answer to the caller must not depend on whether delivery worked, so SMTP
    failures are logged, not raised.
    """
    try:
        result = await get_email_service().send_password_reset(
            to=to,
            reset_url=reset_url,
            recipient_name=recipient_name,
            token_lifetime_minutes=RESET_TOKEN_LIFETIME_MINUTES,
            wording=await _reset_wording(locale),
        )
    except Exception:
        logger.exception("Password reset email to %s failed", to)
        return
    if not result.ok and log_url:
        # Dev-only fallback so developers without SMTP can still complete
        # the reset flow from logs.
        logger.debug("Reset URL for %s (dev-only log): %s", to, reset_url)


# ── API Key utilities ──────────────────────────────────────────────────────


def generate_api_key() -> tuple[str, str, str]:
    """Generate an API key.

    Returns:
        (full_key, key_hash, key_prefix)
    """
    raw = secrets.token_urlsafe(32)
    full_key = f"oe_{raw}"
    key_hash = hashlib.sha256(full_key.encode()).hexdigest()
    key_prefix = full_key[:12]
    return full_key, key_hash, key_prefix


# ── Service class ──────────────────────────────────────────────────────────


# Whitelist of seeded demo accounts, taken from the one module that names
# them. The literals used to be repeated here, in
# ``backend/app/modules/users/router.py`` and in
# ``backend/app/modules/admin/service.py``, each with a comment asking the
# reader to keep the copies in step. The name stays because
# ``test_demo_login_endpoint.py::test_whitelist_matches_seeder_spec`` imports
# it and asserts both this set and the router's equal the literals it parses
# out of ``backend/app/main.py:_seed_demo_account``; that test still runs and
# still covers the seeder, which is the one copy this import cannot remove.
_DEMO_EMAIL_WHITELIST: frozenset[str] = DEMO_ACCOUNT_EMAILS


class UserService:
    """Business logic for user operations."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.user_repo = UserRepository(session)
        self.api_key_repo = APIKeyRepository(session)

    # ── Sessions ───────────────────────────────────────────────────────

    async def _issue_token_pair(self, user: User, *, sid: str | None = None) -> TokenResponse:
        """Mint an access/refresh pair belonging to one revocable session.

        The single place in this service that mints a pair. Every endpoint
        that hands tokens to a caller goes through here, so a session row and
        the tokens naming it are created together and cannot come apart. That
        matters more than it looks: a pair issued without its row is a session
        nobody can ever revoke, and it is invisible, because such a token
        works perfectly.

        Passing ``sid`` rotates an existing session instead of opening a new
        one. That is what refresh does, and it is why refreshing does not
        multiply rows or escape a revocation: the new pair carries the same
        name as the old, so the row that refuses one refuses the other.
        """
        sid = await self._open_session(user) if sid is None else await self._extend_session(sid, user)
        return TokenResponse(
            access_token=create_access_token(user, self.settings, sid=sid),
            refresh_token=create_refresh_token(user, self.settings, sid=sid),
            expires_in=self.settings.jwt_expire_minutes * 60,
        )

    async def _open_session(self, user: User) -> str:
        """Record a new session and return the ``sid`` its tokens will carry.

        Flushed rather than left pending so the insert is ordered before the
        tokens exist. If the row cannot be written this raises, and the caller
        never receives a pair: refusing a login is recoverable, whereas
        handing back a credential no future revocation can name is not, and it
        would be the one way a live token could exist with no row behind it
        that is nobody's fault downstream.
        """
        # uuid4 for the same reason ``jti`` uses it: unguessable, and unique
        # without asking the database for a number.
        sid = uuid.uuid4().hex
        self.session.add(
            UserSession(
                sid=sid,
                user_id=user.id,
                # The refresh horizon, matching the refresh token minted with
                # it. Also the pruning boundary, so it must never be shorter
                # than the credential that points at it.
                expires_at=datetime.now(UTC) + timedelta(days=self.settings.jwt_refresh_expire_days),
                last_used_at=datetime.now(UTC),
            )
        )
        await self.session.flush()
        return sid

    async def _extend_session(self, sid: str, user: User) -> str:
        """Push a rotated session's horizon out, and adopt an orphan if need be.

        Returns the ``sid`` the new pair should carry, which is the one passed
        in whenever the row is really there.

        Extending is not cosmetic. ``expires_at`` is what pruning is allowed
        to delete past, so leaving it at the original horizon would let a
        cleanup remove the row while a refresh token minted moments ago still
        names it. The session would then be unrevocable rather than merely
        forgotten.

        The zero-rows branch is the one worth reading. A token can name a
        session that has no row - that is the restore-from-backup case
        ``reject_revoked_session`` deliberately lets through - and without
        this branch the update would quietly change nothing, the new pair
        would carry the same orphan name, and every refresh after it would do
        the same. The session would be non-revocable forever, which is a
        worse position than the one fail-open was chosen to avoid. Opening a
        fresh session instead makes the choice self-healing: after a restore,
        every live user becomes revocable again at their next refresh rather
        than never.

        Scoped by ``user_id`` as well as ``sid`` so a session name can only
        ever extend its own owner's session.
        """
        now = datetime.now(UTC)
        result = await self.session.execute(
            update(UserSession)
            .where(UserSession.sid == sid, UserSession.user_id == user.id)
            .values(
                last_used_at=now,
                expires_at=now + timedelta(days=self.settings.jwt_refresh_expire_days),
            )
        )
        if result.rowcount == 0:
            return await self._open_session(user)
        return sid

    async def list_sessions(self, user_id: uuid.UUID) -> list[UserSession]:
        """This user's sessions that have not expired, newest first.

        Revoked ones are included: a person who has just ended a session
        should see that it ended rather than watch it vanish and wonder
        whether the click worked.
        """
        stmt = (
            select(UserSession)
            .where(UserSession.user_id == user_id, UserSession.expires_at > datetime.now(UTC))
            .order_by(UserSession.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def revoke_session(self, user_id: uuid.UUID, sid: str) -> None:
        """End one session, leaving every other session of this user alive.

        Scoped by ``user_id`` as well as ``sid``, so possessing somebody
        else's session name is not enough to end their session. The caller's
        identity comes from their own verified token, never from the request
        body.

        Sets ``revoked_at`` rather than deleting the row, because a missing
        row is honoured; deleting would undo the revocation. Idempotent: the
        timestamp is only written once, so revoking twice does not move the
        moment the session actually ended.
        """
        result = await self.session.execute(
            update(UserSession)
            .where(
                UserSession.sid == sid,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )
        if result.rowcount == 0:
            # Either no such session, or it belongs to somebody else, or it
            # was already revoked. The three are not distinguished in the
            # response on purpose: telling a caller that a sid they guessed
            # exists but is not theirs answers a question they should not be
            # able to ask.
            exists = await self.session.execute(
                select(UserSession.id).where(UserSession.sid == sid, UserSession.user_id == user_id)
            )
            if exists.scalar_one_or_none() is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Session not found",
                )

    # ── Registration ───────────────────────────────────────────────────

    async def registration_status(self) -> dict[str, object]:
        """Whether the public sign-up form would accept a new account right now.

        Mirrors the policy in :meth:`register`: ``closed`` refuses everyone except
        the very first real user of a fresh install, who must be able to get in.
        """
        from app.config import effective_registration_mode
        from app.config import get_settings as _get_settings

        mode = effective_registration_mode(_get_settings())
        if mode != "closed":
            return {"mode": mode, "open": True}
        bootstrap = not await self.user_repo.has_admin() and not await self.user_repo.has_real_user()
        return {"mode": mode, "open": bootstrap}

    async def register(
        self,
        data: UserCreate,
        *,
        client_ip: str = "",
        user_agent: str = "",
        referrer: str = "",
    ) -> User:
        """Register a new user.

        Raises HTTPException 409 if email already taken.
        First user automatically gets admin role.
        """
        # Resolve registration policy. Re-read settings each call so a
        # test (or runtime config reload) can switch modes without restart.
        from app.config import effective_registration_mode
        from app.config import get_settings as _get_settings

        _s = _get_settings()
        assert_password_allowed(_s, str(data.email))
        mode = effective_registration_mode(_s)

        # "First real user becomes admin" bootstrap, only on a genuinely fresh
        # install: no real user row at all (active or not) and no real active
        # admin. Seeded demo accounts and the desktop owner are not real users,
        # so a demo-seeded install still bootstraps; the admin check keeps a
        # desktop owner (an admin) from being joined by a second one. Asking
        # only "is there an admin?" made any install without one - operator
        # never registered, last admin deactivated - hand admin to whoever
        # reached the public form first.
        admin_exists = await self.user_repo.has_admin()
        bootstrap = not admin_exists and not await self.user_repo.has_real_user()
        if not admin_exists and not bootstrap:
            logger.warning(
                "Registration on an install with no active administrator: the new account "
                "gets the default role, not admin. Promote an existing user with "
                "'openconstructionerp promote-admin <email>' (or 'python -m app.cli "
                "promote-admin <email>'), or in SQL: UPDATE oe_users_user SET role = 'admin', "
                "is_active = true WHERE email = '<email>';"
            )

        # ``closed`` mode rejects every self-registration. The bootstrap
        # path is still allowed: an admin must be reachable on a fresh
        # install or the operator has no way in. Once any real user exists,
        # closed truly closes the door.
        if mode == "closed" and not bootstrap:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Self-registration is disabled. Contact an administrator.",
            )

        if await self.user_repo.email_exists(data.email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )

        # First user becomes admin (bootstrap path); subsequent self-registered
        # users default to `viewer` - a near-zero-privilege role. Historically
        # this defaulted to `editor`, which granted 119 permissions including
        # `costs.create`, `boq.delete`, `schedule.delete` to anyone who could
        # hit the public registration endpoint (BUG-327/386). Admins must
        # explicitly promote via PATCH /{user_id}.
        #
        # If the tenant wants open self-onboarding to continue creating
        # editors (e.g. internal-only deployment behind a VPN), they can
        # override this via the ``OE_DEFAULT_REGISTRATION_ROLE`` env var.
        default_role = getattr(_s, "default_registration_role", "viewer") or "viewer"
        if default_role not in {"viewer", "editor", "manager"}:
            # Admin is intentionally excluded - nobody should self-register
            # as admin no matter what config says.
            default_role = "viewer"

        if bootstrap:
            # Bootstrap path - always active so the operator can actually
            # log in to a fresh install in admin-approve mode.
            role = "admin"
            is_active = True
        else:
            role = default_role
            # In gated modes the new account is dormant until an admin
            # flips it active. ``open`` keeps prior behaviour. ``login``
            # already returns the same 401 for inactive accounts as for
            # bad credentials, so no enumeration leak is added.
            is_active = mode == "open"

        # Build registration metadata from form fields + auto-collected data
        reg_meta: dict[str, object] = {}
        if data.company:
            reg_meta["company"] = data.company
        if data.job_title:
            reg_meta["job_title"] = data.job_title
        if data.how_found_us:
            reg_meta["how_found_us"] = data.how_found_us
        if client_ip:
            reg_meta["registration_ip"] = client_ip
        if user_agent:
            reg_meta["registration_user_agent"] = user_agent
        if referrer:
            reg_meta["registration_referrer"] = referrer

        metadata = {"registration": reg_meta} if reg_meta else {}

        user = User(
            email=data.email.lower(),
            hashed_password=hash_password(data.password),
            full_name=data.full_name,
            role=role,
            locale=data.locale,
            is_active=is_active,
            # The mapped attribute is metadata_ (column "metadata"); passing
            # metadata= here is silently swallowed by the declarative
            # constructor and the registration metadata never persisted.
            metadata_=metadata,
            provisioned_by="local",
        )
        user = await self.user_repo.create(user)

        await _safe_publish(
            "users.user.created",
            {
                "user_id": str(user.id),
                "email": user.email,
                "role": role,
                "is_active": is_active,
                "registration_mode": mode,
            },
            source_module="oe_users",
        )

        logger.info(
            "User registered: %s (role=%s, active=%s, mode=%s)",
            user.email,
            role,
            is_active,
            mode,
        )
        if mode == "email-verify" and not is_active:
            await _send_verification_email(
                user.email,
                self._verification_url(user),
                user.full_name or user.email.split("@", 1)[0],
            )
        return user

    def _verification_url(self, user: User) -> str:
        return (
            f"{self.settings.resolved_frontend_url}/auth/verify-email?token={create_verify_token(user, self.settings)}"
        )

    @staticmethod
    def _is_pending(user: User) -> bool:
        """A self-registered account that has never been active: the only kind a link may open."""
        return (
            not user.is_active
            and user.last_login_at is None
            and user.deleted_at is None
            and (user.provisioned_by or "local") == "local"
        )

    async def verification_link(self, user_id: uuid.UUID) -> dict[str, object]:
        """The confirmation link of a pending account, for an administrator to pass on.

        The way in when the confirmation mail never arrives (no SMTP, a spam
        filter, a typo in the provider settings). Raises 409 for an account
        that is not pending.
        """
        user = await self.get_user(user_id)
        if not self._is_pending(user):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This account is not waiting for confirmation.",
            )
        logger.info("Confirmation link issued by an administrator for %s", user.email)
        return {"url": self._verification_url(user), "expires_in_hours": VERIFY_TOKEN_LIFETIME_HOURS}

    async def verify_email(self, token: str) -> User:
        """Activate the pending account a confirmation link names.

        Following a link twice is harmless. A link never reactivates an account
        that has been in use and was switched off since.
        """
        from jwt import PyJWTError

        invalid = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired confirmation link")
        try:
            payload = decode_jwt(token, self.settings)
        except PyJWTError as exc:
            raise invalid from exc
        if payload.get("type") != "verify_email" or not payload.get("sub"):
            raise invalid
        try:
            user = await self.user_repo.get_by_id(uuid.UUID(str(payload["sub"])))
        except ValueError as exc:
            raise invalid from exc
        if user is None or str(payload.get("email", "")).lower() != user.email.lower():
            raise invalid
        if user.is_active:
            return user
        if not self._is_pending(user):
            raise invalid
        await self.user_repo.update_fields(user.id, is_active=True)
        await self.session.refresh(user)
        await _safe_publish(
            "users.user.email_verified",
            {"user_id": str(user.id), "email": user.email},
            source_module="oe_users",
        )
        logger.info("Account confirmed by email link: %s", user.email)
        return user

    # ── Admin: create user (BUG-USERS-CREATE) ──────────────────────────

    async def admin_create(self, data: AdminUserCreate) -> User:
        """Admin-only: create a user with an arbitrary role / active state.

        Bypasses the public-registration policy (default-to-viewer, dormant
        in gated modes, first-real-user-becomes-admin). The router gates
        this behind ``RequirePermission("users.create")`` (admin only) and
        the ``AdminUserCreate`` schema rejects bogus roles / weak passwords
        before they reach this method.

        Raises:
            HTTPException 409 if the email is already registered.
        """
        if await self.user_repo.email_exists(data.email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )

        user = User(
            email=data.email.lower(),
            hashed_password=hash_password(data.password),
            full_name=data.full_name,
            role=data.role,
            locale=data.locale,
            is_active=data.is_active,
            # metadata_ is the mapped attribute; metadata= would be dropped.
            metadata_={"registration": {"created_by": "admin"}},
            provisioned_by="local",
        )
        user = await self.user_repo.create(user)

        await _safe_publish(
            "users.user.created",
            {
                "user_id": str(user.id),
                "email": user.email,
                "role": data.role,
                "is_active": data.is_active,
                "registration_mode": "admin_create",
            },
            source_module="oe_users",
        )

        logger.info(
            "Admin created user: %s (role=%s, active=%s)",
            user.email,
            data.role,
            data.is_active,
        )
        return user

    # ── Authentication ─────────────────────────────────────────────────

    async def login(self, data: LoginRequest) -> TokenResponse | MfaChallengeResponse:
        """Authenticate user and return JWT tokens.

        Raises HTTPException 401 on invalid credentials.

        Demo-account UX shortcut: if the email matches one of the seeded
        demo accounts and ``SEED_DEMO`` is enabled (default on community /
        self-host installs, disabled in production), we route through
        ``demo_login`` - which issues tokens without verifying the
        password. Why: BUG-D01 randomised demo passwords per install for
        security, but users who typed the documented ``DemoPass1234!``
        into the manual form got 401 "Invalid email or password" because
        the stored hash was now a ``secrets.token_urlsafe(16)`` instead.
        Keeping demo emails password-free in the manual path makes the
        documented credentials JustWork without reintroducing a
        hardcoded password into ``main.py`` (the source-grep test in
        ``test_demo_credentials.py`` stays green). Production installs
        set ``SEED_DEMO=false`` so this shortcut is dead code there.
        """
        email_norm = (data.email or "").strip().lower()
        # The password-free demo shortcut is a development/demo convenience
        # only. Refuse it outright in production even if SEED_DEMO was left
        # at its default, so a self-host install can never expose a
        # no-password login to a seeded manager/estimator account by simply
        # forgetting to set the env flag.
        from app.config import get_settings as _get_settings
        from app.core.demo_login import demo_login_enabled as _demo_login_enabled

        _demo_allowed = (
            not _get_settings().is_production
            and os.environ.get("SEED_DEMO", "true").lower() not in ("false", "0", "no")
            # An admin who switched the demo login off must not leave a
            # password-free back door open through the normal login form: fall
            # through to the real password-verify path instead of the shortcut.
            and _demo_login_enabled()
        )
        if email_norm in _DEMO_EMAIL_WHITELIST and _demo_allowed:
            return await self.demo_login(email_norm)

        user = await self.user_repo.get_by_email(data.email)
        assert_password_allowed(self.settings, email_norm, user)

        if user is None:
            # Dummy bcrypt check to prevent timing side-channel (user enumeration)
            # Without this, non-existent user returns ~0.2s, existing user ~0.5s (bcrypt)
            verify_password(data.password, "$2b$12$LJ3m4ys3Lz0Y0u9DuMmDCeDhR5x.V5fHn/G8s8GD3EO2M4QRWQ.IO")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if not verify_password(data.password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if not user.is_active:
            # Return same generic error as invalid credentials to avoid
            # revealing whether an account exists or its activation status
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        challenge = await self._mfa_challenge(user)
        if challenge is not None:
            return challenge
        return await self._finish_password_login(user)

    async def _mfa_challenge(self, user: User) -> MfaChallengeResponse | None:
        """A second-factor step for this password sign-in, or None when the password is enough."""
        from app.modules.users import mfa as _mfa
        from app.modules.users import webauthn as _wa

        row = await _mfa.get_mfa(self.session, user.id)
        totp_on = _mfa.is_enabled(row)
        passkeys = await _wa.passkey_count(self.session, user.id)
        if totp_on or passkeys:
            row = row or await _mfa.get_or_create_mfa(self.session, user.id)
            _mfa.assert_not_locked(row)
            step = "verify"
            methods = [
                *(["totp"] if totp_on else []),
                *(["webauthn"] if passkeys else []),
                *(["recovery"] if row.recovery_code_hashes else []),
            ]
        elif user.role in _mfa.required_roles(self.settings):
            # Enrol at sign-in rather than lock out: the password alone opens only the setup.
            step, methods = "enrol", ["totp"]
        else:
            return None
        return MfaChallengeResponse(
            mfa_token=_mfa.create_challenge_token(user, self.settings, purpose=step),
            step=step,
            methods=methods,
            expires_in=_mfa.CHALLENGE_MINUTES * 60,
        )

    async def verify_mfa_login(self, mfa_token: str, code: str) -> TokenResponse:
        """Second step of a password sign-in: a TOTP or recovery code for the challenge token."""
        from app.modules.users import mfa as _mfa
        from app.modules.users import webauthn as _wa

        user = await _mfa.user_from_challenge(self.session, mfa_token, self.settings, purpose="verify")
        row = await _mfa.lock_mfa(self.session, user.id)
        if not await _wa.has_factor(self.session, row, user.id):
            raise _mfa._invalid_challenge()  # noqa: SLF001
        method = await _mfa.check_code(self.session, row, code)
        await self._audit_mfa(user, "mfa_verified", {"method": method})
        return await self._finish_password_login(user)

    async def passkey_login_options(self, mfa_token: str, request: Any) -> dict[str, Any]:
        from app.modules.users import mfa as _mfa
        from app.modules.users import webauthn as _wa

        user = await _mfa.user_from_challenge(self.session, mfa_token, self.settings, purpose="verify")
        return await _wa.authentication_options(self.session, self.settings, request, user)

    async def verify_mfa_passkey(
        self, mfa_token: str, state: str, credential: dict[str, Any], request: Any
    ) -> TokenResponse:
        """Second step of a password sign-in with a passkey instead of a code."""
        from app.modules.users import mfa as _mfa
        from app.modules.users import webauthn as _wa

        user = await _mfa.user_from_challenge(self.session, mfa_token, self.settings, purpose="verify")
        await _wa.authenticate(self.session, self.settings, request, user, state=state, credential=credential)
        await self._audit_mfa(user, "mfa_verified", {"method": "webauthn"})
        return await self._finish_password_login(user)

    async def _enrolling_user(self, mfa_token: str) -> User:
        """The user of an enrol token; refused once the account has a factor, which the password alone cannot add to."""
        from app.modules.users import mfa as _mfa
        from app.modules.users import webauthn as _wa

        user = await _mfa.user_from_challenge(self.session, mfa_token, self.settings, purpose="enrol")
        if await _wa.has_factor(self.session, await _mfa.lock_mfa(self.session, user.id), user.id):
            raise _mfa._invalid_challenge()  # noqa: SLF001
        return user

    async def start_mfa_enrolment(self, mfa_token: str) -> dict[str, str]:
        from app.modules.users import mfa as _mfa

        user = await self._enrolling_user(mfa_token)
        return await _mfa.begin_totp_setup(self.session, user)

    async def complete_mfa_enrolment(self, mfa_token: str, code: str) -> MfaEnrolCompleteResponse:
        from app.modules.users import mfa as _mfa

        user = await self._enrolling_user(mfa_token)
        codes = await _mfa.confirm_totp_setup(self.session, user, code)
        await self._audit_mfa(user, "mfa_enabled", {"at": "login"})
        tokens = await self._finish_password_login(user)
        return MfaEnrolCompleteResponse(**tokens.model_dump(), recovery_codes=codes)

    async def _audit_mfa(self, user: User, action: str, after: dict[str, Any]) -> None:
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(user.id),
                entity_type="user",
                entity_id=str(user.id),
                action=action,
                module="users",
                after_state=after,
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for %s (non-fatal)", action)

    async def _finish_password_login(self, user: User) -> TokenResponse:
        """Everything a sign-in does once every factor is proven: last-login, session, audit, event."""
        # Eagerly read the fields the token and event below need, before the
        # last-login write
        user_id = user.id
        user_email = user.email
        user_role = user.role
        user_full_name = user.full_name
        prior_last_login = user.last_login_at

        # Throttle last_login_at writes - if the previous login was <60s ago
        # we skip the UPDATE. Avoids a race against the UserActivity INSERT
        # that the session-middleware fires on the same request (BUG-161),
        # and prevents burst-login from hammering the users table.
        #
        # SQLite strips the tzinfo on DateTime(timezone=True) columns so we
        # coerce both sides to naive UTC before subtracting - otherwise
        # Python raises ``can't subtract offset-naive and offset-aware``.
        now = datetime.now(UTC)
        skip_write = False
        if prior_last_login is not None:
            prior = prior_last_login
            if prior.tzinfo is None:
                prior = prior.replace(tzinfo=UTC)
            skip_write = (now - prior).total_seconds() < 60.0

        if not skip_write:
            # Bump last_login_at inside this request's own session so it commits
            # with the rest of the login, before the response. A detached task
            # here opened a SECOND database connection that wrote concurrently
            # with the user's next request; on SQLite (still the test and VPS
            # database) the second writer hit "database is locked", and on
            # PostgreSQL it was a stray connection that could outlive the
            # request. In-session it is one indexed primary-key UPDATE, so login
            # latency is unaffected on either backend.
            await self.session.execute(update(User).where(User.id == user_id).values(last_login_at=now))

        tokens = await self._issue_token_pair(user)

        # Audit trail - security-critical event: successful login.
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(user_id),
                entity_type="user",
                entity_id=str(user_id),
                action="login",
                module="users",
                after_state={"email": user_email, "role": user_role},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for login (non-fatal)")

        await _safe_publish(
            "users.user.logged_in",
            {"user_id": str(user.id)},
            source_module="oe_users",
        )

        return tokens

    async def demo_login(self, email: str, *, from_this_machine: bool = False) -> TokenResponse:
        """Issue tokens for a seeded demo account without a password check.

        Caller (router) is responsible for whitelisting the email to one of
        the seeded demo accounts and gating on ``SEED_DEMO``. This method
        only verifies the row exists and is active, then mints the same
        JWT pair as :meth:`login`. Bumps ``last_login_at`` with the same
        60-second throttle so heavy demo traffic doesn't hammer Postgres.

        Authoritative gate for the admin demo-login switch: this is the single
        sink both entry points funnel through (the ``/auth/demo-login`` endpoint
        and the password-free shortcut in :meth:`login`), so refusing here when
        an admin has turned the demo login off closes every path in one place.
        """
        from app.core.demo_login import demo_login_enabled as _demo_login_enabled

        if not _demo_login_enabled():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "The demo account login is currently switched off by the "
                    "administrator. Please sign in with your own account."
                ),
            )

        user = await self.user_repo.get_by_email(email)
        if user is None or not user.is_active:
            # The seeder must have failed (rare) or the row was manually
            # deleted. Surface a 404 so the operator knows to check the
            # startup log - distinct from a 401 so it's clear this isn't
            # a credential problem.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"Demo account {email!r} is not present on this server. "
                    f"Check the startup log for the seeder output, or set "
                    f"SEED_DEMO=true and restart."
                ),
            )

        if user.role == "admin" and not from_this_machine and await self.user_repo.has_admin():
            # A password-free admin session is for an install nobody has taken
            # over yet. Once a real administrator exists it would hand that
            # role to anyone who can reach the port. ``from_this_machine`` is
            # the desktop app's own window. See app.core.demo_admin.
            from app.core.demo_admin import DEMO_ADMIN_SUPERSEDED, DEMO_ADMIN_SUPERSEDED_MESSAGE

            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error": DEMO_ADMIN_SUPERSEDED, "message": DEMO_ADMIN_SUPERSEDED_MESSAGE},
            )

        user_id = user.id
        prior_last_login = user.last_login_at
        now = datetime.now(UTC)
        skip_write = False
        if prior_last_login is not None:
            prior = prior_last_login
            if prior.tzinfo is None:
                prior = prior.replace(tzinfo=UTC)
            skip_write = (now - prior).total_seconds() < 60.0
        # Bump last_login_at in this request's own session (same 60s throttle
        # as login()). The previous detached-task write opened a second
        # connection that raced the caller's next request and locked SQLite;
        # in-session it commits with the login and never contends.
        if not skip_write:
            await self.session.execute(update(User).where(User.id == user_id).values(last_login_at=now))

        tokens = await self._issue_token_pair(user)

        await _safe_publish(
            "users.user.logged_in",
            {"user_id": str(user.id), "demo": True},
            source_module="oe_users",
        )

        return tokens

    # ── Desktop first-run / bootstrap ──────────────────────────────────

    async def first_run_status(self, *, is_desktop: bool) -> FirstRunResponse:
        """Compute the desktop first-run status (never raises).

        Surfaced by ``GET /auth/first-run`` to let the desktop shell decide
        whether to silently auto-provision and log in the local workspace
        owner. ``fresh_install`` excludes the seeded demo accounts and the
        local owner itself, so a desktop install that has only created its own
        owner is still "fresh" from the standpoint of real registered users.

        Args:
            is_desktop: Result of :func:`app.config.desktop_mode` - threaded in
                by the router so the value is resolved once per request.

        Returns:
            A populated :class:`FirstRunResponse`. The owner's
            ``onboarding_completed`` flag is read from user metadata and is
            ``None`` when no local owner exists yet.
        """
        owner = await self.user_repo.get_local_desktop_owner()
        has_local_account = owner is not None and bool((owner.metadata_ or {}).get("local_desktop"))

        onboarding_completed: bool | None = None
        if owner is not None:
            onboarding: dict[str, object] = (owner.metadata_ or {}).get("onboarding") or {}
            onboarding_completed = bool(onboarding.get("completed", False))

        has_real_user = await self.user_repo.has_real_active_user()

        from app.core.demo_login import demo_login_enabled
        from app.core.demo_seed import seed_demo_enabled

        # The login page hides its "Try demo" block unless BOTH hold: a demo
        # account is seeded to sign into AND the admin has not switched the demo
        # login off. Combine them here so the affordance tracks either lever.
        return FirstRunResponse(
            desktop_mode=is_desktop,
            fresh_install=not has_real_user,
            has_local_account=has_local_account,
            onboarding_completed=onboarding_completed,
            demo_enabled=seed_demo_enabled() and demo_login_enabled(),
        )

    async def desktop_bootstrap(self) -> TokenResponse:
        """Provision (first call) or re-authenticate the local desktop owner.

        Mints the SAME token pair as :meth:`login`. All policy guards
        (desktop-mode, loopback host, fresh-or-owner) are enforced by the
        router BEFORE this method runs - it assumes it is safe to either
        create or reuse the ``owner@openestimate.local`` admin.

        First call:
            Creates an active admin named "Workspace Owner" with a random
            unguessable password (the account is never password-authenticated)
            and a ``local_desktop=true`` metadata flag, then issues tokens.

        Subsequent calls:
            Finds the same row by e-mail, verifies its ``local_desktop`` flag
            (a manually created row at that address without the flag is
            rejected with 403), and issues fresh tokens.

        Raises:
            HTTPException 403 if a row exists at the owner e-mail but is not a
                genuine local-desktop owner (missing flag / inactive).
        """
        owner = await self.user_repo.get_local_desktop_owner()

        if owner is None:
            # First run - auto-provision the local workspace owner. The
            # password is a throwaway random value: this account is only ever
            # entered through the loopback-guarded bootstrap path, never via
            # the password form, so the hash exists purely to satisfy the
            # NOT NULL column.
            owner = User(
                email=LOCAL_DESKTOP_OWNER_EMAIL,
                hashed_password=hash_password(secrets.token_urlsafe(32)),
                full_name="Workspace Owner",
                role="admin",
                is_active=True,
                metadata_={"local_desktop": True},
            )
            owner = await self.user_repo.create(owner)
            logger.info("Desktop bootstrap: created local workspace owner %s", owner.email)
            await _safe_publish(
                "users.user.created",
                {
                    "user_id": str(owner.id),
                    "email": owner.email,
                    "role": "admin",
                    "is_active": True,
                    "registration_mode": "desktop_bootstrap",
                },
                source_module="oe_users",
            )
        elif not (owner.metadata_ or {}).get("local_desktop") or not owner.is_active:
            # A row sits at the owner e-mail but it is not a genuine, active
            # local-desktop owner (e.g. someone manually registered that
            # address). Refuse to hand out admin tokens for it.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The local owner account is not available for desktop bootstrap.",
            )

        tokens = await self._issue_token_pair(owner)

        await _safe_publish(
            "users.user.logged_in",
            {"user_id": str(owner.id), "desktop_bootstrap": True},
            source_module="oe_users",
        )

        return tokens

    async def oidc_login(
        self,
        *,
        oidc_sub: str,
        oidc_issuer: str,
        email: str,
        full_name: str,
        auto_create: bool = True,
        role_from_groups: str | None = None,
        default_role: str = "viewer",
        email_verified: bool | None = None,
    ) -> TokenResponse:
        """Authenticate via OIDC: find or create user by oidc_sub, issue tokens.

        An existing local account is linked by e-mail only when the provider
        does not state the address is unverified (``email_verified=false``):
        otherwise anyone who can register that address at the provider would
        take over the local account, administrators included.

        When *role_from_groups* is set (resolved from the OIDC_GROUP_ROLE_MAP
        configuration), it is applied to the user on every login so that group
        membership changes in Keycloak propagate without manual intervention.
        """
        from sqlalchemy import select

        from app.modules.users.models import User

        result = await self.session.execute(select(User).where(User.oidc_sub == oidc_sub))
        user = result.scalar_one_or_none()

        if user is None:
            # Try matching by email
            user = await self.user_repo.get_by_email(email)
            if user is not None:
                if email_verified is False:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "code": "email_not_verified",
                            "message_key": "auth.oidc_errors.email_not_verified",
                            "message": (
                                "The identity provider reports this e-mail address as unverified, "
                                "so it cannot be linked to the existing account. Verify it at the provider first."
                            ),
                        },
                    )
                # Link existing account to OIDC
                user.oidc_sub = oidc_sub
                user.oidc_issuer = oidc_issuer
                if role_from_groups:
                    await self._sync_sso_role(user, role_from_groups)
                await self.session.flush()
            elif auto_create:
                # Create new user from OIDC claims
                import secrets

                user = User(
                    email=email.lower().strip(),
                    hashed_password=hash_password(secrets.token_urlsafe(32)),
                    full_name=full_name,
                    role=role_from_groups or default_role,
                    is_active=True,
                    oidc_sub=oidc_sub,
                    oidc_issuer=oidc_issuer,
                    provisioned_by="oidc",
                )
                self.session.add(user)
                await self.session.flush()
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "account_not_found",
                        "message_key": "auth.oidc_errors.account_not_found",
                        "message": "No matching account found and auto-creation is disabled.",
                    },
                )
        elif role_from_groups and user.role != role_from_groups:
            # Existing OIDC user: sync role from groups on every login
            await self._sync_sso_role(user, role_from_groups)
            await self.session.flush()

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is deactivated.",
            )

        return await self._issue_token_pair(user)

    async def _sync_sso_role(self, user: User, new_role: str) -> None:
        """Apply the role an SSO group mapping resolved, audited; never demote the last active admin."""
        old_role = user.role
        if old_role == new_role:
            return
        action = "role_changed"
        reason = "sso_group_sync"
        if old_role == "admin" and user.is_active and await self.user_repo.count_active_admins(exclude_id=user.id) == 0:
            logger.warning("SSO group sync would demote the last active admin %s to %s; role kept", user.id, new_role)
            action = "role_sync_refused"
            reason = "last_active_admin"
        else:
            user.role = new_role
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=None,
                entity_type="user",
                entity_id=str(user.id),
                action=action,
                from_status=old_role,
                to_status=user.role,
                reason=reason,
                module="users",
                before_state={"role": old_role},
                after_state={"role": user.role, "requested_role": new_role, "email": user.email},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for SSO role sync (non-fatal)")

    async def refresh_tokens(self, refresh_token: str) -> TokenResponse:
        """Issue new token pair from a valid refresh token.

        Raises HTTPException 401 if refresh token is invalid.
        """
        from jwt import PyJWTError

        try:
            payload = decode_jwt(refresh_token, self.settings)
        except PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
            ) from exc

        if payload.get("type") != "refresh":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token type",
            )

        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
            )

        user = await self.user_repo.get_by_id(uuid.UUID(user_id))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
            )

        # A refresh token older than the password change must not mint anything.
        # Without this the kill switch was not weakened, it was cancelled: this
        # endpoint stamps the new access token with the present moment, so the
        # watermark on the HTTP surface waves it through, and a refresh token
        # outlives the access token it replaces by thirty days against one hour.
        # Whoever held one kept the account for a month after the victim changed
        # their password. Imported locally to match this module's style; there is
        # no cycle, ``app.dependencies`` reaches this package only inside
        # function bodies.
        from app.dependencies import reject_token_issued_before_password_change

        reject_token_issued_before_password_change(payload.get("iat"), user.password_changed_at)

        # A refresh token whose session was revoked must not mint anything
        # either, and for the same reason the watermark is checked above: this
        # endpoint is the one that can turn an old credential into a fresh
        # one. Checked here rather than only at the access-token doors because
        # a revoked session that could still refresh would re-issue itself
        # every hour forever.
        from app.dependencies import reject_revoked_session

        sid = payload.get("sid")
        await reject_revoked_session(self.session, sid, user.id)

        # Rotate in place: the new pair carries the same session name, so the
        # session keeps its identity across refreshes and one revocation still
        # reaches it. Two kinds of token cannot be rotated in place, and both
        # are healed here rather than refused. ``sid`` is None for a token
        # minted before sessions existed, and a ``sid`` can name a row that is
        # gone after a restore from backup. Either way a fresh session is
        # opened, so nobody is logged out by a deploy or a restore, and the
        # next refresh is the moment they become revocable again.
        return await self._issue_token_pair(user, sid=sid)

    # ── Password reset ──────────────────────────────────────────────────

    async def forgot_password(
        self,
        data: ForgotPasswordRequest,
        background: BackgroundTasks | None = None,
    ) -> ForgotPasswordResponse:
        """Generate a password-reset token if the email exists.

        Always returns a generic success message to prevent email enumeration.
        The token is NEVER included in the HTTP response - it must be
        delivered only via a secure side-channel (email).

        With ``background`` the email goes out after the response is sent.
        The SMTP round trip is the one step only a known address pays for,
        so awaiting it inline made the answer for a real account measurably
        slower than for an unknown one, which is enumeration by stopwatch.
        """
        user = await self.user_repo.get_by_email(data.email)
        assert_password_allowed(self.settings, data.email, user)

        # Generic message regardless of whether the email exists
        message = "If this email exists, a password reset link has been sent."

        configured = _mail_configured(self.settings)

        if user is None or not user.is_active:
            logger.info("Password reset requested for unknown/inactive email: %s", data.email)
            return ForgotPasswordResponse(message=message, email_configured=configured)

        token = create_reset_token(user, self.settings)

        await _safe_publish(
            "users.password_reset.requested",
            {"user_id": str(user.id), "email": user.email},
            source_module="oe_users",
        )

        logger.info("Password reset token generated for user %s", user.email)

        reset_url = f"{self.settings.resolved_frontend_url}/auth/reset?token={token}"
        recipient_name = user.full_name or user.email.split("@", 1)[0]
        # A reset URL is a live credential: logging it follows the same rule as
        # the field magic-link secrets (explicit dev flag, never production),
        # not APP_DEBUG, which operators switch on to chase problems.
        log_url = bool(getattr(self.settings, "expose_dev_auth_secrets", False)) and (
            getattr(self.settings, "app_env", "development") != "production"
        )
        if background is not None:
            background.add_task(
                _send_reset_email, user.email, reset_url, recipient_name, log_url, getattr(user, "locale", None)
            )
        else:
            await _send_reset_email(user.email, reset_url, recipient_name, log_url, getattr(user, "locale", None))

        return ForgotPasswordResponse(message=message, email_configured=configured)

    async def reset_password(self, data: ResetPasswordRequest) -> ResetPasswordResponse:
        """Reset user password using a valid reset token.

        Raises HTTPException 400 on invalid/expired token.

        Single-use enforcement: after the first successful reset the
        ``password_changed_at`` column is bumped to ``now()``.  On any
        subsequent attempt with the same token, ``iat`` (issued-at) will
        be ≤ ``password_changed_at`` - we reject it as already-used,
        preventing token reuse within the 15-minute expiry window.  No DB
        blocklist is needed; the existing ``password_changed_at`` column
        already serves as the invalidation timestamp.
        """
        from jwt import PyJWTError

        try:
            payload = decode_jwt(data.token, self.settings)
        except PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired reset token",
            ) from exc

        if payload.get("type") != "reset":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid token type",
            )

        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid reset token",
            )

        user = await self.user_repo.get_by_id(uuid.UUID(user_id))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User not found or inactive",
            )

        assert_password_allowed(self.settings, user.email, user)

        # Single-use guard: reject the token if password was already changed
        # after this token was issued (iat).  Mirrors the same logic used in
        # get_current_user_payload for access tokens.
        iat = payload.get("iat")
        if iat is not None and user.password_changed_at is not None:
            pwd_changed = user.password_changed_at
            if pwd_changed.tzinfo is None:
                pwd_changed = pwd_changed.replace(tzinfo=UTC)
            if int(float(iat)) <= int(pwd_changed.timestamp()):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Reset token has already been used. Please request a new one.",
                )

        # Eagerly read the identity the confirmation below needs, before the
        # password write
        user_email = user.email
        user_uuid = user.id

        await self.user_repo.update_fields(
            user.id,
            hashed_password=hash_password(data.new_password),
            password_changed_at=datetime.now(UTC),
        )

        # Audit trail - security-critical event: password change via reset token.
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(user_uuid),
                entity_type="user",
                entity_id=str(user_uuid),
                action="password_reset_completed",
                module="users",
                after_state={"email": user_email},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for password_reset_completed (non-fatal)")

        await _safe_publish(
            "users.password_reset.completed",
            {"user_id": str(user_uuid), "email": user_email},
            source_module="oe_users",
        )

        logger.info("Password reset completed for user %s", user_email)
        return ResetPasswordResponse(message="Password updated successfully")

    # ── User management ────────────────────────────────────────────────

    async def get_user(self, user_id: uuid.UUID) -> User:
        """Get user by ID. Raises 404 if not found."""
        user = await self.user_repo.get_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        return user

    @staticmethod
    async def _delete_avatar_file(key: str | None) -> None:
        """Remove a stored photo; a missing file or backend error is not fatal."""
        if not key:
            return
        from app.core.storage import get_storage_backend

        try:
            await get_storage_backend().delete(key)
        except Exception:  # noqa: BLE001
            logger.warning("avatar file %s could not be deleted", key)

    async def set_avatar(self, user_id: uuid.UUID, data: bytes, declared_type: str | None) -> User:
        """Validate, normalise and store a new profile photo, replacing any old one.

        Raises:
            AvatarValidationError: when the upload fails a rule in ``AVATAR_RULES``.
        """
        from app.core.storage import get_storage_backend
        from app.modules.users.avatar import process_avatar

        png = process_avatar(data, declared_type)
        prior = await self.user_repo.get_by_id(user_id)
        if prior is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        old_key = prior.avatar_key
        key = f"users/avatars/{user_id}/{secrets.token_hex(8)}.png"
        await get_storage_backend().put(key, png)
        user = await self.update_profile(user_id, avatar_key=key)
        await self._delete_avatar_file(old_key)
        return user

    async def remove_avatar(self, user_id: uuid.UUID) -> User:
        """Drop the profile photo so the UI falls back to initials."""
        prior = await self.user_repo.get_by_id(user_id)
        if prior is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        old_key = prior.avatar_key
        user = await self.update_profile(user_id, avatar_key=None)
        await self._delete_avatar_file(old_key)
        return user

    async def read_avatar(self, user_id: uuid.UUID) -> bytes:
        """Return the stored photo bytes, or 404 when there is none."""
        from app.core.storage import get_storage_backend

        user = await self.user_repo.get_by_id(user_id)
        if user is None or not user.avatar_key:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No profile photo")
        try:
            return await get_storage_backend().get(user.avatar_key)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No profile photo") from exc

    async def update_profile(self, user_id: uuid.UUID, **fields: object) -> User:
        """Update user profile fields.

        If ``role`` is being changed, a dedicated audit log entry is written so
        privilege escalation / demotion is always traceable (RBAC audit gap fix).
        """
        # Capture old role before overwriting so the audit row has before/after.
        old_role: str | None = None
        new_role: str | None = None
        old_active: bool | None = None
        if "role" in fields or "is_active" in fields:
            prior = await self.user_repo.get_by_id(user_id)
            if prior is None or prior.deleted_at is not None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
            demoting = "role" in fields and str(fields["role"]) != "admin"
            deactivating = fields.get("is_active") is False
            if prior.role == "admin" and prior.is_active and (demoting or deactivating):
                if await self.user_repo.count_active_admins(exclude_id=user_id) == 0:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "This is the last active administrator. Promote another user to "
                            "admin first so the workspace is not left without an administrator."
                        ),
                    )
            if "role" in fields:
                old_role = prior.role
                new_role = str(fields["role"])
            if "is_active" in fields and fields["is_active"] is not None:
                old_active = bool(prior.is_active)

        await self.user_repo.update_fields(user_id, **fields)
        user = await self.user_repo.get_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        if old_role is not None and new_role is not None and old_role != new_role:
            try:
                from app.core.audit_log import log_activity as _log_activity

                await _log_activity(
                    self.session,
                    actor_id=None,  # context dep fills this from ContextVar
                    entity_type="user",
                    entity_id=str(user_id),
                    action="role_changed",
                    from_status=old_role,
                    to_status=new_role,
                    module="users",
                    before_state={"role": old_role},
                    after_state={"role": new_role, "email": user.email},
                )
            except Exception:  # noqa: BLE001
                logger.debug("audit log skipped for role_changed (non-fatal)")

        if old_active is not None and old_active != bool(user.is_active):
            try:
                from app.core.audit_log import log_activity as _log_activity

                await _log_activity(
                    self.session,
                    actor_id=None,
                    entity_type="user",
                    entity_id=str(user_id),
                    action="activated" if user.is_active else "deactivated",
                    module="users",
                    before_state={"is_active": old_active},
                    after_state={"is_active": bool(user.is_active), "email": user.email},
                )
            except Exception:  # noqa: BLE001
                logger.debug("audit log skipped for activation change (non-fatal)")

        return user

    async def update_preferences(
        self,
        user_id: uuid.UUID,
        data: UserPreferencesUpdate,
    ) -> User:
        """Update regional preference fields for a user.

        ``digit_system`` has no column of its own: it is kept in the account's
        metadata JSON under the same name, which needs no migration and is
        read back through ``User.digit_system``.
        """
        fields = data.model_dump(exclude_unset=True)
        digit_system = fields.pop("digit_system", None)
        if digit_system is not None:
            current = await self.user_repo.get_by_id(user_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
            fields["metadata_"] = {**(current.metadata_ or {}), "digit_system": digit_system}
        if fields:
            await self.user_repo.update_fields(user_id, **fields)
        user = await self.user_repo.get_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        return user

    async def change_password(
        self,
        user_id: uuid.UUID,
        data: ChangePasswordRequest,
    ) -> TokenResponse:
        """Change user password and return fresh JWT tokens.

        Verifies current password first, then bumps `password_changed_at` so
        any JWT issued before this moment will be rejected by
        `get_current_user`.  Returns a new token pair so the caller stays
        authenticated without a forced re-login.
        """
        user = await self.get_user(user_id)

        if not verify_password(data.current_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect",
            )

        # Eagerly read the email the notification below needs, before the
        # password write - reading it afterwards can reload the row and raise
        # MissingGreenlet.
        user_email = user.email

        await self.user_repo.update_fields(
            user_id,
            hashed_password=hash_password(data.new_password),
            password_changed_at=datetime.now(UTC),
        )
        logger.info("Password changed for user %s", user_email)

        # Re-fetch user to pick up the updated password_changed_at timestamp
        user = await self.user_repo.get_by_id(user_id)

        # A new session, not a continuation of the one that changed the
        # password. This pair is the caller's replacement for the credentials
        # the watermark above has just invalidated, so it belongs to a session
        # that begins now. Routed through the same helper as login for the
        # reason written there: a pair issued outside it would be a session
        # nobody could revoke, and this endpoint is exactly where somebody
        # locking an intruder out would expect revocation to work.
        return await self._issue_token_pair(user)

    async def list_users(
        self,
        offset: int = 0,
        limit: int = 50,
        is_active: bool | None = None,
    ) -> tuple[list[User], int]:
        """List users with pagination."""
        return await self.user_repo.list_all(offset=offset, limit=limit, is_active=is_active)

    # ── Self-service erasure (GDPR Art. 17) ────────────────────────────

    async def erase_account(
        self,
        user_id: uuid.UUID,
        data: DeleteAccountRequest,
    ) -> None:
        """Erase (anonymise in place) the caller's own account. GDPR Art. 17.

        The signup UI promises users can delete their account at any time, so
        this is the self-service path behind that promise. It never touches
        another user - the caller's id comes from the authenticated token, and
        the request body carries no id.

        Erasure model: ANONYMIZE in place rather than hard delete. The user row
        is referenced by other tables (projects via owner_id, activity / audit
        rows via actor_id) and the projects FK is ON DELETE CASCADE, so a hard
        delete would silently drag the user's projects (and their BOQs, costs,
        documents) into the grave with it. Instead we null every PII field,
        replace the email with a non-reversible placeholder, invalidate the
        password hash, flip ``is_active`` False and stamp ``deleted_at``. The
        row survives so foreign keys stay intact, but it holds no personal data
        and can no longer authenticate.

        Confirmation guard:
          - A password account must re-supply ``current_password``; we verify
            it against the stored hash and raise 400 on a mismatch.
          - A passwordless / SSO account (no usable hash) must instead type the
            literal ``DELETE`` into ``confirm``; anything else raises 400.

        Tenant safety: refuses to erase the last remaining active admin so the
        workspace is never orphaned without an administrator - returns 409 with
        guidance to promote another admin first.

        Raises:
            HTTPException 404 if the user does not exist (or is already erased).
            HTTPException 400 if the confirmation guard is not satisfied.
            HTTPException 409 if the caller is the last active admin.
        """
        user = await self.get_user(user_id)

        if user.deleted_at is not None:
            # Already erased - nothing left to do, and we must not leak a second
            # audit row or re-randomise the placeholder. Treat as gone.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        # ── Confirmation guard ──────────────────────────────────────────
        has_password = bool(user.hashed_password) and _is_usable_password_hash(user.hashed_password)
        if has_password:
            supplied = data.current_password or ""
            if not supplied or not verify_password(supplied, user.hashed_password):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Current password is incorrect",
                )
        else:
            # Passwordless / SSO account: require the typed confirmation phrase.
            if (data.confirm or "").strip() != "DELETE":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=("This account has no password. Type DELETE in the confirm field to erase it."),
                )

        # ── Tenant safety: never orphan the workspace ───────────────────
        if user.role == "admin":
            other_admins = await self.user_repo.count_active_admins(exclude_id=user_id)
            if other_admins == 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "You are the last active administrator. Promote another "
                        "user to admin before erasing your own account so the "
                        "workspace is not left without an administrator."
                    ),
                )

        # Eagerly read the id we still need before the row is anonymised
        # (avoids MissingGreenlet on async re-access after update_fields).
        user_uuid = user.id
        await self._anonymise_user_in_place(user_id, user_uuid)

        # ── Audit trail (no PII in the record) ──────────────────────────
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(user_uuid),
                entity_type="user",
                entity_id=str(user_uuid),
                action="account_erasure",
                module="users",
                # Deliberately store NO personal data here - just the fact and
                # the timestamp. The whole point of erasure is that the record
                # must not re-store what we just removed.
                after_state={"erased": True},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for account_erasure (non-fatal)")

        await _safe_publish(
            "users.user.erased",
            {"user_id": str(user_uuid)},
            source_module="oe_users",
        )

        logger.info("Account erased (self-service GDPR Art. 17): user=%s", user_uuid)

    async def _anonymise_user_in_place(self, user_id: uuid.UUID, user_uuid: uuid.UUID) -> None:
        """Strip every PII field from a user row, invalidate its password and
        sessions, and revoke its API keys.

        Shared core of both the self-service erasure (:py:meth:`erase_account`)
        and the admin-initiated deletion (:py:meth:`admin_erase_account`).

        Anonymise in place rather than hard delete: the row is referenced by
        projects (``owner_id``) and activity / audit rows (``actor_id``), and the
        projects FK is ON DELETE CASCADE, so a hard delete would drag the user's
        projects and their BOQs, costs and documents down with it. Instead every
        personal field is nulled, the email is replaced with a non-reversible
        placeholder, the password hash is invalidated and ``is_active`` is
        flipped False - the row survives but holds no personal data and can no
        longer authenticate.
        """
        placeholder_email = f"deleted+{uuid.uuid4().hex}@deleted.invalid"
        now = datetime.now(UTC)
        prior = await self.user_repo.get_by_id(user_id)
        old_avatar_key = prior.avatar_key if prior is not None else None
        await self.user_repo.update_fields(
            user_id,
            email=placeholder_email,
            full_name="",
            # A bcrypt hash of a fresh random secret nobody holds: the column is
            # NOT NULL, and ``_is_usable_password_hash`` still reads it as a hash
            # so a re-erasure won't fall through to the SSO branch. The user can
            # never authenticate with it because the plaintext is discarded.
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            # Bump password_changed_at so any access/refresh token issued before
            # now is rejected by get_current_user_payload - the user is logged
            # out everywhere immediately.
            password_changed_at=now,
            is_active=False,
            deleted_at=now,
            # Drop all profile PII held in the JSON column (company, job title,
            # registration ip / user-agent / referrer, avatar, phone, etc.).
            metadata_={"erased": True},
            locale="en",
            avatar_key=None,
        )
        await self._delete_avatar_file(old_avatar_key)
        # Revoke every API key the user owns so no programmatic session survives.
        await self.api_key_repo.deactivate_all_for_user(user_uuid)

    async def admin_erase_account(self, actor_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Admin-only: erase (anonymise in place) another user's account.

        Until now an administrator could only deactivate an account
        (``is_active=False``); the row, and its email, stayed on the books. This
        gives the admin the same erasure the account owner already has, so a
        workspace can actually remove a member rather than only suspend them
        (issue #272).

        Same anonymise-in-place model as :py:meth:`erase_account`, but authorised
        by an administrator instead of the account owner, so it carries no
        password / confirm guard - the caller has already passed the
        ``users.delete`` permission check.

        Guards:
          - 400 if an admin targets their own id: self-deletion must go through
            ``DELETE /users/me`` so it keeps its password confirmation.
          - 404 if the target does not exist or is already erased.
          - 409 if the target is the last active admin, so the workspace is never
            left without an administrator.
        """
        if actor_id == user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=("Use the account settings to delete your own account so it keeps its password confirmation."),
            )

        user = await self.get_user(user_id)
        if user.deleted_at is not None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        # Never orphan the workspace by removing its last administrator.
        if user.role == "admin":
            other_admins = await self.user_repo.count_active_admins(exclude_id=user_id)
            if other_admins == 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "This is the last active administrator. Promote another "
                        "user to admin before deleting this account so the "
                        "workspace is not left without an administrator."
                    ),
                )

        user_uuid = user.id
        await self._anonymise_user_in_place(user_id, user_uuid)

        # Audit trail - records WHO erased the account (the admin) and the
        # target, with no PII in the record.
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(actor_id),
                entity_type="user",
                entity_id=str(user_uuid),
                action="account_erasure_by_admin",
                module="users",
                after_state={"erased": True},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for account_erasure_by_admin (non-fatal)")

        await _safe_publish(
            "users.user.erased",
            {"user_id": str(user_uuid), "by_admin": str(actor_id)},
            source_module="oe_users",
        )

        logger.info("Account erased by admin: target=%s actor=%s", user_uuid, actor_id)

    # ── API Keys ───────────────────────────────────────────────────────

    def _key_created_response(self, api_key: APIKey, full_key: str) -> APIKeyCreatedResponse:
        return APIKeyCreatedResponse(
            id=api_key.id,
            name=api_key.name,
            key_prefix=api_key.key_prefix,
            key=full_key,
            description=api_key.description,
            is_active=api_key.is_active,
            permissions=list(api_key.permissions or []),
            rate_limit_per_min=api_key.rate_limit_per_min,
            allowed_cidrs=list(api_key.allowed_cidrs or []),
            request_count=api_key.request_count or 0,
            rotated_from_id=api_key.rotated_from_id,
            expires_at=api_key.expires_at,
            last_used_at=api_key.last_used_at,
            created_at=api_key.created_at,
        )

    async def _audit_api_key(self, user_id: uuid.UUID, key: APIKey, action: str) -> None:
        """Record who did what to which key. Only the id and the visible prefix, never the secret."""
        try:
            from app.core.audit_log import log_activity as _log_activity

            await _log_activity(
                self.session,
                actor_id=str(user_id),
                entity_type="api_key",
                entity_id=str(key.id),
                action=action,
                module="users",
                after_state={"key_prefix": key.key_prefix},
            )
        except Exception:  # noqa: BLE001
            logger.debug("audit log skipped for api_key.%s (non-fatal)", action)

    async def create_api_key(
        self,
        user_id: uuid.UUID,
        data: APIKeyCreate,
    ) -> APIKeyCreatedResponse:
        """Create a new API key for a user, after the issuing rules pass."""
        now = datetime.now(UTC)
        expires_at = data.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if data.expires_in_days:
            expires_at = now + timedelta(days=data.expires_in_days)
        try:
            scopes = key_rules.validate_scopes(data.permissions)
            key_rules.validate_expiry(expires_at, now)
            live = await self.api_key_repo.list_live_for_user(user_id, now)
            key_rules.validate_name_unique(data.name, [k.name for k in live])
            key_rules.validate_active_cap(len(live))
        except key_rules.ApiKeyRuleError as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc

        full_key, key_hash, key_prefix = generate_api_key()
        api_key = APIKey(
            user_id=user_id,
            name=data.name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            description=data.description,
            permissions=scopes,
            rate_limit_per_min=data.rate_limit_per_min,
            allowed_cidrs=list(data.allowed_cidrs),
            expires_at=expires_at,
        )
        api_key = await self.api_key_repo.create(api_key)
        await self._audit_api_key(user_id, api_key, "api_key.created")

        logger.info("API key created: %s... for user %s", key_prefix, user_id)
        return self._key_created_response(api_key, full_key)

    async def rotate_api_key(self, user_id: uuid.UUID, key_id: uuid.UUID) -> APIKeyCreatedResponse:
        """Issue a replacement with the same name, scopes and limits; the old key lives 24 h more.

        404 when the key is not the caller's, 409 when it is no longer usable
        or was already rotated. The old key's own earlier expiry is kept.
        """
        old = await self.api_key_repo.get_by_id(key_id)
        if old is None or old.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
        now = datetime.now(UTC)
        old_expiry = old.expires_at
        if old_expiry is not None and old_expiry.tzinfo is None:
            old_expiry = old_expiry.replace(tzinfo=UTC)
        if not old.is_active or (old_expiry is not None and old_expiry <= now):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "api_key.inactive", "message": "Key is revoked or expired"},
            )
        if await self.api_key_repo.has_successor(old.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "api_key.already_rotated", "message": "Key was already rotated"},
            )

        full_key, key_hash, key_prefix = generate_api_key()
        new = APIKey(
            user_id=user_id,
            name=old.name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            description=old.description,
            permissions=list(old.permissions or []),
            rate_limit_per_min=old.rate_limit_per_min,
            allowed_cidrs=list(old.allowed_cidrs or []),
            expires_at=old_expiry,
            rotated_from_id=old.id,
        )
        overlap_end = now + key_rules.ROTATION_OVERLAP
        old.expires_at = overlap_end if old_expiry is None else min(old_expiry, overlap_end)
        new = await self.api_key_repo.create(new)
        await self._audit_api_key(user_id, new, "api_key.rotated")
        logger.info("API key rotated: %s... -> %s...", old.key_prefix, key_prefix)
        return self._key_created_response(new, full_key)

    async def list_api_keys(self, user_id: uuid.UUID) -> list[APIKey]:
        """List all API keys for a user."""
        return await self.api_key_repo.list_for_user(user_id)

    async def revoke_api_key(self, user_id: uuid.UUID, key_id: uuid.UUID) -> None:
        """Revoke (deactivate) an API key."""
        key = await self.api_key_repo.get_by_id(key_id)
        if key is None or key.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
        await self.api_key_repo.deactivate(key_id)
        await self._audit_api_key(user_id, key, "api_key.revoked")
        logger.info("API key revoked: %s", key.key_prefix)
