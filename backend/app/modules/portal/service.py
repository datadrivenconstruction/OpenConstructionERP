# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Customer & Partner Portal - business logic.

Pure-function helpers (token gen, hashing, permission predicate) plus a
:class:`PortalService` that wraps the repositories with idempotent operations
and emits cross-module events (``portal.user.invited``,
``portal.user.session_started``, ``portal.notification.created``).

Magic-link and session tokens are stored as ``sha256(token)`` hex digests
ONLY. Plaintext is shown to the inviter exactly once (response to
``POST /admin/users/invite``) and to the portal user exactly once (response
to ``POST /auth/consume``). All in-DB comparisons go through
:func:`hmac.compare_digest`.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.demo_mail import sender_is_demo
from app.core.events import event_bus
from app.core.i18n import t
from app.modules.portal.models import (
    PortalAccessRule,
    PortalDocumentAccessLog,
    PortalMagicLink,
    PortalNotification,
    PortalSession,
    PortalUser,
)
from app.modules.portal.repository import (
    PortalAccessRuleRepository,
    PortalClientContractRepository,
    PortalDocumentAccessLogRepository,
    PortalMagicLinkRepository,
    PortalNotificationRepository,
    PortalSessionRepository,
    PortalUserRepository,
)

logger = logging.getLogger(__name__)

# ── Defaults (override via env later) ─────────────────────────────────────
MAGIC_LINK_TTL = timedelta(hours=24)
#: Shortest gap between two self-service sign-in links for one portal user.
MAGIC_LINK_REQUEST_INTERVAL = timedelta(seconds=60)
SESSION_TTL = timedelta(days=7)
#: Portal roles a project-wide rule shows every client payment plan to.
PAYMENT_PLAN_PROJECT_ROLES = frozenset({"client", "investor"})

#: Resource type of the explicit grant that keeps an archived project open to a
#: portal user (same ``resource_id`` as their ``project`` rule).
ARCHIVED_PROJECT_GRANT = "archived_project"
#: Portal roles a project-wide rule shows the client's issued invoices to. The
#: same client side as the payment plan, on purpose: a subcontractor, supplier,
#: consultant or building user let into a project reads its documents, not what
#: the client is billed, so for them only per-invoice rules count.
INVOICE_PROJECT_ROLES = PAYMENT_PLAN_PROJECT_ROLES

# Permission rank - higher number satisfies all lower-number requirements.
_PERMISSION_RANK: dict[str, int] = {
    "view": 1,
    "comment": 2,
    "submit": 3,
    "sign": 4,
}


# ── Pure helpers ──────────────────────────────────────────────────────────


def now_utc() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def generate_token() -> str:
    """Generate a random 64-hex-char token (32 bytes of entropy).

    Used for both magic-link tokens and session tokens. The plaintext is
    shown to the caller exactly once - only ``hash_token(plain)`` is stored.
    """
    return secrets.token_hex(32)


