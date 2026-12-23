# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠User Pydantic schemas for request/response validation."""

import ipaddress
import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.onboarding_presets import is_saveable_company_size, is_saveable_company_type


def _sanitize_name(name: str) -> str:
    """Strip HTML tags from a name to prevent XSS."""
    return re.sub(r"<[^>]+>", "", name).strip()


# A small set of common/leaked passwords to reject outright. Cheap defence
# against the most embarrassing weak passwords without bringing in a 100k+
# entry breach corpus. Stored lowercase for case-insensitive matching.
_COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "1234567890",
        "1234567",
        "qwerty123",
        "qwertyuiop",
        "qwerty12",
        "letmein",
        "letmein123",
        "admin123",
        "admin1234",
        "welcome1",
        "welcome123",
        "iloveyou",
        "monkey123",
        "abc12345",
        "abcd1234",
        "p@ssw0rd",
        "p@ssword",
        "passw0rd",
        "trustno1",
    }
)


def _validate_strong_password(value: str) -> str:
    """Reject weak passwords. Used by `UserCreate`, `ChangePasswordRequest`,
    and `ResetPasswordRequest` so the policy is consistent everywhere.

    Rules (intentionally lenient - strong enough to block trivial passwords
    without frustrating power users):
      - 8+ chars
      - Must contain at least one letter and at least one digit
      - Must not be in the common-passwords blacklist (case-insensitive)
    """
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters")
    if not any(ch.isalpha() for ch in value):
        raise ValueError("Password must contain at least one letter")
    if not any(ch.isdigit() for ch in value):
        raise ValueError("Password must contain at least one digit")
    if value.lower() in _COMMON_PASSWORDS:
        raise ValueError("Password is too common - please choose a stronger one")
    return value


# ── Auth ───────────────────────────────────────────────────────────────────


class LoginRequest(BaseModel):
    """User login request.

    No min_length on password - validation of password format before credential
    check would reveal the password policy to unauthenticated users.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class TokenResponse(BaseModel):
    """JWT token pair response."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class SessionResponse(BaseModel):
    """One of the caller's own login sessions.

    Carries no user agent, IP address or location. Those would make the list
    easier to recognise yourself in, and each is personal data with its own
    retention question, so none is collected until somebody decides that
    deliberately. Revoking a session does not need them.
    """

    model_config = ConfigDict(from_attributes=True)

    sid: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    # The one field that makes the list actionable. Without it five sessions
    # are five rows of timestamps and nobody can tell which one they are
    # sitting on, which is exactly the session they must not end; the real
    # request behind this feature is "end all of them except this one".
    #
    # Deliberately required rather than defaulting to False. A default would
    # make a caller that forgot to compute it return a list in which no
    # session is current - a confident wrong answer that reads as an ordinary
    # one, where a required field makes the omission a failure instead.
    #
    # False everywhere is still a legitimate answer: a token minted before
    # sessions existed carries no ``sid``, so it matches no row, and nothing
    # is marked current because nothing can be.
    current: bool


