# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Users & authentication API routes.

Endpoints:
    POST /auth/register         - Register new user
    POST /auth/login            - Login, get JWT tokens
    POST /auth/refresh          - Refresh access token
    POST /auth/forgot-password  - Request password reset token
    POST /auth/reset-password   - Reset password with token
    GET  /me                    - Current user profile
    PATCH /me                   - Update own profile
    POST/GET/DELETE /me/avatar  - Upload, serve and remove own profile photo
    DELETE /me                  - Erase own account (GDPR Art. 17)
    POST /me/change-password    - Change own password
    GET  /me/sessions           - List own login sessions
    DELETE /me/sessions/{sid}   - Sign out one of them
    GET  /me/api-keys           - List own API keys
    POST /me/api-keys           - Create API key
    DELETE /me/api-keys/{id}    - Revoke API key
    GET  /me/preferences         - Get regional preferences
    PATCH /me/preferences         - Update regional preferences
    GET  /me/module-preferences - Get saved module preferences
    PATCH /me/module-preferences - Save module preferences
    GET  /me/sidebar-preferences - Get sidebar visibility preferences
    PUT  /me/sidebar-preferences - Save sidebar visibility preferences
    GET  /me/dashboard-layout    - Get dashboard widget layout
    PUT  /me/dashboard-layout    - Save dashboard widget layout
    GET  /me/tour-state          - Get per-tour dismiss / completion state
    PUT  /me/tour-state          - Save per-tour dismiss / completion state
    GET  /me/info-blocks         - Get module info-card collapse state
    PUT  /me/info-blocks         - Save module info-card collapse state
    GET  /                      - List users (admin/manager)
    GET  /{id}                  - Get user by ID (admin/manager)
    PATCH /{id}                 - Update user (admin only)
"""

import re
import uuid
import zoneinfo
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.demo_accounts import DEMO_ACCOUNT_EMAILS
from app.core.demo_privacy import redact_model
from app.core.log_redaction import redact_url
from app.core.rate_limiter import RateLimiter, client_identifier, login_limiter, registration_limiter
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    RequireRole,
    SessionDep,
    SettingsDep,
)
from app.modules.users import validators as key_rules
from app.modules.users.models import User
from app.modules.users.schemas import (
    AdminUserCreate,
    APIKeyCreate,
    APIKeyCreatedResponse,
    APIKeyResponse,
    APIScope,
    ChangePasswordRequest,
    DeleteAccountRequest,
    DeleteAccountResponse,
    FirstRunResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    MfaChallengeResponse,
    MfaCodeRequest,
    MfaEnrolCompleteResponse,
    MfaEnrolStartRequest,
    MfaPolicy,
    MfaRecoveryCodesResponse,
    MfaSetupResponse,
    MfaStatusResponse,
    MfaStepUpRequest,
    MfaVerifyRequest,
    OnboardingRequest,
    OnboardingResponse,
    PasskeyListResponse,
    PasskeyLoginOptionsRequest,
    PasskeyLoginVerifyRequest,
    PasskeyOptionsResponse,
    PasskeyRegisterRequest,
    PasskeyRegisterResponse,
    PasskeyResponse,
    RefreshRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    SessionListResponse,
    SessionResponse,
    TokenResponse,
    UserAdminUpdate,
    UserCreate,
    UserMeResponse,
    UserPreferencesResponse,
    UserPreferencesUpdate,
    UserResponse,
    UserUpdate,
)
from app.modules.users.service import UserService

_LOCALE_SHAPE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def _check_locale_and_timezone(locale: str | None = None, timezone: str | None = None) -> None:
    """422 in the reader's language for a locale the platform does not ship or an unknown IANA zone."""
    from app.core.i18n import SUPPORTED_LOCALES, t

    if locale is not None and (not _LOCALE_SHAPE.match(locale) or locale.split("-", 1)[0] not in SUPPORTED_LOCALES):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=t("api_errors.locale_unsupported", locale_code=locale)
        )
    if timezone is not None:
        try:
            zoneinfo.ZoneInfo(timezone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, detail=t("api_errors.timezone_unknown", zone=timezone)
            ) from None


from app.modules.users.sidebar_layouts import SidebarLayoutError, read_layouts, validate_layouts


class ModulePreferencesPayload(BaseModel):
    """Request/response body for module preferences."""

    modules: dict[str, bool]


class CustomUnitsPayload(BaseModel):
    """Request/response body for the user's per-tenant custom-unit catalogue.

    The unit dropdown in BOQ position / resource rows merges these with the
    locale-baseline units. Persisted in user metadata so the catalogue is
    available across browsers and sessions, not just the device localStorage.
    """

    units: list[str]


class SidebarLayoutItem(BaseModel):
    """One named sidebar layout."""

    id: str
    name: str
    data: dict[str, Any]


class SidebarLayoutsPayload(BaseModel):
    """The user's saved sidebar layouts."""

    layouts: list[SidebarLayoutItem] = Field(default_factory=list)


class SidebarPreferencesPayload(BaseModel):
    """Request/response body for the user's sidebar visibility preferences.

    ``hidden_modules`` is the list of NavItem ``to`` routes the user has
    chosen to hide from the sidebar via the menu editor. Persisted per-user
    in the ``metadata_`` JSON column so the choice follows the user across
    browsers and devices, not just a single localStorage bucket.
    """

    hidden_modules: list[str]


class InfoBlocksPayload(BaseModel):
    """Request/response body for the user's module info-card collapse state.

    Every module page carries a ``DismissibleInfo`` card ("what this page is
    for and how it connects"). A user can collapse it into a small button next
    to "How it works" so it stops taking room, and re-open it when needed.
    ``blocks`` maps each card's stable ``storageKey`` to whether the user has
    collapsed it (``true``) or explicitly kept it open (``false``). Missing
    keys fall back to the default (expanded). Persisted per-user in the
    ``metadata_`` JSON column so the preference follows the user across
    browsers and devices, exactly like sidebar and dashboard preferences.
    """

    blocks: dict[str, bool]


class ViewModePayload(BaseModel):
    """Request/response body for the user's Simple / Advanced menu choice.

    ``mode`` is ``null`` until the user picks a mode themselves, and the
    client then derives a default from the company profile. It is stored under
    its own ``metadata_`` key, ``view_mode``, and never read from the
    onboarding record's ``interface_mode``: old clients wrote ``advanced``
    there on every profile save, whatever the user had chosen, so that copy
    is not a choice anybody made.
    """

    mode: Literal["simple", "advanced"] | None = None


class DashboardLayoutPayload(BaseModel):
    """Request/response body for the user's dashboard widget layout.

    Mirrors the localStorage bucket ``oe.dashboard-layout`` so the
    customisation follows the user across browsers and devices, not just
    a single localStorage bucket.

    * ``order`` - widget ids in the user's preferred top-to-bottom order.
      Unknown ids are dropped client-side at render time via
      ``reconcileOrder`` so a removed widget never corrupts a saved layout.
    * ``hidden`` - widget ids the user has hidden via the customise panel.
    """

    order: list[str]
    hidden: list[str]


class TourStateEntry(BaseModel):
    """Per-tour persistence record - when a user dismissed / completed a tour.

    Both timestamps are ISO-8601 strings (``datetime.now(UTC).isoformat()``).
    Either may be ``None`` - Skip writes only ``dismissed_at``; Finish writes
    both. ProductTour reads the bucket on mount and skips auto-open when
    either timestamp is set.
    """

    dismissed_at: str | None = None
    completed_at: str | None = None


class TourStatePayload(BaseModel):
    """Request/response body for the user's per-tour completion state.

    ``tours`` maps a TourId (``global``, ``boq``, ``bim``, ``geo``,
    ``propdev``, ``dashboard``, ``accommodation``) to a small persistence
    record. Mirrors localStorage keys ``oe.tour_completed`` and
    ``oe.tour_completed.<tourId>`` so the dismissed/completed state follows
    the user across browsers and devices.
    """

    tours: dict[str, TourStateEntry]


router = APIRouter(tags=["users"])


def _get_service(session: SessionDep, settings: SettingsDep) -> UserService:
    return UserService(session, settings)


# ── Auth ───────────────────────────────────────────────────────────────────