def hash_token(plain: str) -> str:
    """Hash a token with sha256 and return the hex digest."""
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    """Constant-time string comparison via :func:`hmac.compare_digest`."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _ensure_aware(dt: datetime | None) -> datetime | None:
    """Coerce naive datetimes coming back from SQLite to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _client_plan_line(line: dict[str, Any], sequence: int, contract_total: Decimal, today: date) -> dict[str, Any]:
    """One payment-plan line cut down to what a client is shown.

    ``days_until`` counts down to a due date still ahead; ``days_overdue``
    counts up once an unpaid instalment is past it. A paid line has neither.
    """
    amount = Decimal(str(line["amount"]))
    percent = line.get("percent_of_contract")
    if percent is None and contract_total:
        percent = (amount * 100 / contract_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    status = str(line["client_status"])
    due = _iso_day(line.get("forecast_due_date"))
    days_until = days_overdue = None
    if due is not None and status != "paid":
        if due >= today:
            days_until = (due - today).days
        elif status == "overdue":
            days_overdue = (today - due).days
    return {
        "id": line["id"],
        "sequence": sequence,
        "label": line.get("code") or str(sequence),
        "amount": amount,
        "percent_of_contract": percent,
        "status": status,
        "milestone_name": line.get("name") or "",
        "forecast_due_date": line.get("forecast_due_date"),
        "original_due_date": line.get("planned_due_date"),
        "days_moved": line.get("days_moved"),
        "days_until": days_until,
        "days_overdue": days_overdue,
    }


def _iso_day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _permission_satisfies(granted: str, required: str) -> bool:
    """Return ``True`` iff ``granted`` is at least as powerful as ``required``."""
    return _PERMISSION_RANK.get(granted, 0) >= _PERMISSION_RANK.get(required, 0)


# ── Service ───────────────────────────────────────────────────────────────


class PortalService:
    """Business logic for portal users, access rules, sessions, magic-links,
    notifications, and document-access logs.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = PortalUserRepository(session)
        self.rule_repo = PortalAccessRuleRepository(session)
        self.session_repo = PortalSessionRepository(session)
        self.magic_repo = PortalMagicLinkRepository(session)
        self.notif_repo = PortalNotificationRepository(session)
        self.audit_repo = PortalDocumentAccessLogRepository(session)

    # ── Users / invitations ───────────────────────────────────────────────

    async def invite_portal_user(
        self,
        email: str,
        role: str,
        language: str = "en",
        *,
        full_name: str = "",
        timezone_: str = "UTC",
        granted_by: str | None = None,
        redirect_path: str | None = None,
        created_ip: str | None = None,
    ) -> tuple[PortalUser, str, datetime]:
        """Idempotent invite.

        If ``email`` already exists, the existing user is reused and a fresh
        magic-link minted. Returns ``(user, plain_token, link_expires_at)``.
        The plaintext token is the only chance to email it to the user;
        only the sha256 hash is persisted.
        """
        normalized = email.strip().lower()
        existing = await self.user_repo.get_by_email(normalized)
        now = now_utc()

        if existing is None:
            user = PortalUser(
                email=normalized,
                full_name=full_name,
                portal_role=role,
                language=language,
                timezone=timezone_,
                status="invited",
                invited_at=now,
                invited_by=granted_by,
            )
            user = await self.user_repo.create(user)
            created = True
        else:
            user = existing
            # A suspended account cannot sign in; mailing it a link only
            # confuses. Reactivation is an explicit admin step.
            if user.status == "suspended":
                raise HTTPException(status.HTTP_409_CONFLICT, t("api_errors.portal_user_suspended"))
            # The new invitation replaces any link still open, as a sign-in request does.
            await self.magic_repo.expire_open(user.id, purpose="login", now=now)
            # Refresh the invitation window. Don't downgrade a confirmed
            # account back to "invited" - that would break access checks.
            if user.status == "expired":
                await self.user_repo.update_fields(user.id, status="invited")
                user.status = "invited"
            # A real person vouches for a guest a demo login brought in, never the reverse.
            if granted_by and user.invited_by != granted_by and not await sender_is_demo(self.session, granted_by):
                await self.user_repo.update_fields(user.id, invited_by=granted_by)
                user.invited_by = granted_by
            created = False

        plain = generate_token()
        link = PortalMagicLink(
            portal_user_id=user.id,
            token_hash=hash_token(plain),
            purpose="login",
            redirect_path=redirect_path,
            expires_at=now + MAGIC_LINK_TTL,
            created_ip=created_ip,
        )
        link = await self.magic_repo.create(link)

        event_bus.publish_detached(
            "portal.user.invited",
            {
                "portal_user_id": str(user.id),
                "email": user.email,
                "portal_role": user.portal_role,
                "created": created,
                "granted_by": granted_by,
            },
            source_module="portal",
        )
        logger.info(
            "Portal user invited: %s (%s) created=%s",
            user.email,
            user.portal_role,
            created,
        )
        return user, plain, link.expires_at

    async def get_portal_user(self, user_id: uuid.UUID) -> PortalUser:
        user = await self.user_repo.get_by_id(user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Portal user not found",
            )
        return user

    async def list_portal_users(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        portal_role: str | None = None,
        status_filter: str | None = None,
    ) -> tuple[list[PortalUser], int]:
        return await self.user_repo.list_users(
            offset=offset,
            limit=limit,
            portal_role=portal_role,
            status=status_filter,
        )

    async def patch_portal_user(
        self,
        user_id: uuid.UUID,
        **fields: Any,
    ) -> PortalUser:
        user = await self.get_portal_user(user_id)
        cleaned: dict[str, Any] = {k: v for k, v in fields.items() if v is not None}
        if cleaned:
            await self.user_repo.update_fields(user_id, **cleaned)
            await self.session.refresh(user)
        return user

    # ── Magic links / sessions ────────────────────────────────────────────

    async def request_magic_link(
        self,
        email: str,
        *,
        redirect_path: str | None = None,
        created_ip: str | None = None,
    ) -> tuple[PortalUser, str, datetime] | None:
        """Mint a new login magic-link for an existing portal user.

        Returns ``None`` if the email is not registered, the account is not
        in a state that accepts logins (suspended / expired), or a demo login
        invited it. Callers MUST
        always respond 202 regardless of the return value to avoid
        email-enumeration leaks.
        """
        normalized = email.strip().lower()
        user = await self.user_repo.get_by_email(normalized)
        if user is None or user.status in ("suspended", "expired"):
            return None
        if await sender_is_demo(self.session, user.invited_by):
            return None

        now = now_utc()
        # The request is anonymous and now sends an email, so anyone who knows
        # a client's address could fill their inbox. One link a minute is
        # plenty for a person who lost the last one.
        last = await self.magic_repo.last_issued_at(user.id)
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=now.tzinfo)
            if now - last < MAGIC_LINK_REQUEST_INTERVAL:
                return None

        # The new link replaces any the user still holds, so a mailbox never
        # collects a day's worth of live sign-in links.
        await self.magic_repo.expire_open(user.id, purpose="login", now=now)
        plain = generate_token()
        link = PortalMagicLink(
            portal_user_id=user.id,
            token_hash=hash_token(plain),
            purpose="login",
            redirect_path=redirect_path,
            expires_at=now + MAGIC_LINK_TTL,
            created_ip=created_ip,
        )
        link = await self.magic_repo.create(link)
        return user, plain, link.expires_at

    async def consume_magic_link(
        self,
        token: str,
        *,
        purpose: str = "login",
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[PortalUser, PortalSession, str, datetime, str | None]:
        """Consume a one-time magic link and open a portal session.

        Raises HTTPException 400 on expired / consumed / wrong-purpose tokens
        and 401 on unknown tokens (no plaintext-token comparison hits the DB
        - only the sha256 hash).

        Returns
        ``(user, session, plain_session_token, session_expires_at, redirect_path)``.
        ``redirect_path`` is the in-app path the inviter chose for this link
        (``None`` when none was set); the portal landing page navigates there
        after sign-in so a client / partner can be dropped straight onto the
        page meant for them.
        """
        token_h = hash_token(token)
        link = await self.magic_repo.get_by_token_hash(token_h)
        if link is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid magic link",
            )
        # Constant-time hash check (`get_by_token_hash` matched by equality
        # but we still compare via `compare_digest` to keep the path uniform
        # against any future change to the lookup that loosens equality).
        if not constant_time_equals(link.token_hash, token_h):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid magic link",
            )
        if link.purpose != purpose:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Wrong magic link purpose",
            )
        if link.consumed_at is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Magic link already consumed",
            )
        expires_at = _ensure_aware(link.expires_at)
        now = now_utc()
        # ``<=``: a re-invite expires the old link "as of now", and a coarse clock can give the same now here.
        if expires_at is not None and expires_at <= now:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Magic link expired",
            )

        user = await self.user_repo.get_by_id(link.portal_user_id)
        if user is None or user.status in ("suspended", "expired"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Portal account is not active",
            )

        # Snapshot scalars BEFORE any repo write. ``PortalMagicLinkRepository
        # .consume`` below still ends with ``session.expire_all()``, which
        # detaches *all* attributes on every loaded ORM instance - including
        # ``user`` and ``link``. Touching ``user.status`` / ``user.id`` after that
        # point triggers an illegal *synchronous* lazy-load on the async
        # session (MissingGreenlet → 500). The PKs/status are stable, so
        # capture them here and operate on the locals afterwards.
        link_id = link.id
        user_id = user.id
        user_status = user.status
        # The inviter-chosen post-login destination. Snapshot it here for the
        # same reason as the scalars above: the expire_all() chain below
        # detaches ``link`` and a later read would force an illegal sync
        # lazy-load. ``None`` when the invite did not set one.
        redirect_path = link.redirect_path

        # Mark link consumed - atomically. The ``link.consumed_at is not None``
        # check above is only a fast-path for the common already-consumed case;
        # the actual one-time-use guarantee comes from this conditional
        # ``UPDATE ... WHERE consumed_at IS NULL``. Under two concurrent
        # requests both can pass the read-check (TOCTOU), but only the one whose
        # row was still NULL flips it - the loser gets rowcount 0 and is
        # rejected here, so exactly one session is ever opened per link.
        if not await self.magic_repo.consume(link_id, consumed_at=now):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Magic link already consumed",
            )

        # Activate first-login users.
        if user_status == "invited":
            await self.user_repo.update_fields(
                user_id,
                status="active",
                last_login_at=now,
            )
        else:
            await self.user_repo.update_fields(user_id, last_login_at=now)

        # Open session.
        plain_session = generate_token()
        sess = PortalSession(
            portal_user_id=user_id,
            session_token_hash=hash_token(plain_session),
            ip_address=ip_address,
            user_agent=user_agent,
            started_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_TTL,
        )
        sess = await self.session_repo.create(sess)
        # Snapshot the freshly-flushed session fields for the response below.
        session_id = sess.id
        session_expires_at = sess.expires_at

        # Re-load ``user`` as a live, fully-populated instance - the router
        # serialises it via ``PortalUserResponse.model_validate(user)`` and
        # the expire_all() chain above left every attribute detached.
        await self.session.refresh(user)

        event_bus.publish_detached(
            "portal.user.session_started",
            {
                "portal_user_id": str(user_id),
                "session_id": str(session_id),
                "ip_address": ip_address,
            },
            source_module="portal",
        )
        return user, sess, plain_session, session_expires_at, redirect_path

    async def verify_session(self, session_token: str) -> PortalUser | None:
        """Validate a session token. Returns the owning user or ``None``.

        Touches ``last_seen_at`` on success.
        """
        if not session_token:
            return None
        token_h = hash_token(session_token)
        sess = await self.session_repo.get_by_token_hash(token_h)
        if sess is None:
            return None
        if sess.revoked_at is not None:
            return None
        expires_at = _ensure_aware(sess.expires_at)
        now = now_utc()
        if expires_at is not None and expires_at < now:
            return None
        if not constant_time_equals(sess.session_token_hash, token_h):
            return None

        user = await self.user_repo.get_by_id(sess.portal_user_id)
        if user is None or user.status in ("suspended", "expired"):
            return None

        # Keep the PK across the session write, then re-load ``user`` as a
        # fully-populated instance so nothing downstream lazy-loads and raises
        # MissingGreenlet: it is consumed by the portal-session dependency and
        # its route handlers (``user.id``, ``PortalUserResponse.model_validate``).
        user_id = user.id
        await self.session_repo.update_fields(sess.id, last_seen_at=now)
        user = await self.user_repo.get_by_id(user_id)
        return user

    async def revoke_session(self, session_token: str) -> bool:
        """Revoke a specific session by its bearer token. Returns ``True``
        if a row was changed.
        """
        if not session_token:
            return False
        token_h = hash_token(session_token)
        sess = await self.session_repo.get_by_token_hash(token_h)
        if sess is None or sess.revoked_at is not None:
            return False
        await self.session_repo.update_fields(sess.id, revoked_at=now_utc())
        return True

    async def revoke_all_for_user(self, portal_user_id: uuid.UUID) -> int:
        """Revoke every active session for a portal user."""
        return await self.session_repo.revoke_all_for_user(
            portal_user_id,
            revoked_at=now_utc(),
        )

    # ── Access rules / RLS ────────────────────────────────────────────────

    async def grant_access(
        self,
        portal_user_id: uuid.UUID,
        resource_type: str,
        resource_id: uuid.UUID,
        permission: str = "view",
        *,
        granted_by: str | None = None,
        expires_at: datetime | None = None,
    ) -> PortalAccessRule:
        """Idempotent upsert of an access rule."""
        existing = await self.rule_repo.get_one(
            portal_user_id,
            resource_type,
            resource_id,
        )
        now = now_utc()
        if existing is not None:
            fields: dict[str, Any] = {
                "permission": permission,
                "granted_at": now,
                "granted_by": granted_by,
                "expires_at": expires_at,
            }
            await self.rule_repo.update_fields(existing.id, **fields)
            await self.session.refresh(existing)
            return existing

        rule = PortalAccessRule(
            portal_user_id=portal_user_id,
            resource_type=resource_type,
            resource_id=resource_id,
            permission=permission,
            granted_at=now,
            granted_by=granted_by,
            expires_at=expires_at,
        )
        return await self.rule_repo.create(rule)

    async def revoke_access(
        self,
        portal_user_id: uuid.UUID,
        resource_type: str,
        resource_id: uuid.UUID,
    ) -> None:
        await self.rule_repo.delete_match(
            portal_user_id,
            resource_type,
            resource_id,
        )

    async def revoke_access_rule(self, rule_id: uuid.UUID) -> None:
        await self.rule_repo.delete(rule_id)

    async def list_access_rules(
        self,
        *,
        portal_user_id: uuid.UUID | None = None,
        resource_type: str | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[list[PortalAccessRule], int]:
        """Admin-facing paginated list of access rules.

        Backs ``GET /admin/access-rules`` so the access-rules table is
        durable across reloads instead of only reflecting grants made in the
        current browser session.
        """
        return await self.rule_repo.list_rules(
            portal_user_id=portal_user_id,
            resource_type=resource_type,
            offset=offset,
            limit=limit,
        )

    async def list_accessible_resources(
        self,
        portal_user_id: uuid.UUID,
        resource_type: str,
    ) -> list[uuid.UUID]:
        """Return resource IDs of ``resource_type`` the user can currently see."""
        rules = await self.rule_repo.list_for_user(
            portal_user_id,
            resource_type=resource_type,
        )
        now = now_utc()
        out: list[uuid.UUID] = []
        for r in rules:
            expires_at = _ensure_aware(r.expires_at)
            if expires_at is not None and expires_at < now:
                continue
            out.append(r.resource_id)
        if resource_type == "project":
            out = await self._drop_closed_projects(portal_user_id, out)
        return out

    async def _drop_closed_projects(self, portal_user_id: uuid.UUID, project_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        """Leave out archived projects unless the user also holds an ``archived_project`` rule on them.

        Deleting a project archives it; a client's project grant must not keep
        serving its invoices, change orders and documents after that.
        """
        if not project_ids:
            return project_ids
        archived = await self._archived_project_ids(project_ids)
        if not archived:
            return project_ids
        now = now_utc()
        kept_open = {
            r.resource_id
            for r in await self.rule_repo.list_for_user(portal_user_id, resource_type=ARCHIVED_PROJECT_GRANT)
            if _ensure_aware(r.expires_at) is None or _ensure_aware(r.expires_at) >= now
        }
        return [p for p in project_ids if p not in archived or p in kept_open]

    async def _archived_project_ids(self, project_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        from sqlalchemy import select as _select

        from app.modules.projects.models import Project

        stmt = _select(Project.id).where(Project.id.in_(project_ids), Project.status == "archived")
        return set((await self.session.execute(stmt)).scalars().all())

    async def list_accessible_projects(
        self,
        portal_user_id: uuid.UUID,
    ) -> list[Any]:
        """Return the projects (id, name, code) the caller can currently see.

        Resolves the caller's non-expired ``project`` access rules to real
        :class:`Project` rows so the portal can render a project picker by
        name. A rule pointing at a project that no longer exists, or at one
        that was deleted (archived) without an ``archived_project`` rule, is
        silently skipped.
        """
        from sqlalchemy import select as _select

        from app.modules.projects.models import Project

        accessible = await self.list_accessible_resources(portal_user_id, "project")
        if not accessible:
            return []
        stmt = _select(Project).where(Project.id.in_(accessible)).order_by(Project.name)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_accessible_documents(
        self,
        portal_user_id: uuid.UUID,
    ) -> list[Any]:
        """Return the documents the caller can currently see.

        Resolves the caller's non-expired ``document`` access rules to real
        :class:`Document` rows so the portal can list what was shared. A rule
        pointing at a document that no longer exists is silently skipped.
        """
        from sqlalchemy import select as _select

        from app.modules.documents.models import Document

        accessible = await self.list_accessible_resources(portal_user_id, "document")
        if not accessible:
            return []
        stmt = _select(Document).where(Document.id.in_(accessible)).order_by(Document.name)
        return list((await self.session.execute(stmt)).scalars().all())

    async def enforce_rls(
        self,
        portal_user_id: uuid.UUID,
        resource_type: str,
        resource_id: uuid.UUID,
        required: str = "view",
    ) -> bool:
        """Central RLS predicate.

        Returns ``True`` iff a non-expired :class:`PortalAccessRule` exists
        granting at least ``required`` permission on the target resource.
        """
        rule = await self.rule_repo.get_one(
            portal_user_id,
            resource_type,
            resource_id,
        )
        if rule is None:
            return False
        expires_at = _ensure_aware(rule.expires_at)
        if expires_at is not None and expires_at < now_utc():
            return False
        if resource_type == "project" and not await self._drop_closed_projects(portal_user_id, [resource_id]):
            return False
        return _permission_satisfies(rule.permission, required)

    async def _granted_resource_ids(
        self,
        portal_user_id: uuid.UUID,
        resource_type: str,
        required: str = "view",
    ) -> list[uuid.UUID]:
        """Resources of one type the caller holds a live rule of at least ``required`` on."""
        now = now_utc()
        ids = [
            rule.resource_id
            for rule in await self.rule_repo.list_for_user(portal_user_id, resource_type=resource_type)
            if (_ensure_aware(rule.expires_at) is None or _ensure_aware(rule.expires_at) >= now)
            and _permission_satisfies(rule.permission, required)
        ]
        if resource_type == "project":
            ids = await self._drop_closed_projects(portal_user_id, ids)
        return ids

    # ── Payment plan (client view) ────────────────────────────────────────

    async def client_payment_plan(
        self,
        portal_user_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        portal_role: str | None,
        today: date | None = None,
    ) -> dict[str, Any] | None:
        """The project's client payment plans, as the caller may see them.

        Access is a live ``project`` rule held by the client side (a
        ``client`` or ``investor``), which shows every client contract of the
        project, or ``contract`` rules, which show those contracts only. A
        subcontractor or consultant let into the project reads documents and
        RFIs there, not what the client pays: for them a project rule counts
        for nothing here and only contract rules apply. With neither this
        returns ``None`` and the route answers 404,
        so it never confirms the project exists. Only client contracts in
        force are read, and only the instalments a person marked
        ``client_visible``. The lines come from the contracts module's own
        payment plan, so the client sees the same dates and states the team
        does; the internal parts of it are dropped here.
        """
        from app.modules.contracts.service import ContractsService  # noqa: PLC0415

        contracts_repo = PortalClientContractRepository(self.session)
        if portal_role in PAYMENT_PLAN_PROJECT_ROLES and await self.enforce_rls(
            portal_user_id, "project", project_id, required="view"
        ):
            contracts = await contracts_repo.client_contracts(project_id)
        else:
            granted = await self._granted_resource_ids(portal_user_id, "contract")
            if not granted:
                return None
            # Every contract of the project the caller holds a rule on, client
            # or not: whether a grant exists decides 404 against an empty list,
            # and must not depend on which contracts have a plan to show.
            in_project = await contracts_repo.contracts_in_project(project_id, granted)
            if not in_project:
                return None
            contracts = await contracts_repo.client_contracts(project_id, contract_ids=in_project)

        today = today or now_utc().date()
        contracts_service = ContractsService(self.session)
        items: list[dict[str, Any]] = []
        for contract in contracts:
            plan = await contracts_service.payment_plan(contract.id, today=today, with_findings=False)
            total = Decimal(str(plan["contract_total"]))
            lines: list[dict[str, Any]] = []
            for line in plan["lines"]:
                if not line["client_visible"]:
                    continue
                lines.append(_client_plan_line(line, len(lines) + 1, total, today))
            if not lines:
                continue
            paid = sum((ln["amount"] for ln in lines if ln["status"] == "paid"), Decimal("0"))
            items.append(
                {
                    "contract_id": contract.id,
                    "contract_title": contract.title or contract.code,
                    "currency": plan["currency"],
                    "contract_total": total,
                    "paid_total": paid,
                    "outstanding_total": sum((ln["amount"] for ln in lines), Decimal("0")) - paid,
                    "lines": lines,
                }
            )
        return {"items": items}

    # ── Document access log ───────────────────────────────────────────────

    async def record_document_access(
        self,
        portal_user_id: uuid.UUID,
        document_type: str,
        document_id: uuid.UUID,
        action: str = "view",
        *,
        ip_address: str | None = None,
    ) -> PortalDocumentAccessLog:
        entry = PortalDocumentAccessLog(
            portal_user_id=portal_user_id,
            document_type=document_type,
            document_id=document_id,
            action=action,
            occurred_at=now_utc(),
            ip_address=ip_address,
        )
        return await self.audit_repo.create(entry)

    async def list_document_access(
        self,
        *,
        portal_user_id: uuid.UUID | None = None,
        document_type: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[PortalDocumentAccessLog], int]:
        return await self.audit_repo.list_entries(
            portal_user_id=portal_user_id,
            document_type=document_type,
            offset=offset,
            limit=limit,
        )

    # ── Notifications ─────────────────────────────────────────────────────

    async def notify(
        self,
        portal_user_id: uuid.UUID,
        kind: str,
        title: str,
        body: str = "",
        *,
        link_path: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> PortalNotification:
        notif = PortalNotification(
            portal_user_id=portal_user_id,
            kind=kind,
            title=title,
            body=body,
            link_path=link_path,
            payload=payload or {},
        )
        notif = await self.notif_repo.create(notif)

        event_bus.publish_detached(
            "portal.notification.created",
            {
                "notification_id": str(notif.id),
                "portal_user_id": str(portal_user_id),
                "kind": kind,
                "title": title,
            },
            source_module="portal",
        )
        return notif

    async def list_notifications(
        self,
        portal_user_id: uuid.UUID,
        *,
        unread_only: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[PortalNotification], int, int]:
        items, total = await self.notif_repo.list_for_user(
            portal_user_id,
            unread_only=unread_only,
            offset=offset,
            limit=limit,
        )
        unread = await self.notif_repo.unread_count(portal_user_id)
        return items, total, unread

    async def mark_notification_read(
        self,
        notification_id: uuid.UUID,
        portal_user_id: uuid.UUID,
    ) -> PortalNotification:
        notif = await self.notif_repo.get_by_id(notification_id)
        if notif is None or notif.portal_user_id != portal_user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Notification not found",
            )
        if notif.read_at is None:
            await self.notif_repo.update_fields(notif.id, read_at=now_utc())
            await self.session.refresh(notif)
        return notif

    # ── Subcontractor payment applications ────────────────────────────────
    #
    # RLS model: a subcontractor portal user is granted access to one or more
    # ``agreement`` resources (resource_type="agreement"). They may list / read
    # only payment applications under those agreements, and may only submit
    # against an agreement they hold ``submit`` permission on. Every read filters
    # on the accessible-agreement set; every miss returns ``None`` so the router
    # can answer 404 (never 403) on a cross-tenant or unknown id.

    async def list_payment_applications_for_user(
        self,
        portal_user_id: uuid.UUID,
        *,
        agreement_id: uuid.UUID | None = None,
        status_filter: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[Any], int]:
        """List payment applications visible to a portal user.

        Filtered to the agreements the user can access. When ``agreement_id``
        is supplied it must be in that set, otherwise the result is empty (an
        inaccessible agreement is indistinguishable from one with no rows).
        """
        from sqlalchemy import func as _func
        from sqlalchemy import select as _select

        from app.modules.subcontractors.models import PaymentApplication

        accessible = await self.list_accessible_resources(portal_user_id, "agreement")
        if not accessible:
            return [], 0
        if agreement_id is not None:
            if agreement_id not in accessible:
                return [], 0
            scope = [agreement_id]
        else:
            scope = accessible

        base = _select(PaymentApplication).where(PaymentApplication.agreement_id.in_(scope))
        if status_filter is not None:
            base = base.where(PaymentApplication.status == status_filter)

        count_stmt = _select(_func.count()).select_from(base.subquery())
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = base.order_by(PaymentApplication.submitted_at.desc().nullslast()).offset(offset).limit(limit)
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total

    async def get_payment_application_for_user(
        self,
        portal_user_id: uuid.UUID,
        payment_application_id: uuid.UUID,
    ) -> Any | None:
        """Return a payment application iff the user can see its agreement.

        Returns ``None`` on a missing id OR on one whose agreement the caller
        cannot access - the router maps both to 404, so a portal user cannot
        probe for the existence of another subcontractor's application.
        """
        from sqlalchemy import select as _select

        from app.modules.subcontractors.models import PaymentApplication

        stmt = _select(PaymentApplication).where(PaymentApplication.id == payment_application_id)
        pa = (await self.session.execute(stmt)).scalar_one_or_none()
        if pa is None:
            return None
        accessible = await self.list_accessible_resources(portal_user_id, "agreement")
        if pa.agreement_id not in accessible:
            return None
        return pa

    async def list_payment_application_lines(
        self,
        payment_application_id: uuid.UUID,
    ) -> list[Any]:
        """Return the raw line rows for a payment application (no RLS - the
        caller has already resolved access to the parent application).
        """
        from sqlalchemy import select as _select

        from app.modules.subcontractors.models import PaymentApplicationLine

        stmt = _select(PaymentApplicationLine).where(
            PaymentApplicationLine.payment_application_id == payment_application_id,
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def work_package_names_for_agreement(
        self,
        agreement_id: uuid.UUID,
    ) -> dict[uuid.UUID, tuple[str, Any]]:
        """Map ``{work_package_id: (name, planned_value)}`` for an agreement."""
        from sqlalchemy import select as _select

        from app.modules.subcontractors.models import WorkPackage

        stmt = _select(WorkPackage).where(WorkPackage.agreement_id == agreement_id)
        rows = (await self.session.execute(stmt)).scalars().all()
        return {wp.id: (wp.name, wp.planned_value) for wp in rows}

    async def list_submittable_agreements_for_user(
        self,
        portal_user_id: uuid.UUID,
    ) -> list[Any]:
        """Return the agreements (with work packages) the user can submit against.

        Backs the submit-form picker: only agreements the portal user holds a
        non-expired ``agreement`` rule on, and only those currently claimable
        (status active / completed). Each row carries its work packages so the
        client can render the line grid without a second round trip.
        """
        from sqlalchemy import select as _select

        from app.modules.subcontractors.models import SubcontractAgreement, WorkPackage

        accessible = await self.list_accessible_resources(portal_user_id, "agreement")
        if not accessible:
            return []

        stmt = _select(SubcontractAgreement).where(
            SubcontractAgreement.id.in_(accessible),
            SubcontractAgreement.status.in_(("active", "completed")),
        )
        agreements = list((await self.session.execute(stmt)).scalars().all())
        if not agreements:
            return []

        wp_stmt = _select(WorkPackage).where(
            WorkPackage.agreement_id.in_([a.id for a in agreements]),
        )
        wp_rows = (await self.session.execute(wp_stmt)).scalars().all()
        by_agreement: dict[uuid.UUID, list[Any]] = {}
        for wp in wp_rows:
            by_agreement.setdefault(wp.agreement_id, []).append(wp)

        result = []
        for agr in agreements:
            result.append((agr, by_agreement.get(agr.id, [])))
        return result

    async def submit_payment_application_for_user(
        self,
        portal_user_id: uuid.UUID,
        *,
        agreement_id: uuid.UUID,
        period_start: Any | None,
        period_end: Any | None,
        lines: list[Any],
        client_ip: str | None = None,
    ) -> Any:
        """Submit a payment application on behalf of a portal subcontractor.

        Enforces ``submit`` RLS on the target agreement. The work packages on
        every line must belong to that agreement (else 404 - we never leak that
        a foreign work-package id exists). Delegates the actual retention /
        application-number / ledger / event work to the subcontractors service
        so the portal path and the internal path stay byte-for-byte consistent.
        Currency is taken from the agreement; never accepted from the client.
        """
        # RLS: submit permission on this agreement, else 404 (not 403).
        if not await self.enforce_rls(portal_user_id, "agreement", agreement_id, required="submit"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Payment application not found",
            )

        # Validate every line's work package belongs to this agreement.
        wp_map = await self.work_package_names_for_agreement(agreement_id)
        for line in lines:
            if line.work_package_id not in wp_map:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Payment application not found",
                )

        from decimal import Decimal as _Decimal

        from app.modules.subcontractors.schemas import (
            PaymentApplicationCreate,
            PaymentApplicationLineCreate,
        )
        from app.modules.subcontractors.service import SubcontractorService

        gross = sum((_Decimal(str(line.claimed_amount)) for line in lines), _Decimal("0"))
        create = PaymentApplicationCreate(
            agreement_id=agreement_id,
            period_start=period_start,
            period_end=period_end,
            gross_amount=gross,
            # Leave currency empty so the service falls back to the agreement
            # currency - the portal client must never set it.
            currency="",
            lines=[
                PaymentApplicationLineCreate(
                    work_package_id=line.work_package_id,
                    claimed_amount=_Decimal(str(line.claimed_amount)),
                )
                for line in lines
            ],
        )
        svc = SubcontractorService(self.session)
        pa = await svc.submit_payment_application(create, user_id=str(portal_user_id))

        # Record provenance for the audit trail without a schema change.
        meta = dict(pa.metadata_ or {})
        meta.update(
            {
                "submitted_via_portal": True,
                "portal_user_id": str(portal_user_id),
                "submitted_ip": client_ip,
            },
        )
        await self.session.refresh(pa)
        pa.metadata_ = meta

        event_bus.publish_detached(
            "portal.payment_application.submitted",
            {
                "payment_application_id": str(pa.id),
                "agreement_id": str(agreement_id),
                "portal_user_id": str(portal_user_id),
            },
            source_module="portal",
        )
        return pa


# ── Re-exports for cross-module use ───────────────────────────────────────


async def enforce_rls(
    session: AsyncSession,
    portal_user_id: uuid.UUID,
    resource_type: str,
    resource_id: uuid.UUID,
    required: str = "view",
) -> bool:
    """Free-function wrapper around :meth:`PortalService.enforce_rls` for
    cross-module use (other modules importing this directly).
    """
    svc = PortalService(session)
    return await svc.enforce_rls(
        portal_user_id,
        resource_type,
        resource_id,
        required,
    )


async def list_accessible_resources(
    session: AsyncSession,
    portal_user_id: uuid.UUID,
    resource_type: str,
) -> list[uuid.UUID]:
    """Free-function wrapper around :meth:`PortalService.list_accessible_resources`
    for cross-module use.
    """
    svc = PortalService(session)
    return await svc.list_accessible_resources(portal_user_id, resource_type)


__all__ = [
    "MAGIC_LINK_TTL",
    "SESSION_TTL",
    "PortalService",
    "constant_time_equals",
    "enforce_rls",
    "generate_token",
    "hash_token",
    "list_accessible_resources",
    "now_utc",
]