class SessionListResponse(BaseModel):
    """The caller's own sessions, as a page rather than a bare array.

    ``total`` matters more here than on an ordinary list. The action this
    feature exists for is "end every session except the one I am holding", and
    a caller that cannot tell a complete answer from a first page would end
    the sessions it was shown and believe it had ended all of them. The
    envelope is what makes that state reportable; the array could not say it.

    Not paginated at the query yet, so ``total`` is the length of ``items``
    and the page covers everything. Declared with the offset and limit anyway,
    because the field that has to be there on the day a limit is introduced is
    the one nobody remembers to add on that day.
    """

    items: list[SessionResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50


class RefreshRequest(BaseModel):
    """Refresh token request."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    refresh_token: str = Field(..., min_length=1, max_length=2048)


class FirstRunResponse(BaseModel):
    """Desktop first-run status (public, never errors).

    Drives the desktop shell's auto-login decision on the ``/login`` route.
    Every field is best-effort: the endpoint always returns 200 so a transient
    DB hiccup degrades to the normal login form rather than an error screen.
    """

    desktop_mode: bool
    fresh_install: bool
    has_local_account: bool
    onboarding_completed: bool | None = None
    demo_enabled: bool = True
    """Whether seeded demo accounts and the password-less demo-login are
    available on this server. The login page hides its "Try demo" block when
    this is ``False`` (production installs with ``SEED_DEMO=false`` or a
    persisted "no demo" first-run choice), so it never offers a demo sign-in
    the server would reject - and never silently creates a demo account."""


# ── User CRUD ──────────────────────────────────────────────────────────────


class UserCreate(BaseModel):
    """Create a new user."""

    email: EmailStr = Field(..., description="Valid email address (used for login)")
    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Password (min 8 chars, must contain at least one letter and one digit)",
    )
    full_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Full display name (HTML tags are stripped)",
    )
    role: str = Field(
        default="editor",
        pattern=r"^(admin|manager|editor|surveyor|viewer)$",
        description="User role. Must be one of: admin, manager, editor, surveyor, viewer",
    )
    locale: str = Field(default="en", max_length=10, description="Preferred locale code (e.g. en, de, fr)")
    company: str = Field(
        default="",
        max_length=255,
        description="Company or organisation name (optional)",
    )
    job_title: str = Field(
        default="",
        max_length=255,
        description="Job title / role in the company (optional)",
    )
    how_found_us: str = Field(
        default="",
        max_length=100,
        description="How the user discovered the platform (optional)",
    )

    @field_validator("password")
    @classmethod
    def _check_password_strength(cls, v: str) -> str:
        return _validate_strong_password(v)

    @field_validator("full_name")
    @classmethod
    def _sanitize_full_name(cls, v: str) -> str:
        return _sanitize_name(v)

    @field_validator("company")
    @classmethod
    def _sanitize_company(cls, v: str) -> str:
        return _sanitize_name(v) if v else ""

    @field_validator("job_title")
    @classmethod
    def _sanitize_job_title(cls, v: str) -> str:
        return _sanitize_name(v) if v else ""


class AdminUserCreate(BaseModel):
    """Admin-only: create a user with an arbitrary role.

    BUG-USERS-CREATE - kept distinct from ``UserCreate`` (which is wired to
    the open ``/auth/register`` endpoint) so the public registration policy
    (default-to-viewer, bootstrap-first-admin, common-password blacklist)
    cannot be subverted by anyone hitting the admin endpoint, and so
    ``role="god"`` / empty email / weak passwords are rejected at the schema
    boundary instead of bubbling up as 500s from the service.

    Constraints versus ``UserCreate``:
      - ``role`` is a strict ``Literal`` whitelist - admin / manager /
        editor / viewer - so unknown values produce 422 instead of being
        silently persisted as the literal string.
      - ``password`` minimum length is bumped to 12 (admins can mint
        long-lived elevated accounts; weak passwords are unacceptable here
        even though the public flow tolerates 8-char passwords).
      - ``is_active`` is exposed so the admin can pre-create dormant rows.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: EmailStr = Field(..., description="Valid email address (used for login)")
    password: str = Field(
        ...,
        min_length=12,
        max_length=128,
        description="Password (min 12 chars, must contain at least one letter and one digit)",
    )
    full_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Full display name (HTML tags are stripped)",
    )
    role: Literal["admin", "manager", "editor", "surveyor", "viewer"] = Field(
        default="viewer",
        description="User role. One of: admin, manager, editor, surveyor, viewer.",
    )
    locale: str = Field(default="en", max_length=10)
    is_active: bool = Field(default=True)

    @field_validator("password")
    @classmethod
    def _check_password_strength(cls, v: str) -> str:
        return _validate_strong_password(v)

    @field_validator("full_name")
    @classmethod
    def _sanitize_full_name(cls, v: str) -> str:
        return _sanitize_name(v)


