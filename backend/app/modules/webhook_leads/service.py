# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Webhook Leads service - security, payload mapping, lead creation.

Pure helpers (no I/O) for credential hashing, signature verification,
IP-allowlist matching, and JSON-path extraction are kept at module level
so they can be unit-tested in isolation. Anything that hits the DB lives
on :class:`WebhookLeadsService`.

Security model
~~~~~~~~~~~~~~
The public ingestion endpoint never trusts the platform JWT session.
Instead it authenticates the *caller* against the per-source credential:

* ``api_key`` - caller sends ``X-Api-Key: <key>``; compared in constant
  time against ``sha256(key)`` stored on the source.
* ``hmac``   - caller sends ``X-Webhook-Signature: <hexdigest>``; the
  digest is recomputed as ``HMAC-SHA256(secret, RAW_BODY_BYTES)`` and
  compared in constant time. Verification is over the **raw request
  body bytes**, never a reparsed JSON re-serialisation.
* ``jwt``    - caller sends ``Authorization: Bearer <jwt>``; the JWT is
  verified HS256 against the source secret.

In addition: an optional per-source IP allowlist and a per-source
sliding-window rate limit. Every attempt - accepted, rejected, or
errored - writes a :class:`WebhookLog` row.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status

from app.core.i18n import t
from app.modules.webhook_leads.models import (
    PayloadMapping,
    WebhookLog,
    WebhookSource,
)
from app.modules.webhook_leads.repository import (
    PayloadMappingRepository,
    TimeEntryRepository,
    WebhookLogRepository,
    WebhookSourceRepository,
)
from app.modules.webhook_leads.schemas import (
    ALLOWED_TARGET_FIELDS,
    ALLOWED_TRANSFORMS,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.webhook_leads.schemas import (
        PayloadMappingCreate,
        PayloadMappingUpdate,
        WebhookSourceCreate,
        WebhookSourceUpdate,
    )

logger = logging.getLogger(__name__)

# Hard cap on the payload snapshot persisted into WebhookLog.payload. A
# malicious caller could POST megabytes; we keep an auditable head only.
MAX_LOGGED_PAYLOAD_BYTES: int = 16_384

# CRM Lead requires a non-empty contact_name; if no mapping fills it we
# fall back to this so a partially-mapped source still produces a lead
# rather than 500-ing inside the CRM layer.
_FALLBACK_CONTACT_NAME = "Unknown (webhook)"


# ── Pure security helpers ─────────────────────────────────────────────────


def hash_secret(secret: str) -> str:
    """Return the SHA-256 hex digest of a shared secret / API key."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def generate_secret() -> str:
    """Generate a high-entropy URL-safe secret (shown to operator once)."""
    return secrets.token_urlsafe(32)


def verify_api_key(presented_key: str | None, stored_hash: str) -> bool:
    """Constant-time check that ``sha256(presented_key) == stored_hash``."""
    if not presented_key or not stored_hash:
        return False
    return hmac.compare_digest(hash_secret(presented_key), stored_hash)


def verify_hmac_signature(raw_body: bytes, presented_sig: str | None, secret: str) -> bool:
    """Verify an HMAC-SHA256 signature over the RAW request body bytes.

    ``presented_sig`` may be a bare hex digest or prefixed (``sha256=``,
    as GitHub-style webhooks send). Comparison is constant time.
    """
    if not presented_sig or not secret:
        return False
    sig = presented_sig.strip()
    if "=" in sig:
        # Accept "sha256=<hex>" style prefixes.
        algo, _, sig = sig.partition("=")
        if algo.lower() not in ("sha256", "hmac-sha256"):
            return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig.lower())


def verify_jwt(token: str | None, secret: str) -> bool:
    """Verify an HS256 JWT signed with the per-source secret."""
    if not token:
        return False
    try:
        import jwt

        jwt.decode(token, secret, algorithms=["HS256"])
        return True
    except Exception:  # noqa: BLE001
        return False


def ip_allowed(remote_ip: str, allowlist: list[str] | None) -> bool:
    """Return True when ``remote_ip`` is permitted.

    An empty / missing allowlist means "any IP". Otherwise the remote IP
    must match an entry exactly (CIDR is intentionally out of scope -
    operators list explicit egress IPs of their marketing/ad platform).
    """
    if not allowlist:
        return True
    return remote_ip in set(allowlist)


def truncate_payload(payload: Any) -> Any:
    """Cap the JSON snapshot persisted into the audit log.

    Serialises defensively; oversized or non-serialisable bodies are
    replaced with a small marker so a hostile payload can't bloat the DB
    or break the log write.
    """
    import json

    try:
        encoded = json.dumps(payload, default=str)
    except (TypeError, ValueError):
        return {"_truncated": True, "_reason": "unserialisable"}
    if len(encoded.encode("utf-8")) <= MAX_LOGGED_PAYLOAD_BYTES:
        return payload
    return {
        "_truncated": True,
        "_bytes": len(encoded.encode("utf-8")),
        "_head": encoded[:2000],
    }


def extract_path(payload: Any, dotted_path: str) -> Any:
    """Resolve a dotted JSON path against ``payload``.

    Numeric segments index into lists (``items.0.name``). Returns ``None``
    if any segment is missing rather than raising - a missing optional
    field must not abort the whole ingestion.
    """
    current: Any = payload
    for seg in dotted_path.split("."):
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(seg)
        elif isinstance(current, list):
            try:
                idx = int(seg)
            except (TypeError, ValueError):
                return None
            if -len(current) <= idx < len(current):
                current = current[idx]
            else:
                return None
        else:
            return None
    return current


def apply_transform(value: Any, transform: str | None) -> Any:
    """Apply a named pure string transform. Unknown names are a no-op."""
    if value is None or not transform:
        return value
    t = transform.lower()
    if t not in ALLOWED_TRANSFORMS:
        return value
    s = str(value)
    if t == "lower":
        return s.lower()
    if t == "upper":
        return s.upper()
    if t == "strip":
        return s.strip()
    if t == "title":
        return s.title()
    return s  # "str"


def map_payload_to_lead(
    payload: Any,
    mappings: list[PayloadMapping],
    *,
    default_lead_source: str = "web",
) -> tuple[dict[str, Any], list[str]]:
    """Apply mapping rules → CRM Lead kwargs.

    Returns ``(lead_fields, missing_required)``. ``missing_required`` lists
    the ``target_field`` names whose mapping was marked required but whose
    resolved value was absent/empty - the caller turns a non-empty list
    into a 422.
    """
    lead_fields: dict[str, Any] = {}
    missing_required: list[str] = []

    for m in mappings:
        if m.target_field not in ALLOWED_TARGET_FIELDS:
            # Defensive: schema validation already blocks this on write,
            # but a hand-edited DB row must not inject arbitrary kwargs.
            continue
        raw = extract_path(payload, m.source_path)
        value = apply_transform(raw, m.transform)
        is_empty = value is None or (isinstance(value, str) and value.strip() == "")
        if is_empty:
            if m.required:
                missing_required.append(m.target_field)
            continue
        lead_fields[m.target_field] = value

    lead_fields.setdefault("source", default_lead_source)
    return lead_fields, missing_required


@dataclass(frozen=True)
class TimeEntryOutcome:
    """Result of one time-entry delivery."""

    log: WebhookLog
    timesheet_id: uuid.UUID
    line_id: uuid.UUID | None
    duplicate: bool


class WebhookAuthError(Exception):
    """Raised by :meth:`authenticate_source` - carries an HTTP status.

    Caught by the router so an audit log is always written before the
    response is returned.
    """

    def __init__(self, http_status: int, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.message = message


# ── Per-source sliding-window rate limiter ────────────────────────────────


class _SourceRateLimiter:
    """In-memory per-source sliding window.

    The platform's :class:`app.core.rate_limiter.RateLimiter` is a fixed
    per-process limit; webhook sources need an *independent, per-source
    configurable* limit (a marketing form vs. an ad platform have very
    different volumes), so we key a sliding window by source id with the
    source's own ``rate_limit_per_min``.
    """

    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = Lock()

    def check(self, source_key: str, limit_per_min: int) -> bool:
        now = time.time()
        with self._lock:
            window = [t for t in self._hits.get(source_key, []) if t > now - 60]
            if len(window) >= limit_per_min:
                self._hits[source_key] = window
                return False
            window.append(now)
            self._hits[source_key] = window
            return True

    def reset(self, source_key: str | None = None) -> None:
        with self._lock:
            if source_key is None:
                self._hits.clear()
            else:
                self._hits.pop(source_key, None)


# Module-level singleton (process-wide, like the platform limiters).
source_rate_limiter = _SourceRateLimiter()


# ── Service class ─────────────────────────────────────────────────────────


class WebhookLeadsService:
    """Business logic for the Webhook Leads module."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.source_repo = WebhookSourceRepository(session)
        self.mapping_repo = PayloadMappingRepository(session)
        self.log_repo = WebhookLogRepository(session)
        self.time_repo = TimeEntryRepository(session)

    # ── Per-row access control ───────────────────────────────────────────

    async def _is_admin(self, user_id: str | None) -> bool:
        """Return True when the caller resolves to an admin user.

        ``accessible_project_ids`` already returns ``None`` (no filter) for
        admins, but several access paths (source-less ``project_id``) need an
        explicit admin check, so it is factored out here.
        """
        if user_id is None:
            return False
        from app.modules.users.repository import UserRepository

        uid = _to_uuid_or_none(user_id)
        if uid is None:
            return False
        try:
            user = await UserRepository(self.session).get_by_id(uid)
        except Exception:  # noqa: BLE001 - fail closed on lookup error
            logger.exception("Admin-role lookup failed in webhook_leads access check")
            return False
        return user is not None and getattr(user, "role", "") == "admin"

    async def _can_access_source(self, source: WebhookSource, user_id: str | None) -> bool:
        """Decide whether ``user_id`` may read / mutate ``source``.

        Rule (non-admin): the caller owns the source (``created_by`` matches)
        OR the source is scoped to a project the caller can access (own /
        team-member, via the platform-wide ``accessible_project_ids``).
        Admins always pass. A source with neither a matching ``created_by``
        nor an accessible ``project_id`` is invisible to the caller, closing
        the cross-tenant IDOR.
        """
        if await self._is_admin(user_id):
            return True
        if user_id is None:
            return False

        # Primary: ownership by created_by.
        caller_uid = _to_uuid_or_none(user_id)
        if caller_uid is not None and source.created_by is not None and source.created_by == caller_uid:
            return True

        # Secondary: project access for project-scoped sources only.
        if source.project_id:
            from app.dependencies import accessible_project_ids

            proj_uid = _to_uuid_or_none(source.project_id)
            if proj_uid is not None:
                allowed = await accessible_project_ids(self.session, user_id)
                # ``None`` means admin/unrestricted (already handled above);
                # here it can only be a concrete set for a non-admin caller.
                if allowed is not None and proj_uid in allowed:
                    return True

        return False

    async def _accessible_source_ids(self, user_id: str | None) -> set[uuid.UUID] | None:
        """Source ids the caller may list, or ``None`` for admins.

        A non-admin sees sources they created (``created_by``) plus sources
        scoped to a project they can access (own / team-member). Mirrors the
        per-row rule in :meth:`_can_access_source` but as a single set-level
        query so the list endpoints scope in one round-trip. An empty set is
        the safe default (no rows), never "all rows".
        """
        from sqlalchemy import or_, select

        if await self._is_admin(user_id):
            return None
        if user_id is None:
            return set()

        from app.dependencies import accessible_project_ids

        caller_uid = _to_uuid_or_none(user_id)
        allowed_projects = await accessible_project_ids(self.session, user_id)
        # ``None`` would mean admin, already handled above; for a non-admin it
        # is always a concrete (possibly empty) set.
        project_ids = {str(p) for p in (allowed_projects or set())}

        conditions = []
        if caller_uid is not None:
            conditions.append(WebhookSource.created_by == caller_uid)
        if project_ids:
            conditions.append(WebhookSource.project_id.in_(project_ids))
        if not conditions:
            return set()

        stmt = select(WebhookSource.id).where(or_(*conditions))
        rows = (await self.session.execute(stmt)).scalars().all()
        return {r if isinstance(r, uuid.UUID) else uuid.UUID(str(r)) for r in rows}

    # ── Source CRUD ──────────────────────────────────────────────────────

    async def list_sources(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        is_active: bool | None = None,
        user_id: str | None = None,
    ) -> tuple[list[WebhookSource], int]:
        """List sources scoped to the caller's accessible set (admins: all)."""
        allowed = await self._accessible_source_ids(user_id)
        return await self.source_repo.list_all(offset=offset, limit=limit, is_active=is_active, allowed_ids=allowed)

    async def list_logs(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        source_id: uuid.UUID | None = None,
        status_filter: str | None = None,
        user_id: str | None = None,
    ) -> tuple[list[WebhookLog], int]:
        """List inbound-lead logs scoped to the caller's accessible sources.

        When the caller passes a ``source_id`` filter they may only read logs
        for a source they can access; a non-accessible (or unknown) source id
        yields an empty result (404-equivalent for a list) rather than another
        tenant's lead PII.
        """
        allowed = await self._accessible_source_ids(user_id)
        if allowed is not None and source_id is not None and source_id not in allowed:
            # Caller asked for a specific source they cannot see - return
            # nothing instead of leaking its logs.
            return [], 0
        return await self.log_repo.list_all(
            offset=offset,
            limit=limit,
            source_id=source_id,
            status=status_filter,
            allowed_source_ids=allowed,
        )

    async def _require_project(self, project_id: Any, user_id: str | None) -> None:
        """404 unless the caller may open the project a source is about to write into."""
        if project_id is None or user_id is None:
            return
        from app.dependencies import verify_project_access

        await verify_project_access(uuid.UUID(str(project_id)), user_id, self.session)

    async def create_source(self, data: WebhookSourceCreate, user_id: str | None = None) -> tuple[WebhookSource, str]:
        """Create a source, returning the model + the one-time plaintext secret."""
        await self._require_project(data.project_id, user_id)
        existing = await self.source_repo.get_by_slug(data.slug)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Webhook source slug '{data.slug}' already exists",
            )
        secret = generate_secret()
        source = WebhookSource(
            project_id=data.project_id,
            name=data.name,
            slug=data.slug,
            auth_method=data.auth_method,
            secret_hash=hash_secret(secret),
            ip_allowlist=list(data.ip_allowlist or []),
            is_active=data.is_active,
            rate_limit_per_min=data.rate_limit_per_min,
            default_lead_source=data.default_lead_source,
            created_by=_to_uuid_or_none(user_id),
        )
        await self.source_repo.create(source)
        logger.info("Webhook source created: %s (%s)", source.slug, source.id)
        return source, secret

    async def get_source(self, source_id: uuid.UUID, user_id: str | None = None) -> WebhookSource:
        """Load a source, enforcing per-row access for non-admin callers.

        Returns 404 - never 403 - when the source is missing OR the caller
        is not allowed to see it, so a non-owner cannot use the response code
        to probe which source ids exist (IDOR-404 convention, same as
        ``verify_project_access``). Every get / patch / delete / rotate /
        mapping path funnels through here, so the check is enforced once.

        ``user_id`` defaults to ``None`` for backwards compatibility; admin
        callers and internal callers that pass no identity keep full access.
        Authenticated router endpoints always pass the caller id.
        """
        source = await self.source_repo.get_by_id(source_id)
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Webhook source not found",
            )
        if user_id is not None and not await self._can_access_source(source, user_id):
            # 404, not 403 - do not reveal that the id exists.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Webhook source not found",
            )
        return source

    async def update_source(
        self, source_id: uuid.UUID, data: WebhookSourceUpdate, user_id: str | None = None
    ) -> WebhookSource:
        source = await self.get_source(source_id, user_id=user_id)
        fields = data.model_dump(exclude_unset=True)
        if "project_id" in fields and str(fields["project_id"]) != str(source.project_id):
            await self._require_project(fields["project_id"], user_id)
        if fields:
            await self.source_repo.update_fields(source_id, **fields)
            await self.session.refresh(source)
        return source

    async def rotate_secret(self, source_id: uuid.UUID, user_id: str | None = None) -> tuple[WebhookSource, str]:
        source = await self.get_source(source_id, user_id=user_id)
        secret = generate_secret()
        await self.source_repo.update_fields(source_id, secret_hash=hash_secret(secret))
        await self.session.refresh(source)
        logger.info("Webhook source secret rotated: %s", source_id)
        return source, secret

    async def delete_source(self, source_id: uuid.UUID, user_id: str | None = None) -> None:
        await self.get_source(source_id, user_id=user_id)
        await self.source_repo.delete(source_id)

    # ── Mapping CRUD ─────────────────────────────────────────────────────

    async def create_mapping(
        self, source_id: uuid.UUID, data: PayloadMappingCreate, user_id: str | None = None
    ) -> PayloadMapping:
        await self.get_source(source_id, user_id=user_id)  # 404 if missing / not owned
        if data.target_field not in ALLOWED_TARGET_FIELDS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(f"target_field '{data.target_field}' is not a mappable CRM lead field"),
            )
        if data.transform is not None and data.transform not in ALLOWED_TRANSFORMS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"transform '{data.transform}' is not supported",
            )
        mapping = PayloadMapping(
            source_id=source_id,
            target_field=data.target_field,
            source_path=data.source_path,
            transform=data.transform,
            required=data.required,
        )
        await self.mapping_repo.create(mapping)
        return mapping

    async def list_mappings(self, source_id: uuid.UUID, user_id: str | None = None) -> list[PayloadMapping]:
        await self.get_source(source_id, user_id=user_id)
        return await self.mapping_repo.list_for_source(source_id)

    async def _load_owned_mapping(self, mapping_id: uuid.UUID, user_id: str | None) -> PayloadMapping:
        """Load a mapping, enforcing access via its parent source.

        Raises 404 ("Mapping not found") when the mapping is missing OR the
        caller may not access the parent source, so a non-owner cannot edit
        or delete another tenant's mapping or probe mapping-id existence.
        """
        mapping = await self.mapping_repo.get_by_id(mapping_id)
        if mapping is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Mapping not found",
            )
        try:
            await self.get_source(mapping.source_id, user_id=user_id)
        except HTTPException as exc:
            # Re-frame the parent-source 404 as a mapping 404 so the error
            # surface stays self-consistent and reveals nothing extra.
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Mapping not found",
                ) from exc
            raise
        return mapping

    async def update_mapping(
        self, mapping_id: uuid.UUID, data: PayloadMappingUpdate, user_id: str | None = None
    ) -> PayloadMapping:
        mapping = await self._load_owned_mapping(mapping_id, user_id)
        fields = data.model_dump(exclude_unset=True)
        if "target_field" in fields and fields["target_field"] not in ALLOWED_TARGET_FIELDS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="target_field is not a mappable CRM lead field",
            )
        if fields.get("transform") is not None and fields["transform"] not in ALLOWED_TRANSFORMS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="transform is not supported",
            )
        if fields:
            await self.mapping_repo.update_fields(mapping_id, **fields)
            await self.session.refresh(mapping)
        return mapping

    async def delete_mapping(self, mapping_id: uuid.UUID, user_id: str | None = None) -> None:
        await self._load_owned_mapping(mapping_id, user_id)
        await self.mapping_repo.delete(mapping_id)

    # ── Audit logging ────────────────────────────────────────────────────

    async def _write_log(
        self,
        *,
        source: WebhookSource | None,
        source_slug: str,
        remote_ip: str,
        status_label: str,
        http_status: int,
        payload: Any,
        error_message: str = "",
        created_lead_id: uuid.UUID | None = None,
    ) -> WebhookLog:
        log = WebhookLog(
            source_id=source.id if source is not None else None,
            source_slug=source_slug,
            received_at=datetime.now(UTC).isoformat(),
            remote_ip=remote_ip or "",
            status=status_label,
            http_status=http_status,
            payload=truncate_payload(payload),
            error_message=error_message,
            created_lead_id=created_lead_id,
        )
        await self.log_repo.create(log)
        return log

    # ── Authentication ───────────────────────────────────────────────────

    def authenticate_source(
        self,
        source: WebhookSource,
        *,
        raw_body: bytes,
        headers: dict[str, str],
        remote_ip: str,
        presented_secret_for_test: str | None = None,
    ) -> None:
        """Authenticate one ingestion attempt. Raises :class:`WebhookAuthError`.

        ``headers`` keys are expected lower-cased. ``presented_secret_for_test``
        lets callers (and tests) recover the verifying secret without DB
        round-trips - production passes the live source's plaintext secret
        is *not* available (only the hash), so HMAC/JWT verification uses
        the stored hash semantics described below.
        """
        if not source.is_active:
            raise WebhookAuthError(status.HTTP_403_FORBIDDEN, "Webhook source is disabled")

        if not ip_allowed(remote_ip, source.ip_allowlist):
            raise WebhookAuthError(
                status.HTTP_403_FORBIDDEN,
                f"Client IP {remote_ip} is not in the source allowlist",
            )

        method = source.auth_method
        if method == "api_key":
            presented = headers.get("x-api-key") or headers.get("x-webhook-key")
            if not verify_api_key(presented, source.secret_hash):
                raise WebhookAuthError(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")
        elif method == "hmac":
            presented_sig = headers.get("x-webhook-signature") or headers.get("x-hub-signature-256")
            secret = presented_secret_for_test
            if secret is None:
                # HMAC/JWT need the plaintext secret, which we deliberately
                # do not store. The supported production model is: the
                # operator configures the source as ``api_key`` (hash-based,
                # zero plaintext at rest) OR supplies the verifying secret
                # via the per-source env override below.
                secret = _resolve_runtime_secret(source)
            if secret is None or not verify_hmac_signature(raw_body, presented_sig, secret):
                raise WebhookAuthError(
                    status.HTTP_401_UNAUTHORIZED,
                    "Invalid or missing HMAC signature",
                )
        elif method == "jwt":
            authz = headers.get("authorization", "")
            token = authz.split(" ", 1)[1] if authz.lower().startswith("bearer ") else None
            secret = presented_secret_for_test or _resolve_runtime_secret(source)
            if secret is None or not verify_jwt(token, secret):
                raise WebhookAuthError(status.HTTP_401_UNAUTHORIZED, "Invalid or missing JWT")
        else:  # pragma: no cover - schema-validated on write
            raise WebhookAuthError(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                f"Unknown auth method '{method}'",
            )

    def check_rate_limit(self, source: WebhookSource) -> None:
        """Raise :class:`WebhookAuthError` 429 when the source is over budget."""
        allowed = source_rate_limiter.check(str(source.id), source.rate_limit_per_min)
        if not allowed:
            raise WebhookAuthError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Per-source rate limit exceeded",
            )

    # ── Ingestion (orchestration) ────────────────────────────────────────

    async def _authenticate_or_reject(
        self,
        *,
        source_slug: str,
        raw_body: bytes,
        parsed_payload: Any,
        headers: dict[str, str],
        remote_ip: str,
        presented_secret_for_test: str | None = None,
    ) -> WebhookSource:
        """Resolve the source and authenticate the call; every refusal is audit logged."""
        source = await self.source_repo.get_by_slug(source_slug)

        # Unknown slug - still auditable.
        if source is None:
            log = await self._write_log(
                source=None,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="rejected",
                http_status=status.HTTP_404_NOT_FOUND,
                payload=parsed_payload,
                error_message="Unknown webhook source slug",
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Unknown webhook source",
                headers={"X-Webhook-Log-Id": str(log.id)},
            )

        # Auth + rate limit.
        try:
            self.authenticate_source(
                source,
                raw_body=raw_body,
                headers=headers,
                remote_ip=remote_ip,
                presented_secret_for_test=presented_secret_for_test,
            )
            self.check_rate_limit(source)
        except WebhookAuthError as exc:
            await self._write_log(
                source=source,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="rejected",
                http_status=exc.http_status,
                payload=parsed_payload,
                error_message=exc.message,
            )
            raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc
        return source

    async def ingest(
        self,
        *,
        source_slug: str,
        raw_body: bytes,
        parsed_payload: Any,
        headers: dict[str, str],
        remote_ip: str,
        presented_secret_for_test: str | None = None,
    ) -> tuple[WebhookLog, uuid.UUID]:
        """Full ingestion pipeline.

        Always writes a :class:`WebhookLog`. Raises :class:`HTTPException`
        with the audit log already persisted on every failure path. On
        success returns ``(log, created_lead_id)``.
        """
        source = await self._authenticate_or_reject(
            source_slug=source_slug,
            raw_body=raw_body,
            parsed_payload=parsed_payload,
            headers=headers,
            remote_ip=remote_ip,
            presented_secret_for_test=presented_secret_for_test,
        )

        # Payload mapping.
        mappings = await self.mapping_repo.list_for_source(source.id)
        lead_fields, missing = map_payload_to_lead(
            parsed_payload,
            mappings,
            default_lead_source=source.default_lead_source,
        )
        if missing:
            msg = f"Missing required mapped field(s): {', '.join(sorted(missing))}"
            await self._write_log(
                source=source,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="rejected",
                http_status=status.HTTP_422_UNPROCESSABLE_CONTENT,
                payload=parsed_payload,
                error_message=msg,
            )
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=msg)

        # Create the CRM lead via the CRM service (no table duplication).
        try:
            lead_id = await self._create_crm_lead(lead_fields)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._write_log(
                source=source,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="error",
                http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                payload=parsed_payload,
                error_message=f"CRM lead creation failed: {exc}",
            )
            logger.exception("Webhook lead creation failed for %s", source_slug)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Lead creation failed",
            ) from exc

        log = await self._write_log(
            source=source,
            source_slug=source_slug,
            remote_ip=remote_ip,
            status_label="accepted",
            http_status=status.HTTP_201_CREATED,
            payload=parsed_payload,
            created_lead_id=lead_id,
        )
        logger.info("Webhook lead created via source %s → lead %s", source_slug, lead_id)
        return log, lead_id

    # ── Time entries (payload -> draft field timesheet) ──────────────────

    async def get_time_map(self, source_id: uuid.UUID, user_id: str | None = None):
        await self.get_source(source_id, user_id=user_id)  # 404 if missing / not owned
        row = await self.time_repo.get_map(source_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=t("webhook_leads.errors.no_time_entry_map")
            )
        return row

    async def put_time_map(self, source_id: uuid.UUID, field_map: dict[str, Any], user_id: str | None = None):
        await self.get_source(source_id, user_id=user_id)
        return await self.time_repo.save_map(source_id, field_map)

    async def delete_time_map(self, source_id: uuid.UUID, user_id: str | None = None) -> None:
        await self.get_source(source_id, user_id=user_id)
        if not await self.time_repo.delete_map(source_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=t("webhook_leads.errors.no_time_entry_map")
            )

    async def list_time_imports(
        self, source_id: uuid.UUID, *, offset: int = 0, limit: int = 50, user_id: str | None = None
    ):
        await self.get_source(source_id, user_id=user_id)
        return await self.time_repo.list_refs(source_id, offset=offset, limit=limit)

    async def count_time_imports(self, source_id: uuid.UUID, *, user_id: str | None = None) -> int:
        await self.get_source(source_id, user_id=user_id)
        return await self.time_repo.count_refs(source_id)

    async def has_time_map(self, source_slug: str) -> bool:
        source = await self.source_repo.get_by_slug(source_slug)
        return source is not None and await self.time_repo.get_map(source.id) is not None

    async def _resolve_resource(self, reference: str) -> uuid.UUID | None:
        """External worker reference -> resource id (payroll_ref first, then code)."""
        from sqlalchemy import select

        from app.modules.resources.models import Resource

        for column in (Resource.payroll_ref, Resource.code):
            row = (await self.session.execute(select(Resource.id).where(column == reference).limit(1))).first()
            if row is not None:
                return row[0]
        return None

    async def ingest_time_entry(
        self,
        *,
        source_slug: str,
        raw_body: bytes,
        parsed_payload: Any,
        headers: dict[str, str],
        remote_ip: str,
        presented_secret_for_test: str | None = None,
    ) -> TimeEntryOutcome:
        """Authenticate, map and record one external time entry as a draft timesheet.

        Same auth, rate limit and audit log as lead ingestion. A redelivered
        external id returns the original ids and writes nothing. Approval (which
        is what posts cost) stays a desk action.
        """
        from pydantic import ValidationError
        from sqlalchemy.exc import IntegrityError

        from app.modules.field_time.schemas import FieldTimesheetCreate, FieldTimesheetLineCreate
        from app.modules.field_time.service import FieldTimeService
        from app.modules.webhook_leads.models import TimeEntryRef
        from app.modules.webhook_leads.time_entry_map import map_payload_to_time_entry

        source = await self._authenticate_or_reject(
            source_slug=source_slug,
            raw_body=raw_body,
            parsed_payload=parsed_payload,
            headers=headers,
            remote_ip=remote_ip,
            presented_secret_for_test=presented_secret_for_test,
        )

        async def reject(http_status: int, message: str) -> HTTPException:
            await self._write_log(
                source=source,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="rejected",
                http_status=http_status,
                payload=parsed_payload,
                error_message=message,
            )
            return HTTPException(status_code=http_status, detail=message)

        async def duplicate(ref: Any) -> TimeEntryOutcome:
            log = await self._write_log(
                source=source,
                source_slug=source_slug,
                remote_ip=remote_ip,
                status_label="duplicate",
                http_status=status.HTTP_200_OK,
                payload=parsed_payload,
            )
            return TimeEntryOutcome(log, ref.timesheet_id, ref.line_id, True)

        tmap = await self.time_repo.get_map(source.id)
        if tmap is None:
            raise await reject(status.HTTP_422_UNPROCESSABLE_CONTENT, "Source has no time entry map")
        ext, values, errors = map_payload_to_time_entry(parsed_payload, tmap.field_map)
        if ext is not None:
            known = await self.time_repo.get_ref(source.id, ext)
            if known is not None:
                return await duplicate(known)

        source_project = _to_uuid_or_none(source.project_id)
        mapped_project = values.pop("project_id", None)
        if source_project and mapped_project and mapped_project != source_project:
            errors.append("project_id: payload project does not match this source")
        project_id = source_project or mapped_project
        if project_id is None:
            errors.append("project_id: no project on the source and none in the payload")
        elif source_project is None or source.created_by is not None:
            # A source writes only where its creator can.
            from app.dependencies import accessible_project_ids

            allowed = await accessible_project_ids(self.session, _str_or_none(source.created_by))
            if allowed is not None and project_id not in allowed:
                errors.append("project_id: this source may not write to that project")
        day = values.pop("date", None)
        if day is None:
            errors.append("date: required value is missing")
        has_times = values.get("started_at") is not None and values.get("ended_at") is not None
        if values.get("hours") is None and not has_times:
            errors.append("hours: give hours, or both started_at and ended_at")
        reference = values.pop("resource_id", None)
        if isinstance(reference, str):
            values["resource_id"] = await self._resolve_resource(reference)
            if values["resource_id"] is None:
                errors.append(f"resource_id: no resource with payroll_ref or code '{reference}'")
        elif reference is not None:
            values["resource_id"] = reference
        if values.get("resource_id") is None and values.get("equipment_id") is None and not errors:
            errors.append("resource_id: a labour or plant line needs resource_id or equipment_id")
        if errors:
            raise await reject(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(errors))

        try:
            line = FieldTimesheetLineCreate(**{k: v for k, v in values.items() if v is not None})
            data = FieldTimesheetCreate(
                project_id=project_id,
                date=day,
                metadata={"webhook_source": source.slug, "external_id": ext},
                lines=[line],
            )
        except ValidationError as exc:
            msg = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors())
            raise await reject(status.HTTP_422_UNPROCESSABLE_CONTENT, msg) from exc

        try:
            async with self.session.begin_nested():
                sheet = await FieldTimeService(self.session).create_timesheet(
                    data, user_id=_str_or_none(source.created_by)
                )
                line_id = sheet.lines[0].id if sheet.lines else None
                self.session.add(
                    TimeEntryRef(source_id=source.id, external_id=ext, timesheet_id=sheet.id, line_id=line_id)
                )
                await self.session.flush()
        except HTTPException as exc:
            raise await reject(exc.status_code, str(exc.detail)) from exc
        except IntegrityError as exc:
            # A racing delivery of the same id wins; otherwise a reference does not exist.
            known = await self.time_repo.get_ref(source.id, ext)
            if known is not None:
                return await duplicate(known)
            raise await reject(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Project, resource or another referenced record was not found"
            ) from exc

        log = await self._write_log(
            source=source,
            source_slug=source_slug,
            remote_ip=remote_ip,
            status_label="accepted",
            http_status=status.HTTP_201_CREATED,
            payload=parsed_payload,
        )
        logger.info("Webhook time entry via source %s -> timesheet %s", source_slug, sheet.id)
        return TimeEntryOutcome(log, sheet.id, line_id, False)

    async def _create_crm_lead(self, lead_fields: dict[str, Any]) -> uuid.UUID:
        """Delegate to the CRM module's lead-create path.

        Imported lazily so this module's tests can run without the CRM
        package being eagerly imported, and so the dependency is honoured
        at call time (matching the manifest ``depends=["oe_crm"]``).
        """
        from app.modules.crm.schemas import LeadCreate
        from app.modules.crm.service import CrmService

        lead_fields.setdefault("contact_name", _FALLBACK_CONTACT_NAME)
        # LeadCreate validates source against the CRM enum; an unmapped /
        # odd source falls back to "web".
        try:
            payload = LeadCreate(**lead_fields)
        except Exception:  # noqa: BLE001 - normalise then retry once
            safe = dict(lead_fields)
            safe["source"] = "web"
            payload = LeadCreate(**safe)

        crm = CrmService(self.session)
        lead = await crm.create_lead(payload)
        return lead.id


def _str_or_none(value: Any) -> str | None:
    return None if value is None else str(value)


def _to_uuid_or_none(value: str | uuid.UUID | None) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _resolve_runtime_secret(source: WebhookSource) -> str | None:
    """Resolve the plaintext secret for HMAC/JWT verification.

    Plaintext secrets are deliberately NOT stored at rest (only a SHA-256
    hash). For HMAC/JWT sources the verifying secret is supplied out of
    band via an environment variable named
    ``WEBHOOK_LEADS_SECRET__<SLUG>`` (slug upper-cased, ``-`` → ``_``).
    Returns ``None`` when not configured (verification then fails closed).
    """
    import os
    import re

    key = "WEBHOOK_LEADS_SECRET__" + re.sub(r"[^A-Z0-9]", "_", source.slug.upper())
    return os.environ.get(key)