@router.post("/auth/register/", response_model=UserResponse, status_code=201)
@router.post("/auth/register", response_model=UserResponse, status_code=201, include_in_schema=False)
async def register(
    data: UserCreate,
    request: Request,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Register a new user account. Rate-limited per IP, per minute and per hour.

    A taken email still answers 409 "Email already registered", because the
    sign-up page shows that message and immediately logs a fresh account in
    on 201, so a neutral answer would strand real users. What stops the 409
    from being an enumeration oracle is the rate limit: the hourly cap, and
    a client address that only a trusted proxy can override.
    """
    client_ip = client_identifier(request)
    allowed, _remaining = login_limiter.is_allowed(f"reg_{client_ip}")
    if allowed:
        allowed, _remaining = registration_limiter.is_allowed(f"reg_{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )
    user = await service.register(
        data,
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent", ""),
        referrer=redact_url(request.headers.get("referer", "")),
    )
    return UserResponse.model_validate(user)


# NOTE on the dual-route registration: every auth endpoint below is mounted
# at BOTH the trailing-slash and the bare path. Issue #42 retest showed that
# some Docker quickstart proxy setups (and bare curl users) hit
# `POST /api/v1/users/auth/login` (no slash) and got a 404 because FastAPI's
# default 307 redirect doesn't preserve POST bodies. Registering both forms
# is more robust than relying on slash redirects to behave correctly through
# every reverse proxy in the wild.


class DemoLoginRequest(BaseModel):
    """Request body for the password-free demo login.

    Only the e-mail field is honoured; the value MUST match one of the seeded
    demo accounts (whitelist enforced server-side).
    """

    email: str


# Whitelist of seeded demo accounts, taken from the one module that names
# them. It still has to match the spec list in ``app.main._seed_demo_account``,
# and ``backend/tests/integration/test_demo_login_endpoint.py`` asserts that.
_DEMO_EMAIL_WHITELIST: frozenset[str] = DEMO_ACCOUNT_EMAILS


@router.post("/auth/demo-login/", response_model=TokenResponse)
@router.post("/auth/demo-login", response_model=TokenResponse, include_in_schema=False)
async def demo_login(
    data: DemoLoginRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Issue tokens for a seeded demo account without a password check.

    Why this exists: the seeder in ``app.main._seed_demo_account`` generates a
    fresh ``secrets.token_urlsafe(16)`` for every new install (BUG-D01 - no
    hardcoded credential is shipped) and persists it to a 0600 credentials
    file. The frontend's "Demo login" button cannot read that file, so on a
    fresh install the documented ``DemoPass1234!`` stopped working and users
    saw "Demo login failed. Please try again." This endpoint accepts the
    demo email *only*, looks the row up, and issues the same JWT pair as the
    regular login - without ever asking for the random password.

    Hard guards:
        * Disabled whenever demo seeding is off - either ``SEED_DEMO`` is
          ``false`` / ``0`` / ``no`` or the persisted first-run choice opted
          out (``seed_demo_enabled()``). Production deployments that never
          seeded demo data therefore cannot demo-login.
        * Email must be in the whitelist of seeded demo accounts.
        * Account must exist and be active. Missing rows return 404 with a
          message that points the operator at the seed log.
        * Rate-limited per source IP (``demo_{ip}`` bucket) - the same
          login_limiter so repeated taps don't bypass throttling.
    """
    from app.core.demo_login import demo_login_enabled
    from app.core.demo_seed import seed_demo_enabled

    # Admin switch (Settings screen) takes precedence and gets its own clear
    # 403 so the user understands it was turned off deliberately, distinct from
    # a server that simply never seeded demo data (404 below). The service-layer
    # sink re-checks this, so this early guard is a clean message, not the only
    # line of defence.
    if not demo_login_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is currently switched off by the administrator.",
        )

    if not seed_demo_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Demo login is disabled on this server.",
        )

    email = (data.email or "").strip().lower()
    if email not in _DEMO_EMAIL_WHITELIST:
        # Same generic 401 as a wrong password - avoid leaking whether the
        # email is in the whitelist via an attacker-distinguishable response.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    client_ip = client_identifier(request)
    allowed, _remaining = login_limiter.is_allowed(f"demo_{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )

    from app.core.demo_admin import demo_admin_open_to_this_machine

    return await service.demo_login(email, from_this_machine=demo_admin_open_to_this_machine(request))


# ── Admin: public demo-login switch ─────────────────────────────────────────


class DemoLoginSettingResponse(BaseModel):
    """Admin view of the public demo-login switch.

    * ``enabled`` - the admin's explicit on/off choice, persisted server-side
      (a small JSON file in the data dir, so no database migration).
    * ``seeded`` - whether demo accounts exist on this server at all
      (``seed_demo_enabled()``). When ``False`` the demo login stays
      unavailable even with ``enabled`` on, so the UI can explain why.
    * ``effective`` - what the sign-in screen actually honours:
      ``enabled AND seeded``.
    """

    enabled: bool
    seeded: bool
    effective: bool


class DemoLoginSettingUpdate(BaseModel):
    """Admin payload to switch the public demo login on or off."""

    enabled: bool


def _demo_login_setting_state() -> DemoLoginSettingResponse:
    """Assemble the current demo-login switch state for the admin API."""
    from app.core.demo_login import demo_login_enabled
    from app.core.demo_seed import seed_demo_enabled

    enabled = demo_login_enabled()
    seeded = seed_demo_enabled()
    return DemoLoginSettingResponse(enabled=enabled, seeded=seeded, effective=enabled and seeded)


@router.get(
    "/auth/demo-login/settings/",
    response_model=DemoLoginSettingResponse,
    dependencies=[Depends(RequireRole("admin"))],
)
@router.get(
    "/auth/demo-login/settings",
    response_model=DemoLoginSettingResponse,
    include_in_schema=False,
    dependencies=[Depends(RequireRole("admin"))],
)
async def get_demo_login_setting() -> DemoLoginSettingResponse:
    """Admin only: read whether the public demo login is currently enabled."""
    return _demo_login_setting_state()


@router.put(
    "/auth/demo-login/settings/",
    response_model=DemoLoginSettingResponse,
    dependencies=[Depends(RequireRole("admin"))],
)
@router.put(
    "/auth/demo-login/settings",
    response_model=DemoLoginSettingResponse,
    include_in_schema=False,
    dependencies=[Depends(RequireRole("admin"))],
)
async def put_demo_login_setting(body: DemoLoginSettingUpdate) -> DemoLoginSettingResponse:
    """Admin only: switch the public demo login on or off.

    Persisted immediately (no restart). The sign-in screen re-reads the state
    on its next load, and the demo-login code path refuses new demo sign-ins as
    soon as this is turned off.
    """
    from app.core.demo_login import set_demo_login_enabled

    set_demo_login_enabled(body.enabled)
    return _demo_login_setting_state()


@router.post("/auth/login/", response_model=TokenResponse | MfaChallengeResponse)
@router.post("/auth/login", response_model=TokenResponse | MfaChallengeResponse, include_in_schema=False)
async def login(
    data: LoginRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse | MfaChallengeResponse:
    """Authenticate and receive JWT tokens.

    Rate-limited per source IP to slow down credential stuffing attacks.
    """
    client_ip = client_identifier(request)
    allowed, _remaining = login_limiter.is_allowed(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )
    return await service.login(data)


@router.post("/auth/refresh/", response_model=TokenResponse)
@router.post("/auth/refresh", response_model=TokenResponse, include_in_schema=False)
async def refresh(
    data: RefreshRequest,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Refresh access token using a refresh token."""
    return await service.refresh_tokens(data.refresh_token)


# ── Second factor (TOTP) ───────────────────────────────────────────────────


def _limit_by_ip(request: Request) -> None:
    allowed, _remaining = login_limiter.is_allowed(client_identifier(request))
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "auth.too_many_attempts", "message": "Too many attempts. Wait a minute and try again."},
            headers={"Retry-After": "60"},
        )


# Password guesses against one account from several addresses. Separate from the sign-in
# lockout, so a borrowed session cannot lock the owner out of signing in.
_step_up_limiter = RateLimiter(max_requests=10, window_seconds=900)


def _limit_step_up(request: Request, user_id: str) -> None:
    _limit_by_ip(request)
    allowed, _remaining = _step_up_limiter.is_allowed(user_id)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "auth.too_many_attempts", "message": "Too many attempts. Try again later."},
            headers={"Retry-After": str(_step_up_limiter.retry_after(user_id))},
        )


@router.post("/auth/mfa/verify/", response_model=TokenResponse)
async def mfa_verify(
    data: MfaVerifyRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Second sign-in step: a code from the authenticator app, or one unused recovery code."""
    _limit_by_ip(request)
    return await service.verify_mfa_login(data.mfa_token, data.code)


@router.post("/auth/mfa/enrol/start/", response_model=MfaSetupResponse)
async def mfa_enrol_start(
    data: MfaEnrolStartRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> MfaSetupResponse:
    """Sign-in for a role that must use MFA but has none yet: create the authenticator secret."""
    _limit_by_ip(request)
    return MfaSetupResponse(**await service.start_mfa_enrolment(data.mfa_token))


@router.post("/auth/mfa/enrol/complete/", response_model=MfaEnrolCompleteResponse)
async def mfa_enrol_complete(
    data: MfaVerifyRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> MfaEnrolCompleteResponse:
    """Confirm the first code, turn MFA on, sign in and hand out the recovery codes once."""
    _limit_by_ip(request)
    return await service.complete_mfa_enrolment(data.mfa_token, data.code)


@router.post("/auth/mfa/webauthn/options/", response_model=PasskeyOptionsResponse)
async def mfa_passkey_options(
    data: PasskeyLoginOptionsRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> PasskeyOptionsResponse:
    """Second sign-in step with a passkey: the challenge for the browser."""
    _limit_by_ip(request)
    return PasskeyOptionsResponse(**await service.passkey_login_options(data.mfa_token, request))


@router.post("/auth/mfa/webauthn/verify/", response_model=TokenResponse)
async def mfa_passkey_verify(
    data: PasskeyLoginVerifyRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    _limit_by_ip(request)
    return await service.verify_mfa_passkey(data.mfa_token, data.state, data.credential, request)


@router.get("/me/mfa/passkeys/", response_model=PasskeyListResponse)
async def my_passkeys(user_id: CurrentUserId, session: SessionDep) -> PasskeyListResponse:
    """The caller's passkeys, all of them (at most ``webauthn.MAX_PASSKEYS``)."""
    from app.modules.users import webauthn as _wa

    items = [PasskeyResponse.model_validate(c) for c in await _wa.list_passkeys(session, uuid.UUID(user_id))]
    return PasskeyListResponse(items=items, total=len(items))


@router.post("/me/mfa/passkeys/options/", response_model=PasskeyOptionsResponse)
async def my_passkey_options(
    data: MfaStepUpRequest, request: Request, user_id: CurrentUserId, session: SessionDep, settings: SettingsDep
) -> PasskeyOptionsResponse:
    """Start adding a passkey: needs the password, and an existing factor when the account has one."""
    from app.modules.users import webauthn as _wa

    _limit_step_up(request, user_id)
    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    return PasskeyOptionsResponse(**await _wa.registration_options(session, settings, request, user, data))


@router.post("/me/mfa/step-up/options/", response_model=PasskeyOptionsResponse)
async def my_step_up_options(
    request: Request, user_id: CurrentUserId, session: SessionDep, settings: SettingsDep
) -> PasskeyOptionsResponse:
    """The challenge for confirming a factor change with an existing passkey."""
    from app.modules.users import webauthn as _wa

    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    return PasskeyOptionsResponse(
        **await _wa.authentication_options(session, settings, request, user, purpose="step_up")
    )


@router.post("/me/mfa/passkeys/", response_model=PasskeyRegisterResponse)
async def my_passkey_register(
    data: PasskeyRegisterRequest,
    request: Request,
    user_id: CurrentUserId,
    session: SessionDep,
    settings: SettingsDep,
) -> PasskeyRegisterResponse:
    """Store a passkey; the first factor on an account also returns its recovery codes (shown once)."""
    from app.modules.users import webauthn as _wa

    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    codes = await _wa.register(
        session, settings, request, user, state=data.state, credential=data.credential, name=data.name
    )
    await session.commit()
    return PasskeyRegisterResponse(recovery_codes=codes or [])


@router.post("/me/mfa/passkeys/{passkey_id}/delete/", status_code=status.HTTP_204_NO_CONTENT)
async def my_passkey_delete(
    passkey_id: uuid.UUID,
    data: MfaStepUpRequest,
    request: Request,
    user_id: CurrentUserId,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    """Remove a passkey; needs the password and any factor. Removing the last one also drops the recovery codes."""
    from app.modules.users import webauthn as _wa

    _limit_step_up(request, user_id)
    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    await _wa.get_passkey(session, user.id, passkey_id)
    await _wa.step_up(session, settings, request, user, data)
    await _wa.delete_passkey(session, user.id, passkey_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/auth/mfa-policy/", response_model=MfaPolicy, dependencies=[Depends(RequireRole("admin"))])
async def get_mfa_policy(settings: SettingsDep) -> MfaPolicy:
    """Admin: which roles must use a second factor for password sign-in."""
    from app.modules.users import mfa as _mfa

    return MfaPolicy(required_roles=sorted(_mfa.required_roles(settings)))


@router.put("/auth/mfa-policy/", response_model=MfaPolicy, dependencies=[Depends(RequireRole("admin"))])
async def put_mfa_policy(body: MfaPolicy) -> MfaPolicy:
    from app.modules.users import mfa as _mfa

    return MfaPolicy(required_roles=sorted(_mfa.save_required_roles(list(body.required_roles))))


@router.get("/me/mfa/", response_model=MfaStatusResponse)
async def my_mfa_status(user_id: CurrentUserId, session: SessionDep, settings: SettingsDep) -> MfaStatusResponse:
    from app.modules.users import mfa as _mfa

    user = await session.get(User, uuid.UUID(user_id))
    row = await _mfa.get_mfa(session, uuid.UUID(user_id))
    locked = False
    if row is not None:
        try:
            _mfa.assert_not_locked(row)
        except HTTPException:
            locked = True
    from app.modules.users import webauthn as _wa

    passkeys = await _wa.passkey_count(session, uuid.UUID(user_id))
    return MfaStatusResponse(
        totp_enabled=_mfa.is_enabled(row),
        passkeys=passkeys,
        recovery_codes_left=len(row.recovery_code_hashes or []) if row is not None else 0,
        required=bool(user and user.role in _mfa.required_roles(settings)),
        locked=locked,
    )


@router.post("/me/mfa/totp/setup/", response_model=MfaSetupResponse)
async def my_mfa_setup(
    data: MfaStepUpRequest, request: Request, user_id: CurrentUserId, session: SessionDep, settings: SettingsDep
) -> MfaSetupResponse:
    """Create a new authenticator secret; it takes effect only after a code confirms it.

    Needs the password, and an existing factor when the account has one.
    """
    from app.modules.users import mfa as _mfa
    from app.modules.users import webauthn as _wa

    _limit_step_up(request, user_id)
    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    if _mfa.is_enabled(await _mfa.get_mfa(session, user.id)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "auth.mfa_already_enabled", "message": "Turn the authenticator off first."},
        )
    await _wa.step_up(session, settings, request, user, data)
    out = await _mfa.begin_totp_setup(session, user)
    await session.commit()
    return MfaSetupResponse(**out)


@router.post("/me/mfa/totp/enable/", response_model=MfaRecoveryCodesResponse)
async def my_mfa_enable(data: MfaCodeRequest, user_id: CurrentUserId, session: SessionDep) -> MfaRecoveryCodesResponse:
    """Confirm the first code. Recovery codes come back only when the account has none left to keep."""
    from app.modules.users import mfa as _mfa
    from app.modules.users import webauthn as _wa

    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    keep = await _wa.passkey_count(session, user.id) > 0
    try:
        codes = await _mfa.confirm_totp_setup(session, user, data.code, keep_recovery=keep)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            # The web client reads a 401 as an ended session.
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
        raise
    await session.commit()
    return MfaRecoveryCodesResponse(recovery_codes=codes)


@router.post("/me/mfa/totp/disable/", status_code=status.HTTP_204_NO_CONTENT)
async def my_mfa_disable(
    data: MfaStepUpRequest, request: Request, user_id: CurrentUserId, session: SessionDep, settings: SettingsDep
) -> Response:
    """Turn the authenticator off; needs the password and a current code, recovery code or passkey."""
    from app.modules.users import mfa as _mfa
    from app.modules.users import webauthn as _wa

    _limit_step_up(request, user_id)
    user = await session.get(User, uuid.UUID(user_id))
    row = await _mfa.get_mfa(session, uuid.UUID(user_id))
    if user is None or not _mfa.is_enabled(row):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "auth.mfa_not_enabled"})
    await _wa.step_up(session, settings, request, user, data)
    row = await _mfa.lock_mfa(session, user.id)
    await _mfa.disable(session, row, keep_recovery=await _wa.passkey_count(session, user.id) > 0)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/me/mfa/recovery-codes/", response_model=MfaRecoveryCodesResponse)
async def my_mfa_recovery_codes(
    data: MfaStepUpRequest, request: Request, user_id: CurrentUserId, session: SessionDep, settings: SettingsDep
) -> MfaRecoveryCodesResponse:
    """Replace every recovery code; needs the password and a current authenticator code or passkey."""
    from app.modules.users import mfa as _mfa
    from app.modules.users import webauthn as _wa

    _limit_step_up(request, user_id)
    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    if not await _wa.step_up(session, settings, request, user, data, allow_recovery=False):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "auth.mfa_not_enabled"})
    row = await _mfa.lock_mfa(session, user.id)
    codes = await _mfa.regenerate_recovery_codes(session, row)
    await session.commit()
    return MfaRecoveryCodesResponse(recovery_codes=codes)


@router.post(
    "/{target_user_id}/mfa/reset/",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequireRole("admin"))],
)
async def admin_mfa_reset(target_user_id: uuid.UUID, session: SessionDep) -> Response:
    """Admin: clear a user's second factor (lost phone and codes). Their next sign-in enrols again if required."""
    from sqlalchemy import delete

    from app.modules.users import mfa as _mfa
    from app.modules.users.models import UserWebAuthnCredential

    if await session.get(User, target_user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "users.not_found"})
    # Waits for a factor change in progress, so nothing it adds outlives the reset.
    await _mfa.disable(session, await _mfa.lock_mfa(session, target_user_id))
    await session.execute(delete(UserWebAuthnCredential).where(UserWebAuthnCredential.user_id == target_user_id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── OIDC / Keycloak authentication ─────────────────────────────────────────


@router.get("/auth/registration/")
async def registration_status(service: UserService = Depends(_get_service)) -> dict[str, Any]:
    """Public: whether self-registration is open, so the login page can hide "Create account"."""
    return await service.registration_status()


@router.get("/auth/email-status/", dependencies=[Depends(RequireRole("admin"))])
async def email_status() -> dict[str, Any]:
    """Admin only: can this server deliver e-mail, and if not, what to set."""
    from app.config import get_settings
    from app.core.email.service import EMAIL_SETUP_DOC, diagnose_email_config, email_delivery_enabled

    settings = get_settings()
    problem = diagnose_email_config(settings)
    return {
        "configured": email_delivery_enabled(settings) and problem is None,
        "backend": settings.email_backend,
        "problem": problem,
        "setup_doc": EMAIL_SETUP_DOC,
    }


@router.get("/auth/oidc/config/")
async def oidc_config() -> dict:
    """Return OIDC configuration for the frontend login page.

    When OIDC is disabled, returns ``{"enabled": false}`` so the frontend
    can hide the SSO button. The authorization endpoint is resolved from
    the provider's discovery document, so any compliant provider works.
    """
    from app.config import get_settings
    from app.modules.users.oidc import get_discovery

    s = get_settings()
    if not s.oidc_enabled or not s.oidc_issuer_url:
        return {"enabled": False}
    disc = await get_discovery(s.oidc_issuer_url)
    return {
        "enabled": True,
        "issuer_url": s.oidc_issuer_url,
        "authorization_endpoint": disc["authorization_endpoint"],
        "client_id": s.oidc_client_id,
        "scopes": s.oidc_scopes,
        "pkce": True,
    }


@router.post("/auth/oidc/callback/", response_model=TokenResponse)
async def oidc_callback(
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Exchange an OIDC authorization code for local JWT tokens.

    The frontend sends the user to the provider with ``state``, ``nonce`` and
    a PKCE challenge, checks ``state`` on return, and POSTs ``code``,
    ``code_verifier`` and ``nonce`` here. This endpoint exchanges the code,
    verifies the ID token (JWKS signature, iss, aud, exp, nonce), reads roles
    from the configured claims and issues local JWT tokens.
    """
    import httpx

    from app.config import get_settings
    from app.modules.users import oidc

    s = get_settings()
    if not s.oidc_enabled:
        raise HTTPException(status_code=400, detail="OIDC authentication is not enabled.")

    body = await request.json()
    code = body.get("code", "")
    redirect_uri = body.get("redirect_uri", "")
    code_verifier = body.get("code_verifier", "")
    nonce = body.get("nonce", "")
    if not code:
        raise HTTPException(status_code=400, detail="Authorization code is required.")
    if not nonce:
        raise HTTPException(status_code=400, detail="Nonce is required.")

    disc = await oidc.get_discovery(s.oidc_issuer_url)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": s.oidc_client_id,
    }
    if s.oidc_client_secret:
        form["client_secret"] = s.oidc_client_secret
    if code_verifier:
        form["code_verifier"] = code_verifier
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            token_resp = await client.post(disc["token_endpoint"], data=form)
            if token_resp.status_code != 200:
                raise oidc.oidc_error(401, "token_exchange_failed", "OIDC token exchange failed.")
            tokens = token_resp.json()
            if not tokens.get("id_token"):
                raise oidc.oidc_error(401, "invalid_id_token", "OIDC provider returned no ID token.")
            claims = await oidc.verify_id_token(
                tokens["id_token"], discovery=disc, client_id=s.oidc_client_id, nonce=nonce
            )
            userinfo: dict = {}
            if disc.get("userinfo_endpoint") and tokens.get("access_token"):
                ui_resp = await client.get(
                    disc["userinfo_endpoint"],
                    headers={"Authorization": f"Bearer {tokens['access_token']}"},
                )
                if ui_resp.status_code == 200:
                    userinfo = ui_resp.json()
                    if userinfo.get("sub") != claims.get("sub"):
                        userinfo = {}  # OIDC Core 5.3.2: mismatched sub must not be used
    except httpx.HTTPError as exc:
        raise oidc.oidc_error(502, "provider_unreachable", "Could not reach OIDC provider.") from exc

    sub = claims.get("sub", "")
    # Entra may omit "email" for accounts without a mailbox; preferred_username is the UPN.
    email = (
        claims.get("email")
        or userinfo.get("email")
        or (claims.get("preferred_username") if "@" in str(claims.get("preferred_username", "")) else "")
    )
    name = claims.get("name") or userinfo.get("name") or claims.get("preferred_username", "")
    if not sub or not email:
        raise oidc.oidc_error(400, "missing_claims", "OIDC provider did not return sub or email.")

    groups = oidc.extract_groups(s.oidc_role_claims, claims, userinfo)
    role_from_groups = oidc.resolve_role(groups, s.oidc_group_role_map)
    raw_verified = claims.get("email_verified", userinfo.get("email_verified"))
    email_verified = oidc.claim_flag(raw_verified)

    return await service.oidc_login(
        oidc_sub=sub,
        oidc_issuer=s.oidc_issuer_url,
        email=email,
        full_name=name,
        auto_create=s.oidc_auto_create_users,
        role_from_groups=role_from_groups,
        default_role=s.oidc_default_role,
        email_verified=email_verified,
    )


# ── Desktop first-run / bootstrap ───────────────────────────────────────────

# These two endpoints are mounted at ``/api/v1/auth/`` (NOT
# ``/api/v1/users/auth/``) so they sit on a short, stable, app-level auth path
# the desktop shell can call without knowing the users-module mount point. The
# module loader only auto-mounts the module ``router`` (at ``/api/v1/users``),
# so these live on a dedicated ``desktop_auth_router`` that ``app.main``
# explicitly includes at the ``/api/v1/auth`` prefix.
desktop_auth_router = APIRouter(tags=["auth"])


def _is_loopback_request(request: Request) -> bool:
    """Return True when the request originates from the local loopback.

    The check itself lives in ``app.core.loopback`` because the desktop
    shutdown endpoint guards itself with the same question, and a security
    guard kept in two copies is one that can be right in one of them.
    """
    from app.core.loopback import is_loopback_request

    return is_loopback_request(request)


@desktop_auth_router.get("/first-run/", response_model=FirstRunResponse)
@desktop_auth_router.get("/first-run", response_model=FirstRunResponse, include_in_schema=False)
async def first_run(
    service: UserService = Depends(_get_service),
) -> FirstRunResponse:
    """Report desktop first-run status. Public, no auth, never errors.

    The desktop shell calls this on the ``/login`` route to decide whether to
    silently auto-provision and log in the local workspace owner. Any failure
    degrades gracefully to ``desktop_mode=False`` / ``fresh_install=False`` so
    the client simply shows the normal login form.
    """
    from app.config import desktop_mode

    is_desktop = desktop_mode()
    try:
        return await service.first_run_status(is_desktop=is_desktop)
    except Exception:  # noqa: BLE001 - this endpoint must never error
        try:
            from app.core.demo_login import demo_login_enabled
            from app.core.demo_seed import seed_demo_enabled

            demo_enabled = seed_demo_enabled() and demo_login_enabled()
        except Exception:  # noqa: BLE001 - degrade to the safe default
            demo_enabled = True
        return FirstRunResponse(
            desktop_mode=is_desktop,
            fresh_install=False,
            has_local_account=False,
            onboarding_completed=None,
            demo_enabled=demo_enabled,
        )


@desktop_auth_router.post("/desktop-bootstrap/", response_model=TokenResponse)
@desktop_auth_router.post("/desktop-bootstrap", response_model=TokenResponse, include_in_schema=False)
async def desktop_bootstrap(
    request: Request,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Auto-provision / re-authenticate the local desktop workspace owner.

    Guards (all return 403 with a clear detail string when violated):
      * the backend must be running in desktop mode (sidecar / frozen),
      * the request must originate from the loopback interface,
      * the workspace must be a fresh install OR already have the local owner
        (never lets a caller into a workspace that has real registered users
        but no local owner).

    On success returns the exact same token shape as ``POST /auth/login``.
    """
    from app.config import desktop_mode

    if not desktop_mode():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Desktop bootstrap is only available in the desktop app.",
        )

    if not _is_loopback_request(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Desktop bootstrap is only available from the local machine.",
        )

    status_ = await service.first_run_status(is_desktop=True)
    if not (status_.fresh_install or status_.has_local_account):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Desktop bootstrap is not allowed: this workspace already has registered users.",
        )

    return await service.desktop_bootstrap()


@router.post("/auth/forgot-password/", response_model=ForgotPasswordResponse)
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    service: UserService = Depends(_get_service),
) -> ForgotPasswordResponse:
    """Request a password reset token. Rate-limited per IP.

    Always returns a success message to prevent email enumeration.
    The token is never included in the HTTP response.
    """
    client_ip = client_identifier(request)
    allowed, _remaining = login_limiter.is_allowed(f"pwd_{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )
    return await service.forgot_password(data, background)


@router.post("/auth/reset-password/", response_model=ResetPasswordResponse)
async def reset_password(
    data: ResetPasswordRequest,
    service: UserService = Depends(_get_service),
) -> ResetPasswordResponse:
    """Reset password using a valid reset token."""
    return await service.reset_password(data)


class VerifyEmailRequest(BaseModel):
    """Body of the sign-up confirmation call; the token comes from the emailed link."""

    token: str = Field(..., min_length=1, max_length=4096)


@router.post("/auth/verify-email/")
@router.post("/auth/verify-email", include_in_schema=False)
async def verify_email(
    data: VerifyEmailRequest,
    request: Request,
    service: UserService = Depends(_get_service),
) -> dict[str, Any]:
    """Activate a self-registered account from its confirmation link. Rate-limited per IP."""
    allowed, _remaining = login_limiter.is_allowed(f"verify_{client_identifier(request)}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )
    user = await service.verify_email(data.token)
    return {"verified": True, "email": user.email}


# ── Current user ───────────────────────────────────────────────────────────


@router.get("/me/", response_model=UserMeResponse)
@router.get("/me", response_model=UserMeResponse, include_in_schema=False)
async def get_me(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserMeResponse:
    """Get current user profile with permissions.

    BUG-API01: the bare-path ``/me`` (no trailing slash) is registered alongside
    ``/me/`` so requests against ``GET /api/v1/users/me`` resolve to "current
    user" instead of falling through to ``/{user_id}`` and 422-failing UUID
    parsing on the literal ``"me"``. Both must be declared *before* the
    ``/{user_id}`` route - FastAPI matches in source order.
    """
    from app.core.permissions import permission_registry

    user = await service.get_user(uuid.UUID(user_id))
    permissions = permission_registry.get_role_permissions(user.role)
    return UserMeResponse(
        **UserResponse.model_validate(user).model_dump(),
        permissions=permissions,
    )


@router.patch("/me/", response_model=UserResponse)
async def update_me(
    data: UserUpdate,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Update current user profile."""
    _check_locale_and_timezone(data.locale, data.timezone)
    fields = data.model_dump(exclude_unset=True)

    # Map schema field 'metadata' to model column 'metadata_'. The
    # self-service profile update must NOT be able to clobber the whole
    # metadata blob: it holds admin-managed and security-relevant keys
    # (per-module access, desktop-owner flag, registration audit). Merge the
    # user-supplied keys onto the existing blob and strip the protected ones
    # so a user PATCHing /me cannot wipe admin-set module_access or grant
    # themselves local_desktop.
    if "metadata" in fields:
        incoming = fields.pop("metadata") or {}
        _protected = {
            "module_access",
            "module_preferences",
            "local_desktop",
            "registration",
            "custom_role_name",
        }
        existing_user = await service.get_user(uuid.UUID(user_id))
        merged = dict(getattr(existing_user, "metadata_", None) or {})
        for key, value in incoming.items():
            if key in _protected:
                continue
            merged[key] = value
        fields["metadata_"] = merged

    user = await service.update_profile(uuid.UUID(user_id), **fields)
    return UserResponse.model_validate(user)


@router.post("/me/avatar/", response_model=UserResponse)
@router.put("/me/avatar/", response_model=UserResponse, include_in_schema=False)
async def upload_my_avatar(
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Upload or replace the caller's profile photo (PNG, JPEG or WebP, max 2 MB)."""
    from app.modules.users.avatar import MAX_AVATAR_BYTES, AvatarValidationError

    data = await file.read(MAX_AVATAR_BYTES + 1)
    try:
        user = await service.set_avatar(uuid.UUID(user_id), data, file.content_type)
    except AvatarValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"rule": exc.rule, "message": exc.message},
        ) from exc
    return UserResponse.model_validate(user)


@router.get("/me/avatar/")
async def get_my_avatar(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> Response:
    """Serve the caller's profile photo as a 256 px PNG."""
    data = await service.read_avatar(uuid.UUID(user_id))
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/me/avatar/", response_model=UserResponse)
async def delete_my_avatar(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Remove the caller's profile photo."""
    user = await service.remove_avatar(uuid.UUID(user_id))
    return UserResponse.model_validate(user)


@router.post("/me/change-password/", response_model=TokenResponse)
async def change_password(
    data: ChangePasswordRequest,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> TokenResponse:
    """Change current user's password and return fresh JWT tokens.

    After a successful password change the old tokens are invalidated
    (via ``password_changed_at``).  The response contains a new token
    pair so the client can stay authenticated without a forced re-login.
    """
    return await service.change_password(uuid.UUID(user_id), data)


@router.get("/me/sessions/", response_model=SessionListResponse)
@router.get("/me/sessions", response_model=SessionListResponse, include_in_schema=False)
async def list_my_sessions(
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> SessionListResponse:
    """List the caller's own login sessions, newest first.

    Self-service only: the owner comes from the caller's own token and the
    route takes no user id, so this can never list somebody else's sessions.
    Needs no permission beyond being authenticated, for the same reason
    changing your own password needs none.

    Sessions that have already expired are omitted; revoked ones are kept, so
    ending a session shows up as ended rather than as a row that vanished.

    ``current`` is computed here rather than in the service, because it is a
    property of the request and not of the row: the same session is current to
    the device holding it and not current to every other device listing it.
    """
    caller_sid = payload.get("sid")
    sessions = await service.list_sessions(uuid.UUID(user_id))
    items = [
        SessionResponse(
            sid=s.sid,
            created_at=s.created_at,
            expires_at=s.expires_at,
            last_used_at=s.last_used_at,
            revoked_at=s.revoked_at,
            # ``caller_sid`` is None for a token minted before sessions
            # existed. ``None == s.sid`` is False for every row, which is the
            # honest answer: such a token belongs to no row on file.
            current=s.sid == caller_sid,
        )
        for s in sessions
    ]
    return SessionListResponse(items=items, total=len(items), offset=0, limit=len(items))


@router.delete("/me/sessions/{sid}/", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/me/sessions/{sid}", status_code=status.HTTP_204_NO_CONTENT, include_in_schema=False)
async def revoke_my_session(
    sid: str,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> None:
    """Sign out one of the caller's own sessions, leaving the others alone.

    This is the point of the whole mechanism: before it, the only way to end a
    session was to change the password, which ends every session the person
    has, on every device. Now the laptop left in a hotel can be signed out
    from the phone.

    The owner is taken from the caller's token and never from the path, and
    the service scopes its write by both, so quoting somebody else's session
    id gets a 404 rather than ending their session. A session id that does not
    exist and one that belongs to another user answer identically on purpose,
    so this route cannot be used to find out which session ids are real.

    Revoking the session the caller is currently using is allowed and simply
    signs them out, which is what "sign out everywhere else, including here"
    has to mean.
    """
    await service.revoke_session(uuid.UUID(user_id), sid)


@router.delete("/me/", response_model=DeleteAccountResponse)
@router.delete("/me", response_model=DeleteAccountResponse, include_in_schema=False)
async def delete_me(
    data: DeleteAccountRequest,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> DeleteAccountResponse:
    """Erase the current user's own account (GDPR Art. 17, right to erasure).

    Self-service only: it always targets the authenticated caller (``user_id``
    comes from the token, the body has no id), so a caller can never erase
    another user through this route.

    The request body must confirm intent so an account is never erased by
    accident or by a replayed token alone: a password account re-supplies its
    ``current_password``; a passwordless / SSO account types ``DELETE`` into
    ``confirm``. A bad confirmation returns 400.

    Erasure anonymises the row in place rather than hard-deleting it, so the
    user's projects and audit/activity history keep resolving while every
    personal field is nulled, the password hash is invalidated, all API keys
    are revoked and the account can no longer log in. The last active admin of
    a workspace cannot erase itself (409) so the workspace is never orphaned.

    Declared before the ``/{user_id}`` admin routes so ``DELETE /users/me``
    resolves here and not as a UUID-path 422 on the literal ``"me"``.
    """
    await service.erase_account(uuid.UUID(user_id), data)
    return DeleteAccountResponse()


# ── Regional Preferences ──────────────────────────────────────────────────


@router.get("/me/preferences/", response_model=UserPreferencesResponse)
async def get_my_preferences(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserPreferencesResponse:
    """Get current user's regional preferences."""
    user = await service.get_user(uuid.UUID(user_id))
    return UserPreferencesResponse.model_validate(user)


@router.patch("/me/preferences/", response_model=UserPreferencesResponse)
async def update_my_preferences(
    data: UserPreferencesUpdate,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserPreferencesResponse:
    """Update current user's regional preferences."""
    _check_locale_and_timezone(timezone=data.timezone)
    user = await service.update_preferences(uuid.UUID(user_id), data)
    return UserPreferencesResponse.model_validate(user)


# ── API Keys ───────────────────────────────────────────────────────────────


@router.get(
    "/me/api-keys/scopes/",
    response_model=list[APIScope],
    tags=["Partner API"],
    summary="List the scopes an API key can carry",
)
async def list_api_key_scopes(user_id: CurrentUserId) -> list[APIScope]:
    """Scope catalogue generated from the permission registry.

    Each scope is a permission name. A key's scopes only narrow what its
    owner's role already allows; an empty list keeps the owner's full authority.
    """
    return [APIScope(**row) for row in key_rules.scope_catalogue()]


@router.get("/me/api-keys/", response_model=list[APIKeyResponse], tags=["Partner API"])
async def list_my_api_keys(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> list[APIKeyResponse]:
    """List current user's API keys."""
    keys = await service.list_api_keys(uuid.UUID(user_id))
    return [APIKeyResponse.model_validate(k) for k in keys]


@router.post("/me/api-keys/", response_model=APIKeyCreatedResponse, status_code=201, tags=["Partner API"])
async def create_api_key(
    data: APIKeyCreate,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> APIKeyCreatedResponse:
    """Create a new API key. The full key is shown only in this response."""
    return await service.create_api_key(uuid.UUID(user_id), data)


@router.post(
    "/me/api-keys/{key_id}/rotate/",
    response_model=APIKeyCreatedResponse,
    status_code=201,
    tags=["Partner API"],
    summary="Rotate an API key",
)
async def rotate_api_key(
    key_id: uuid.UUID,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> APIKeyCreatedResponse:
    """Issue a replacement key with the same name, scopes and limits.

    The old key keeps working for 24 hours (or until its own earlier expiry)
    so clients can switch over. The new key is returned once, in this response.
    404 if the key is not yours, 409 if it is revoked, expired or already rotated.
    """
    return await service.rotate_api_key(uuid.UUID(user_id), key_id)


@router.delete("/me/api-keys/{key_id}", status_code=204, tags=["Partner API"])
async def revoke_api_key(
    key_id: uuid.UUID,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> None:
    """Revoke (deactivate) an API key."""
    await service.revoke_api_key(uuid.UUID(user_id), key_id)


# ── Module Preferences ────────────────────────────────────────────────────


def _unblock_granted(metadata: dict[str, Any], modules: list[str]) -> dict[str, Any]:
    """Switch on, in the solution-package state, modules an admin just granted.

    Without this the package gate kept answering ``module_disabled`` for a module the
    Modules or access screens showed as on, because they write different keys.
    """
    from app.core import module_guard
    from app.core import solution_packages as sp

    metadata, switched = sp.unblock(metadata, modules)
    if switched:
        module_guard.invalidate_all()
    return metadata


@router.get("/me/module-preferences/", response_model=ModulePreferencesPayload)
async def get_module_preferences(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> ModulePreferencesPayload:
    """Get saved module visibility preferences for the current user."""
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    prefs: dict[str, bool] = metadata.get("module_preferences", {})
    return ModulePreferencesPayload(modules=prefs)


@router.patch("/me/module-preferences/", response_model=ModulePreferencesPayload)
async def save_module_preferences(
    data: ModulePreferencesPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> ModulePreferencesPayload:
    """Save module visibility preferences for the current user.

    Stores the mapping in the user's metadata JSON under key ``module_preferences``.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["module_preferences"] = data.modules
    metadata = _unblock_granted(metadata, [k for k, on in data.modules.items() if on])
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return ModulePreferencesPayload(modules=data.modules)


# ── Sidebar Preferences ───────────────────────────────────────────────────


@router.get("/me/sidebar-preferences/", response_model=SidebarPreferencesPayload)
async def get_sidebar_preferences(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> SidebarPreferencesPayload:
    """Get the current user's sidebar visibility preferences.

    Returns an empty list when the user has never customised the sidebar.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    raw = metadata.get("sidebar_hidden_modules")
    hidden = [r for r in raw if isinstance(r, str) and r.strip()] if isinstance(raw, list) else []
    return SidebarPreferencesPayload(hidden_modules=hidden)


@router.put("/me/sidebar-preferences/", response_model=SidebarPreferencesPayload)
async def save_sidebar_preferences(
    data: SidebarPreferencesPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> SidebarPreferencesPayload:
    """Upsert sidebar visibility preferences for the current user.

    Stores the hidden-route list in the user's ``metadata_`` JSON column under
    key ``sidebar_hidden_modules``. Sanitises the payload: trims whitespace,
    drops empties / duplicates, caps each route at 128 chars and the list at
    500 entries so a runaway client can't bloat the JSON column.
    """
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in data.hidden_modules:
        if not isinstance(raw, str):
            continue
        route = raw.strip()[:128]
        if route and route not in seen:
            seen.add(route)
            cleaned.append(route)
        if len(cleaned) >= 500:
            break

    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["sidebar_hidden_modules"] = cleaned
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return SidebarPreferencesPayload(hidden_modules=cleaned)


@router.get("/me/sidebar-layouts/", response_model=SidebarLayoutsPayload)
async def get_sidebar_layouts(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> SidebarLayoutsPayload:
    """List the current user's named sidebar layouts."""
    user = await service.get_user(uuid.UUID(user_id))
    return SidebarLayoutsPayload.model_validate({"layouts": read_layouts(user.metadata_)})


@router.put("/me/sidebar-layouts/", response_model=SidebarLayoutsPayload)
async def save_sidebar_layouts(
    data: SidebarLayoutsPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> SidebarLayoutsPayload:
    """Replace the current user's sidebar layouts.

    Names are trimmed, non-empty, at most 60 characters and unique per user;
    at most 20 layouts are kept. A broken rule answers 422 with a stable code.
    """
    try:
        cleaned = validate_layouts([item.model_dump() for item in data.layouts])
    except SidebarLayoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["sidebar_layouts"] = cleaned
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return SidebarLayoutsPayload.model_validate({"layouts": cleaned})


# ── Dashboard Layout ──────────────────────────────────────────────────────


def _sanitise_widget_ids(raw_list: object) -> list[str]:
    """Trim, drop empties / non-strings / duplicates, cap each id at 64 chars.

    The widget registry today has ~22 ids; we cap the list at 200 entries
    to leave room for future widgets while making sure a runaway client
    can't bloat the JSON column.
    """
    if not isinstance(raw_list, list):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in raw_list:
        if not isinstance(raw, str):
            continue
        wid = raw.strip()[:64]
        if wid and wid not in seen:
            seen.add(wid)
            cleaned.append(wid)
        if len(cleaned) >= 200:
            break
    return cleaned


@router.get("/me/dashboard-layout/", response_model=DashboardLayoutPayload)
async def get_dashboard_layout(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> DashboardLayoutPayload:
    """Get the current user's dashboard widget layout.

    Returns ``{order: [], hidden: []}`` (defaults) when the user has never
    customised the dashboard - the client's ``reconcileOrder`` helper then
    falls back to the canonical registry order.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    layout: dict[str, Any] = metadata.get("dashboard_layout") or {}
    return DashboardLayoutPayload(
        order=_sanitise_widget_ids(layout.get("order", [])),
        hidden=_sanitise_widget_ids(layout.get("hidden", [])),
    )


@router.put("/me/dashboard-layout/", response_model=DashboardLayoutPayload)
async def save_dashboard_layout(
    data: DashboardLayoutPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> DashboardLayoutPayload:
    """Upsert the current user's dashboard widget layout.

    Stores ``{order, hidden}`` in the user's ``metadata_`` JSON column under
    key ``dashboard_layout``. Sanitises both lists: trims, drops empties /
    duplicates / non-strings, caps each id at 64 chars and the list at 200
    entries so a runaway client can't bloat the JSON column.

    Pydantic enforces ``list[str]`` at the schema boundary - non-list bodies
    or non-string array items 422 before reaching this handler.
    """
    cleaned_order = _sanitise_widget_ids(data.order)
    cleaned_hidden = _sanitise_widget_ids(data.hidden)

    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["dashboard_layout"] = {
        "order": cleaned_order,
        "hidden": cleaned_hidden,
    }
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return DashboardLayoutPayload(order=cleaned_order, hidden=cleaned_hidden)


# ── Tour State ────────────────────────────────────────────────────────────


# Mirror of ``TourId`` from frontend/src/shared/ui/ProductTour.tsx. Tours
# outside this whitelist are silently dropped on PUT so a typo / a
# malicious client can't pollute the JSON column with arbitrary keys.
_KNOWN_TOUR_IDS: frozenset[str] = frozenset(
    {
        "global",
        "boq",
        "accommodation",
        "bim",
        "geo",
        "propdev",
        "dashboard",
        "welcome",
    },
)


def _sanitise_tour_state(raw: object) -> dict[str, dict[str, str | None]]:
    """Clean the inbound tour-state map.

    Drops unknown tour ids; trims/caps ISO-8601 strings at 40 chars; coerces
    bad shapes to ``None``. Returns a plain dict so it can be JSON-serialised
    directly into ``metadata_``.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str | None]] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        tour_id = key.strip()[:64]
        if tour_id not in _KNOWN_TOUR_IDS:
            continue
        if not isinstance(value, dict):
            continue
        dismissed = value.get("dismissed_at")
        completed = value.get("completed_at")
        out[tour_id] = {
            "dismissed_at": (str(dismissed)[:40] if isinstance(dismissed, str) and dismissed.strip() else None),
            "completed_at": (str(completed)[:40] if isinstance(completed, str) and completed.strip() else None),
        }
    return out


@router.get("/me/tour-state/", response_model=TourStatePayload)
async def get_tour_state(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> TourStatePayload:
    """Get the current user's per-tour dismiss / completion state.

    Returns ``{"tours": {}}`` (defaults) when the user has never run a tour -
    ProductTour then falls back to the localStorage flag for first-login auto-
    open. Tours outside the canonical id set are filtered out on read so an
    obsolete tour id never leaks back to the client.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    stored = _sanitise_tour_state(metadata.get("tour_state"))
    return TourStatePayload(
        tours={tid: TourStateEntry(**entry) for tid, entry in stored.items()},
    )


@router.put("/me/tour-state/", response_model=TourStatePayload)
async def save_tour_state(
    data: TourStatePayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> TourStatePayload:
    """Upsert tour-state for the current user.

    Stores ``{tour_id: {dismissed_at, completed_at}}`` in the user's
    ``metadata_`` JSON column under key ``tour_state``. Sanitises the
    payload: drops unknown tour ids, caps each timestamp at 40 chars so a
    runaway client can't bloat the JSON column.

    IDOR posture: writes the row keyed by ``CurrentUserId`` only - the body
    has no ``user_id`` field, so a caller can never write to another user's
    tour state via this endpoint.
    """
    raw_tours = {
        tid: {
            "dismissed_at": entry.dismissed_at,
            "completed_at": entry.completed_at,
        }
        for tid, entry in data.tours.items()
    }
    cleaned = _sanitise_tour_state(raw_tours)

    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["tour_state"] = cleaned
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return TourStatePayload(
        tours={tid: TourStateEntry(**entry) for tid, entry in cleaned.items()},
    )


# ── Custom Units ──────────────────────────────────────────────────────────


@router.get("/me/custom-units/", response_model=CustomUnitsPayload)
async def get_custom_units(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> CustomUnitsPayload:
    """Get the user's saved custom unit catalogue."""
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    raw = metadata.get("custom_units", [])
    units = [str(u) for u in raw if isinstance(u, str) and u.strip()]
    return CustomUnitsPayload(units=units)


_CUSTOM_UNIT_MAX_LEN = 32
_CUSTOM_UNITS_MAX = 200


def _custom_unit_key(unit: str) -> str:
    """Identity key for a custom unit, shared with the BOQ unit registry."""
    try:
        from app.modules.boq.units import unit_identity_key
    except ImportError:  # BOQ module not installed: plain case-insensitive compare
        return unit.strip().casefold()
    return unit_identity_key(unit)


def _is_registry_unit(unit: str) -> bool:
    """True when the BOQ unit registry already offers ``unit`` to every user."""
    try:
        from app.modules.boq.units import is_registry_unit
    except ImportError:
        return False
    return is_registry_unit(unit)


def _merge_custom_units(existing: object, incoming: list[str]) -> list[str]:
    """Add the genuinely new units of ``incoming`` to ``existing``.

    Nothing already stored is removed or rewritten. An incoming unit is added
    only when it is not in the unit registry and no stored unit has the same
    identity key (so ``M3`` does not sit next to ``m3``). The first spelling
    seen is the one kept. Stored entries come first under the list cap, so a
    long request can never push out units the user already has.
    """
    merged: list[str] = []
    seen: set[str] = set()
    if isinstance(existing, list):
        for raw in existing:
            if not isinstance(raw, str) or not raw.strip():
                continue
            unit = raw.strip()[:_CUSTOM_UNIT_MAX_LEN]
            key = _custom_unit_key(unit)
            if key not in seen:
                seen.add(key)
                merged.append(unit)
    for raw in incoming:
        if len(merged) >= _CUSTOM_UNITS_MAX:
            break
        if not isinstance(raw, str):
            continue
        unit = raw.strip()[:_CUSTOM_UNIT_MAX_LEN]
        if not unit or _is_registry_unit(unit):
            continue
        key = _custom_unit_key(unit)
        if key not in seen:
            seen.add(key)
            merged.append(unit)
    return merged


@router.patch("/me/custom-units/", response_model=CustomUnitsPayload)
async def save_custom_units(
    data: CustomUnitsPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> CustomUnitsPayload:
    """Add units to the user's saved custom-unit catalogue.

    The PATCH is additive and idempotent: it never removes a stored unit.
    It used to replace the whole list with the body, and the client sent its
    own local copy, so two sessions under one login overwrote each other and
    a unit added in one was lost to the other's stale list. A body carrying
    the full old list is therefore still safe: units already stored are kept,
    and only units that are new (not in the unit registry, not already in the
    list by identity key) are appended. The response is the resulting list.

    Each unit is trimmed and capped at 32 chars, the list at 200 entries.
    No UI removes a custom unit today; a removal would need its own explicit
    operation rather than a smaller list sent here.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    merged = _merge_custom_units(metadata.get("custom_units", []), data.units)
    metadata["custom_units"] = merged
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return CustomUnitsPayload(units=merged)


# ── Module Info Blocks ────────────────────────────────────────────────────


def _sanitise_info_blocks(raw: object) -> dict[str, bool]:
    """Clean the inbound info-block map into ``{storageKey: collapsed}``.

    Drops non-string keys, trims and caps each key at 128 chars, coerces
    values to bool, and caps the map at 500 entries so a runaway client can't
    bloat the JSON column. Mirrors the sanitisation the sidebar and dashboard
    preference endpoints already apply.
    """
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, bool] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        storage_key = key.strip()[:128]
        if not storage_key:
            continue
        cleaned[storage_key] = bool(value)
        if len(cleaned) >= 500:
            break
    return cleaned


@router.get("/me/info-blocks/", response_model=InfoBlocksPayload)
async def get_info_blocks(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> InfoBlocksPayload:
    """Get the user's module info-card collapse state.

    Returns ``{"blocks": {}}`` when the user has never collapsed a card - the
    client then treats every card as expanded (the default) and falls back to
    any legacy per-browser localStorage flag for a one-time migration.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    return InfoBlocksPayload(blocks=_sanitise_info_blocks(metadata.get("info_blocks")))


@router.put("/me/info-blocks/", response_model=InfoBlocksPayload)
async def save_info_blocks(
    data: InfoBlocksPayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> InfoBlocksPayload:
    """Upsert the user's module info-card collapse state.

    Stores ``{storageKey: collapsed}`` in the user's ``metadata_`` JSON column
    under key ``info_blocks``. Sanitises the payload (trims keys, caps lengths,
    coerces values to bool) so a runaway client can't bloat the column.

    IDOR posture: writes the row keyed by ``CurrentUserId`` only - the body has
    no ``user_id`` field, so a caller can never write another user's state.
    """
    cleaned = _sanitise_info_blocks(data.blocks)
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    metadata["info_blocks"] = cleaned
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return InfoBlocksPayload(blocks=cleaned)


# ── Simple / Advanced view mode ───────────────────────────────────────────


@router.get("/me/view-mode/", response_model=ViewModePayload)
async def get_view_mode(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> ViewModePayload:
    """Get the Simple / Advanced menu mode the user chose, or ``null``."""
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    stored = metadata.get("view_mode")
    return ViewModePayload(mode=stored if stored in ("simple", "advanced") else None)


@router.put("/me/view-mode/", response_model=ViewModePayload)
async def save_view_mode(
    data: ViewModePayload,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> ViewModePayload:
    """Record the user's Simple / Advanced choice so it follows the login.

    ``null`` clears the choice, which hands the menu back to the default the
    client derives from the company profile. Keyed by ``CurrentUserId`` only.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    if data.mode is None:
        metadata.pop("view_mode", None)
    else:
        metadata["view_mode"] = data.mode
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)
    return ViewModePayload(mode=data.mode)


# ── Onboarding ────────────────────────────────────────────────────────────────


@router.get("/me/onboarding/", response_model=OnboardingResponse)
async def get_onboarding(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> OnboardingResponse:
    """Get onboarding state for the current user."""
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = user.metadata_ or {}
    onboarding: dict[str, Any] = metadata.get("onboarding", {})
    return OnboardingResponse(
        completed=onboarding.get("completed", False),
        company_type=onboarding.get("company_type"),
        company_size=onboarding.get("company_size"),
        enabled_modules=onboarding.get("enabled_modules", []),
        interface_mode=onboarding.get("interface_mode"),
    )


@router.post("/me/onboarding/", response_model=OnboardingResponse)
async def save_onboarding(
    data: OnboardingRequest,
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> OnboardingResponse:
    """Save onboarding wizard choices.

    Stores the company type, enabled modules, and interface mode in the
    user's metadata JSON under the ``onboarding`` key.  Also syncs the
    chosen modules into ``module_preferences`` so the sidebar reflects
    the selection immediately.

    ``company_type`` is checked against the preset catalogue by the request
    schema, so an unknown profile is a 422 and never reaches storage. A null
    ``company_type`` is a module selection made without a profile and is
    saved exactly as sent.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    previous: dict[str, Any] = dict(metadata.get("onboarding") or {})

    # A client that does not send ``company_size`` says nothing about it, so
    # the stored answer stands. The wizard stopped asking for a team size and
    # the Modules page never did, and both used to wipe the size an account
    # had picked every time they saved a profile. An explicit null still
    # clears it.
    company_size = data.company_size if "company_size" in data.model_fields_set else previous.get("company_size")

    # "Full Enterprise" means the whole platform. Pin it to the backend's own
    # authoritative functional-module list rather than trusting whatever set the
    # client computed: if the client catalogue is even slightly behind the
    # server's module registry, the missing keys would be sent as "not chosen"
    # and ``modules_for`` would write an explicit False for them, silently
    # hiding live sidebar routes (BIM, Finance, CRM and the rest). Making the
    # server authoritative here closes that drift for good.
    from app.core.onboarding_presets import get_preset, get_size_preset, modules_for

    effective_modules = data.enabled_modules
    if data.company_type == "full_enterprise":
        full_enterprise = get_preset("full_enterprise")
        if full_enterprise is not None:
            effective_modules = list(full_enterprise.enabled_modules)
    elif data.company_type == "size_large":
        # "Large Enterprise" is the size-dimension twin of Full Enterprise: it
        # means the whole platform, so pin it to the server's authoritative
        # functional-module list for the same anti-drift reason as above.
        size_large = get_size_preset("size_large")
        if size_large is not None:
            effective_modules = list(size_large.enabled_modules)

    metadata["onboarding"] = {
        "company_type": data.company_type,
        "company_size": company_size,
        "enabled_modules": effective_modules,
        "interface_mode": data.interface_mode,
        "completed": data.completed,
    }

    # Also persist module preferences so the sidebar reflects the selection.
    # ``modules_for`` writes an explicit True/False for every known module and
    # forces core modules on, so a profile can never hide Projects/Settings/etc.
    #
    # Entries for modules the profiles do not govern (optional modules that bring
    # their own switch, e.g. the design editor link) are not part of the chosen
    # set. They keep the value the person gave them instead of being dropped.
    from app.core import onboarding_presets as _presets

    governed = set(_presets._ALL_MODULES)
    kept = {k: v for k, v in (metadata.get("module_preferences") or {}).items() if k not in governed}
    metadata["module_preferences"] = {**kept, **modules_for(effective_modules)}

    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)

    return OnboardingResponse(
        completed=data.completed,
        company_type=data.company_type,
        company_size=company_size,
        enabled_modules=effective_modules,
        interface_mode=data.interface_mode,
    )


@router.post("/me/onboarding/complete/", response_model=OnboardingResponse)
async def complete_onboarding(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> OnboardingResponse:
    """Flag onboarding as completed without rewriting the user's choices.

    Lightweight companion to ``save_onboarding``. The wizard calls this from
    every exit path that has no module selection to persist (skip, the
    "explore all modules" link, the apply-a-pack flow), so the per-user
    ``completed`` flag is set reliably on the server and the dashboard
    first-run redirect can trust it. Existing ``company_type`` /
    ``enabled_modules`` / ``interface_mode`` and the user's
    ``module_preferences`` are left untouched.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    onboarding: dict[str, Any] = dict(metadata.get("onboarding") or {})
    onboarding["completed"] = True
    metadata["onboarding"] = onboarding
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)

    return OnboardingResponse(
        completed=True,
        company_type=onboarding.get("company_type"),
        company_size=onboarding.get("company_size"),
        enabled_modules=onboarding.get("enabled_modules", []),
        interface_mode=onboarding.get("interface_mode"),
    )


@router.delete("/me/onboarding/complete/", response_model=OnboardingResponse)
async def reset_onboarding(
    user_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> OnboardingResponse:
    """Reset onboarding to incomplete so the wizard can be re-run.

    Called from the Settings "restart onboarding" action and from the
    update-welcome dialog's "re-run setup" button.  Clears the per-user
    ``completed`` flag on the server while leaving all other onboarding
    choices (company_type, enabled_modules, etc.) intact.
    """
    user = await service.get_user(uuid.UUID(user_id))
    metadata: dict[str, Any] = dict(user.metadata_ or {})
    onboarding: dict[str, Any] = dict(metadata.get("onboarding") or {})
    onboarding["completed"] = False
    metadata["onboarding"] = onboarding
    await service.update_profile(uuid.UUID(user_id), metadata_=metadata)

    return OnboardingResponse(
        completed=False,
        company_type=onboarding.get("company_type"),
        company_size=onboarding.get("company_size"),
        enabled_modules=onboarding.get("enabled_modules", []),
        interface_mode=onboarding.get("interface_mode"),
    )


@router.get("/onboarding-presets/")
async def get_onboarding_presets() -> list[dict[str, Any]]:
    """Return all available company-type presets for the onboarding wizard.

    Public endpoint (no auth required) - the presets are non-sensitive.
    """
    from app.core.onboarding_presets import get_all_presets

    return get_all_presets()


@router.get("/onboarding-presets/sizes/")
async def get_onboarding_size_presets() -> list[dict[str, Any]]:
    """Return all company-size presets for the onboarding wizard.

    Public endpoint (no auth required) - the presets are non-sensitive. A
    parallel dimension to ``/onboarding-presets/`` (company role): the size the
    user picks maps to the same ``module_preferences`` machinery, so the two
    endpoints share one response shape.
    """
    from app.core.onboarding_presets import get_all_size_presets

    return get_all_size_presets()


@router.get("/onboarding-presets/core/")
async def get_onboarding_core_modules() -> dict[str, Any]:
    """Return the module keys no company profile can switch off.

    Public endpoint (no auth required), same as its two siblings. The profile
    picker subtracts one preset's modules from another's to show what a switch
    actually changes, and without this list it reports the core keys that some
    presets re-list as gained or lost when nothing about them can move. The
    third sibling rather than a field on ``/onboarding-presets/`` so the array
    that endpoint returns keeps its shape.
    """
    from app.core.onboarding_presets import get_core_modules

    return {"core_modules": get_core_modules()}


# ── Admin: User management ─────────────────────────────────────────────────


def _guard_admin_scope(payload: dict[str, Any], *roles: str | None) -> None:
    """Only an administrator may create, promote, edit or erase an administrator.

    ``users.*`` permissions can be lowered in the matrix; without this a manager
    holding ``users.update`` could promote themselves to admin.
    """
    if "admin" in roles and str(payload.get("role", "")).lower() != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an administrator can manage administrator accounts",
        )


@router.post(
    "/",
    response_model=UserResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("users.create"))],
)
@router.post(
    "",
    response_model=UserResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("users.create"))],
    include_in_schema=False,
)
async def admin_create_user(
    data: AdminUserCreate,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Admin-only: create a user with an arbitrary role and active state.

    BUG-USERS-CREATE: distinct from ``/auth/register`` (open self-signup) so
    the admin can mint accounts in any role bypassing the
    "first-real-user-becomes-admin / subsequent users default to viewer"
    bootstrap policy. The ``AdminUserCreate`` schema enforces:
      - ``EmailStr`` email format,
      - password length >= 12 + the standard strong-password policy,
      - ``role`` constrained to a fixed Literal whitelist,
      - ``is_active`` defaulting to True (admin can opt for dormant).

    Anything else (e.g. ``role="god"``) is rejected by Pydantic with 422
    *before* it can reach the service layer.
    """
    _guard_admin_scope(payload, data.role)
    user = await service.admin_create(data)
    return UserResponse.model_validate(user)


@router.get(
    "/",
    response_model=list[UserResponse],
    dependencies=[Depends(RequirePermission("users.list"))],
)
async def list_users(
    viewer_id: CurrentUserId,
    service: UserService = Depends(_get_service),
    offset: int = Query(default=0, ge=0),
    # Directory/assignee pickers load the full active-user list in one call,
    # so the cap is generous (a hard 100 silently dropped assignees and made
    # ``?limit=200`` requests fail with 422). Rows are tiny; 500 covers any
    # realistic org without paging. Use ``offset`` for the rare larger directory.
    limit: int = Query(default=50, ge=1, le=500),
    is_active: bool | None = None,
) -> list[UserResponse]:
    """List all users (admin/manager only).

    Demo-mode privacy: when ``OE_DEMO_MODE=true`` is set in the environment
    (only on the public hosted demo), personal data is stripped from the
    response - first/last names are blanked and the email's local part is
    replaced with a hash. Only the email domain remains visible. This way
    the public demo can show registration counts without leaking PII from
    real users who signed up to try the product. The caller's own row stays
    real.
    """
    users, _ = await service.list_users(offset=offset, limit=limit, is_active=is_active)
    return [redact_model(UserResponse.model_validate(u), subject_id=u.id, viewer_id=viewer_id) for u in users]


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    dependencies=[Depends(RequirePermission("users.read"))],
)
async def get_user(
    user_id: uuid.UUID,
    viewer_id: CurrentUserId,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Get user by ID (admin/manager only).

    Redacted in demo mode exactly like the list, so fetching one record by id
    is not a way around the list's privacy.
    """
    user = await service.get_user(user_id)
    return redact_model(UserResponse.model_validate(user), subject_id=user.id, viewer_id=viewer_id)


@router.patch(
    "/{user_id}",
    response_model=UserResponse,
    dependencies=[Depends(RequirePermission("users.update"))],
)
async def update_user(
    user_id: uuid.UUID,
    data: UserAdminUpdate,
    viewer_id: CurrentUserId,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> UserResponse:
    """Update user (admin only). The echoed record is redacted in demo mode."""
    _check_locale_and_timezone(data.locale)
    fields = data.model_dump(exclude_unset=True)
    target = await service.get_user(user_id)
    _guard_admin_scope(payload, target.role, fields.get("role"))
    user = await service.update_profile(user_id, **fields)
    return redact_model(UserResponse.model_validate(user), subject_id=user.id, viewer_id=viewer_id)


@router.get(
    "/{user_id}/verification-link/",
    dependencies=[Depends(RequirePermission("users.update")), Depends(RequireRole("admin"))],
)
async def get_verification_link(
    user_id: uuid.UUID,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> dict[str, object]:
    """Admin-only: the confirmation link of a pending account, for when the email never arrived."""
    target = await service.get_user(user_id)
    _guard_admin_scope(payload, target.role)
    return await service.verification_link(user_id)


@router.delete(
    "/{user_id}/",
    status_code=204,
    dependencies=[Depends(RequirePermission("users.delete"))],
)
@router.delete(
    "/{user_id}",
    status_code=204,
    include_in_schema=False,
    dependencies=[Depends(RequirePermission("users.delete"))],
)
async def admin_delete_user(
    user_id: uuid.UUID,
    actor_id: CurrentUserId,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> None:
    """Admin-only: delete (erase) another user's account.

    Until now an administrator could only deactivate an account (``PATCH`` with
    ``is_active=false``); the row and its email stayed on the books. This erases
    the account the same way the self-service path does: the row is anonymised
    in place so the user's projects and history keep resolving, but every
    personal field is stripped, the password is invalidated, all API keys are
    revoked and the account can no longer log in (issue #272).

    Self-targeting is refused with 400 so an admin deletes their own account
    through ``DELETE /users/me`` (which keeps its password confirmation), and the
    last active admin of a workspace cannot be erased (409) so it is never left
    without an administrator. Declared after the ``/me`` routes so that literal
    path still resolves to self-deletion.
    """
    _guard_admin_scope(payload, (await service.get_user(user_id)).role)
    await service.admin_erase_account(uuid.UUID(actor_id), user_id)


class ModuleAccessLevel(BaseModel):
    """Per-module access level for a user."""

    visible: bool = True
    access: str = "edit"  # none | view | edit | full


class UserModuleAccessPayload(BaseModel):
    """Module access configuration for a user."""

    modules: dict[str, ModuleAccessLevel] = {}
    custom_role_name: str | None = None


@router.get(
    "/{user_id}/module-access/",
    response_model=UserModuleAccessPayload,
    dependencies=[Depends(RequirePermission("users.read"))],
)
async def get_user_module_access(
    user_id: uuid.UUID,
    service: UserService = Depends(_get_service),
) -> UserModuleAccessPayload:
    """Get per-module access settings for a user (admin/manager)."""
    user = await service.get_user(user_id)
    metadata = user.metadata_ if hasattr(user, "metadata_") else (user.metadata or {})
    access_data = metadata.get("module_access", {})
    custom_role = metadata.get("custom_role_name")
    modules = {}
    for mod_id, cfg in access_data.items():
        if isinstance(cfg, dict):
            modules[mod_id] = ModuleAccessLevel(**cfg)
        else:
            modules[mod_id] = ModuleAccessLevel(visible=bool(cfg))
    return UserModuleAccessPayload(modules=modules, custom_role_name=custom_role)


@router.patch(
    "/{user_id}/module-access/",
    response_model=UserModuleAccessPayload,
    dependencies=[Depends(RequirePermission("users.update"))],
)
async def set_user_module_access(
    user_id: uuid.UUID,
    data: UserModuleAccessPayload,
    payload: CurrentUserPayload,
    service: UserService = Depends(_get_service),
) -> UserModuleAccessPayload:
    """Set per-module access settings for a user (admin only).

    Also syncs module_preferences for sidebar visibility.
    """
    user = await service.get_user(user_id)
    _guard_admin_scope(payload, user.role)
    metadata = dict(user.metadata_ if hasattr(user, "metadata_") else (user.metadata or {}))
    # Store full access config
    access_data = {}
    module_prefs = {}
    for mod_id, cfg in data.modules.items():
        access_data[mod_id] = cfg.model_dump()
        module_prefs[mod_id] = cfg.visible
    metadata["module_access"] = access_data
    metadata["module_preferences"] = module_prefs
    granted = [m for m, cfg in data.modules.items() if cfg.visible and cfg.access != "none"]
    metadata = _unblock_granted(metadata, granted)
    if data.custom_role_name is not None:
        metadata["custom_role_name"] = data.custom_role_name
    previous_access = (user.metadata_ if hasattr(user, "metadata_") else (user.metadata or {})).get("module_access", {})
    await service.update_profile(user_id, metadata_=metadata)
    if previous_access != access_data:
        try:
            from app.core.audit_log import log_activity

            await log_activity(
                service.session,
                actor_id=None,
                entity_type="user",
                entity_id=str(user_id),
                action="module_access_changed",
                module="users",
                before_state={"module_access": previous_access},
                after_state={"module_access": access_data, "custom_role_name": metadata.get("custom_role_name")},
            )
        except Exception:
            import logging

            logging.getLogger(__name__).exception("Audit entry for module access change could not be written")
    return data