class UserUpdate(BaseModel):
    """Update user profile."""

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    locale: str | None = Field(default=None, max_length=10)
    metadata: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, max_length=50)
    measurement_system: str | None = Field(default=None, max_length=20)
    paper_size: str | None = Field(default=None, max_length=10)
    number_format: str | None = Field(default=None, max_length=20)
    date_format: str | None = Field(default=None, max_length=20)
    currency_code: str | None = Field(default=None, max_length=10)

    @field_validator("full_name")
    @classmethod
    def _sanitize_full_name(cls, v: str | None) -> str | None:
        if v is not None:
            return _sanitize_name(v)
        return v


class UserAdminUpdate(BaseModel):
    """Admin-level user update (role, active status)."""

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    role: str | None = Field(default=None, pattern=r"^(admin|manager|editor|surveyor|viewer)$")
    is_active: bool | None = None
    locale: str | None = Field(default=None, max_length=10)

    @field_validator("full_name", "role", "is_active", "locale", mode="before")
    @classmethod
    def _refuse_null(cls, v: object) -> object:
        # Omit a field to leave it unchanged; an explicit null hit NOT NULL columns as a 500.
        if v is None:
            raise ValueError("must not be null; omit the field to leave it unchanged")
        return v

    @field_validator("full_name")
    @classmethod
    def _sanitize_full_name(cls, v: str | None) -> str | None:
        if v is not None:
            return _sanitize_name(v)
        return v


class UserResponse(BaseModel):
    """User in API responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    role: str
    locale: str
    is_active: bool
    last_login_at: datetime | None
    timezone: str
    measurement_system: str
    paper_size: str
    number_format: str
    date_format: str
    currency_code: str
    avatar_url: str | None = None
    created_at: datetime
    updated_at: datetime


class UserMeResponse(UserResponse):
    """Current user response with extra details."""

    permissions: list[str] = Field(default_factory=list)


#: Digit shapes a reader can ask for, as CLDR numbering systems, plus ``auto``
#: (whatever the language and the market print). Mirrors the frontend's
#: ``DIGIT_SYSTEMS`` and ``app.core.regional_format.DIGIT_SYSTEMS``.
DigitSystem = Literal["auto", "latn", "arab", "arabext"]


#: Second calendar a reader can ask for. ``None`` on the account means "never chose".
SecondaryCalendarChoice = Literal["none", "hijri"]


class UserPreferencesUpdate(BaseModel):
    """Update regional preferences only."""

    timezone: str | None = Field(default=None, max_length=50)
    measurement_system: str | None = Field(default=None, max_length=20)
    paper_size: str | None = Field(default=None, max_length=10)
    number_format: str | None = Field(default=None, max_length=20)
    date_format: str | None = Field(default=None, max_length=20)
    currency_code: str | None = Field(default=None, max_length=10)
    digit_system: DigitSystem | None = None
    secondary_calendar: SecondaryCalendarChoice | None = None


class UserPreferencesResponse(BaseModel):
    """Regional preferences response."""

    model_config = ConfigDict(from_attributes=True)

    timezone: str
    measurement_system: str
    paper_size: str
    number_format: str
    date_format: str
    currency_code: str
    digit_system: str = "auto"
    secondary_calendar: str | None = None


class ChangePasswordRequest(BaseModel):
    """Change password request."""

    current_password: str = Field(..., min_length=8, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check_new_password_strength(cls, v: str) -> str:
        return _validate_strong_password(v)

    @model_validator(mode="after")
    def _reject_same_password(self) -> "ChangePasswordRequest":
        if self.new_password == self.current_password:
            raise ValueError("New password must differ from the current one")
        return self


class DeleteAccountRequest(BaseModel):
    """Confirmation body for self-service account erasure (GDPR Art. 17).

    The caller must prove intent so an account is never erased by accident or
    by a leaked/replayed token alone:

      - Password accounts re-supply their ``current_password``; the service
        verifies it against the stored bcrypt hash and rejects a mismatch.
      - SSO / passwordless accounts (no usable password hash) instead type the
        literal confirmation phrase into ``confirm`` - the service checks it
        equals ``DELETE``.

    Both fields are optional at the schema layer because which one is required
    depends on whether the account has a password; the service decides and
    returns 400 when neither satisfies the guard.
    """

    model_config = ConfigDict(extra="ignore")

    current_password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=64)


class DeleteAccountResponse(BaseModel):
    """Confirmation returned after a successful self-erasure."""

    status: str = "erased"
    detail: str = "Your account has been erased."


class ForgotPasswordRequest(BaseModel):
    """Forgot password request - triggers reset token generation."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    email: EmailStr


class ForgotPasswordResponse(BaseModel):
    """Forgot password response.

    Always returns a generic message to prevent email enumeration.
    The reset token is NEVER included in the response - it must only
    be delivered via a secure side-channel (email).

    ``email_configured`` describes the server, not the account: it is the same
    for every address, so it does not reveal whether one exists.
    """

    message: str
    email_configured: bool = True


class ResetPasswordRequest(BaseModel):
    """Reset password using a previously issued reset token."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    token: str = Field(..., min_length=1, max_length=512)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check_new_password_strength(cls, v: str) -> str:
        return _validate_strong_password(v)


class ResetPasswordResponse(BaseModel):
    """Reset password response."""

    message: str


# ── API Keys ───────────────────────────────────────────────────────────────


MAX_API_KEY_CIDRS = 20


class APIKeyCreate(BaseModel):
    """Create a new API key."""

    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    expires_in_days: int | None = Field(default=None, ge=1, le=730)
    expires_at: datetime | None = Field(
        default=None, description="Absolute expiry, in the future and at most two years out."
    )
    permissions: list[str] = Field(
        default_factory=list,
        description="Scopes that narrow the owner's authority. Empty keeps the owner's full authority.",
    )
    rate_limit_per_min: int | None = Field(
        default=None, ge=1, le=6000, description="Requests per minute for this key; omit for the server default."
    )
    allowed_cidrs: list[str] = Field(
        default_factory=list,
        description="Client networks allowed to use the key (IPv4 or IPv6 CIDR). Empty allows any address.",
    )

    @field_validator("allowed_cidrs")
    @classmethod
    def _check_cidrs(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_API_KEY_CIDRS:
            raise ValueError(f"at most {MAX_API_KEY_CIDRS} networks")
        out: list[str] = []
        for raw in value:
            try:
                net = str(ipaddress.ip_network(raw.strip(), strict=False))
            except ValueError as exc:
                raise ValueError(f"not a valid network: {raw!r}") from exc
            if net not in out:
                out.append(net)
        return out

    @model_validator(mode="after")
    def _one_expiry(self) -> "APIKeyCreate":
        if self.expires_in_days is not None and self.expires_at is not None:
            raise ValueError("give expires_in_days or expires_at, not both")
        return self


class APIKeyResponse(BaseModel):
    """API key in responses (no secret)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    key_prefix: str
    description: str
    is_active: bool
    permissions: list[str]
    rate_limit_per_min: int | None = None
    allowed_cidrs: list[str] = Field(default_factory=list)
    request_count: int = 0
    rotated_from_id: UUID | None = None
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class APIKeyCreatedResponse(APIKeyResponse):
    """Response when creating an API key - includes the full key (shown only once)."""

    key: str  # Full API key - shown only at creation time


class APIScope(BaseModel):
    """One scope a key may carry, generated from the permission registry."""

    name: str
    module: str
    action: str
    min_role: str
    i18n_key: str


# ── Onboarding ────────────────────────────────────────────────────────────────


class OnboardingRequest(BaseModel):
    """Save onboarding wizard choices."""

    company_type: str | None = Field(
        ...,
        # Required, so a client cannot leave it out by accident, but nullable:
        # null is the answer of a user who chose their modules one by one
        # without a profile. A string must name a preset in
        # ``core/onboarding_presets.py``; the check reads the catalogue itself,
        # so it grows with it and cannot drift. It used to accept any slug,
        # which stored a typo as the user's profile and left every screen that
        # reads it to guess.
        max_length=64,
        description="Selected company profile preset key, or null for modules chosen without a profile",
    )
    company_size: str | None = Field(
        default=None,
        # Optional parallel dimension to ``company_type``: the company-size
        # preset key (``size_solo`` .. ``size_large``). The wizard no longer
        # asks for it; older clients and stored accounts still carry one. Left
        # out of a request, the stored value is kept (see ``save_onboarding``).
        max_length=64,
        description="Selected company-size preset key (optional)",
    )
    enabled_modules: list[str] = Field(
        default_factory=list,
        description="Final list of module keys the user wants enabled",
    )
    interface_mode: str | None = Field(
        # No default mode. The Simple / Advanced choice is a per-browser setting
        # the app keeps client-side and never reads from here. This used to
        # default to "advanced", so every save that did not name a mode stored
        # a claim about the user nobody had made; the wizard also sent
        # "advanced" while switching the user to Simple. A client that still
        # sends a mode has it stored as sent.
        default=None,
        pattern=r"^(simple|advanced)$",
        description="Interface mode, if the client reports one. Not read by the app.",
    )
    completed: bool = Field(
        default=True,
        description="Whether onboarding is considered complete",
    )

    @field_validator("company_type")
    @classmethod
    def _company_type_is_a_preset(cls, value: str | None) -> str | None:
        if value is not None and not is_saveable_company_type(value):
            raise ValueError("company_type must be one of the onboarding profile presets")
        return value

    @field_validator("company_size")
    @classmethod
    def _company_size_is_a_preset(cls, value: str | None) -> str | None:
        if value is not None and not is_saveable_company_size(value):
            raise ValueError("company_size must be one of the company-size presets")
        return value


class OnboardingResponse(BaseModel):
    """Onboarding state for the current user."""

    completed: bool = False
    company_type: str | None = None
    company_size: str | None = None
    enabled_modules: list[str] = Field(default_factory=list)
    interface_mode: str | None = None


# ── Second factor (TOTP) ──────────────────────────────────────────────────


class MfaChallengeResponse(BaseModel):
    """Password accepted; a second factor (or its enrolment) is required before tokens are issued."""

    mfa_required: bool = True
    mfa_token: str
    # "verify": enter a code from the app or a recovery code; "enrol": the role requires MFA, set it up now.
    step: Literal["verify", "enrol"]
    methods: list[str] = Field(default_factory=list)
    expires_in: int


class MfaVerifyRequest(BaseModel):
    mfa_token: str = Field(..., min_length=10, max_length=4096)
    code: str = Field(..., min_length=6, max_length=32)


class MfaEnrolStartRequest(BaseModel):
    mfa_token: str = Field(..., min_length=10, max_length=4096)


class MfaCodeRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=32)


class PasskeyAssertion(BaseModel):
    state: str = Field(..., min_length=10, max_length=4096)
    credential: dict[str, Any]


class MfaStepUpRequest(BaseModel):
    """Password, plus a code, a recovery code or a passkey once the account has a second factor."""

    password: str = Field(..., min_length=1, max_length=256)
    code: str | None = Field(default=None, min_length=6, max_length=32)
    passkey: PasskeyAssertion | None = None


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MfaRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class MfaEnrolCompleteResponse(TokenResponse):
    recovery_codes: list[str]


class MfaStatusResponse(BaseModel):
    totp_enabled: bool
    passkeys: int = 0
    recovery_codes_left: int
    required: bool
    locked: bool = False


class PasskeyOptionsResponse(BaseModel):
    options: dict[str, Any]
    state: str


class PasskeyLoginOptionsRequest(BaseModel):
    mfa_token: str = Field(..., min_length=10, max_length=4096)


class PasskeyLoginVerifyRequest(BaseModel):
    mfa_token: str = Field(..., min_length=10, max_length=4096)
    state: str = Field(..., min_length=10, max_length=4096)
    credential: dict[str, Any]


class PasskeyRegisterRequest(BaseModel):
    state: str = Field(..., min_length=10, max_length=4096)
    credential: dict[str, Any]
    name: str = Field(default="", max_length=100)


class PasskeyRegisterResponse(BaseModel):
    recovery_codes: list[str] = Field(default_factory=list)


class PasskeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None = None


class PasskeyListResponse(BaseModel):
    items: list[PasskeyResponse]
    total: int


class MfaPolicy(BaseModel):
    required_roles: list[Literal["admin", "manager", "editor", "viewer"]] = Field(default_factory=list)
