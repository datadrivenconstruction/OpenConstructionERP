# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Grouped event digest: queue, schedule, render, deliver.

Flow
----
1. A module event (approval step reached, revision published, record assigned)
   lands in :meth:`DigestService.enqueue_event`. Each recipient who has a
   digest switched on gets one ``channel="digest"`` row in
   ``NotificationDigestQueue``; a project with a team-chat digest gets one
   ``channel="project"`` row.
2. :meth:`run_due` runs every few minutes. For each person (or project) whose
   schedule says it is time (timezone, send hour, quiet hours) it builds the
   digest: pending rows plus the live collectors of what is still open, grouped
   per project, deterministic text first, an optional labelled AI paragraph on
   top.
3. The digest goes to each chosen channel (e-mail, in-app, Telegram, Slack,
   Teams, Discord, WhatsApp). Rows are claimed before sending; if no channel
   accepts, they stay pending for the next run.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications import digest_ai, digest_senders
from app.modules.notifications.digest_collectors import collect_for_user
from app.modules.notifications.digest_content import (
    DIGEST_CHANNELS,
    MESSENGER_CHANNELS,
    DigestItem,
    RenderedDigest,
    dedupe,
    render_digest,
)
from app.modules.notifications.digest_schedule import FREQUENCIES, is_due
from app.modules.notifications.models import (
    NotificationDigestQueue,
    NotificationDigestSetting,
    ProjectDigestSetting,
)

logger = logging.getLogger(__name__)

USER_CHANNEL = "digest"
PROJECT_CHANNEL = "project"


def _frontend_base() -> str:
    from app.config import get_settings

    return get_settings().resolved_frontend_url


def unsubscribe_url(token: str) -> str:
    """Public one-click unsubscribe link for a digest setting."""
    return f"{_frontend_base().rstrip('/')}/api/v1/notifications/digest/unsubscribe/?token={token}"


def _clean_channels(channels: list[str] | None) -> list[str]:
    out: list[str] = []
    for c in channels or []:
        if c in DIGEST_CHANNELS and c not in out:
            out.append(c)
    return out


class DigestService:
    """Settings, queue and delivery of the grouped digest."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── Settings ────────────────────────────────────────────────────────────

    async def get_setting(self, user_id: uuid.UUID) -> NotificationDigestSetting | None:
        stmt = select(NotificationDigestSetting).where(NotificationDigestSetting.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def upsert_setting(self, user_id: uuid.UUID, **fields: Any) -> NotificationDigestSetting:
        """Create or update a person's digest setting; unknown or ``None`` fields are left alone."""
        row = await self.get_setting(user_id)
        if row is None:
            row = NotificationDigestSetting(
                user_id=user_id, channels=["email"], project_ids=[], unsubscribe_token=secrets.token_urlsafe(24)
            )
            self.session.add(row)
        for key in ("enabled", "frequency", "send_hour", "ai_summary"):
            if fields.get(key) is not None:
                setattr(row, key, fields[key])
        if fields.get("channels") is not None:
            row.channels = _clean_channels(fields["channels"])
        if fields.get("project_ids") is not None:
            row.project_ids = [str(p) for p in fields["project_ids"]]
        # These may be cleared on purpose, so ``None`` is a value.
        for key in ("quiet_start", "quiet_end", "timezone", "locale"):
            if key in fields:
                setattr(row, key, fields[key])
        if row.frequency not in FREQUENCIES:
            row.frequency = "daily"
        await self.session.flush()
        return row

    async def get_project_setting(self, project_id: uuid.UUID) -> ProjectDigestSetting | None:
        stmt = select(ProjectDigestSetting).where(ProjectDigestSetting.project_id == project_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def upsert_project_setting(
        self, project_id: uuid.UUID, updated_by: uuid.UUID | None, **fields: Any
    ) -> ProjectDigestSetting:
        row = await self.get_project_setting(project_id)
        if row is None:
            row = ProjectDigestSetting(project_id=project_id, integration_ids=[])
            self.session.add(row)
        for key in ("enabled", "frequency", "send_hour", "timezone", "locale", "ai_summary"):
            if fields.get(key) is not None:
                setattr(row, key, fields[key])
        for key in ("quiet_start", "quiet_end"):
            if key in fields:
                setattr(row, key, fields[key])
        if fields.get("integration_ids") is not None:
            # Only connectors scoped to this project may be named.
            valid = await digest_senders.project_connectors(self.session, project_id, fields["integration_ids"])
            row.integration_ids = [str(c.id) for c in valid]
        if row.frequency not in FREQUENCIES:
            row.frequency = "daily"
        row.updated_by = updated_by
        await self.session.flush()
        return row

    # ── Queue ───────────────────────────────────────────────────────────────

    async def _project_name(self, project_id: str | None) -> str:
        if not project_id:
            return ""
        from app.modules.projects.models import Project

        try:
            project = await self.session.get(Project, uuid.UUID(str(project_id)))
        except ValueError:
            return ""
        return project.name if project is not None else ""

    async def _pending(self, channel: str, **where: Any) -> list[NotificationDigestQueue]:
        stmt = select(NotificationDigestQueue).where(
            NotificationDigestQueue.channel == channel, NotificationDigestQueue.sent_at.is_(None)
        )
        if "user_id" in where:
            stmt = stmt.where(NotificationDigestQueue.user_id == where["user_id"])
        if "project_id" in where:
            stmt = stmt.where(NotificationDigestQueue.project_id == where["project_id"])
        return list((await self.session.execute(stmt)).scalars().all())

    async def enqueue_event(
        self,
        *,
        event_type: str,
        item: DigestItem,
        recipient_ids: list[uuid.UUID],
        actor_id: uuid.UUID | None = None,
    ) -> int:
        """Queue ``item`` for every recipient with a digest on, and for the project's team chat.

        Returns the number of rows added. A record already pending for the same
        person (or project) in the same category is not queued twice.
        """
        if item.category not in {c for c in digest_categories()}:
            return 0
        project_uuid: uuid.UUID | None = None
        if item.project_id:
            try:
                project_uuid = uuid.UUID(str(item.project_id))
            except ValueError:
                project_uuid = None
        if not item.project_name and item.project_id:
            item.project_name = await self._project_name(item.project_id)

        added = 0
        recipients = list(dict.fromkeys(recipient_ids))
        if recipients:
            enabled = (
                (
                    await self.session.execute(
                        select(NotificationDigestSetting.user_id).where(
                            NotificationDigestSetting.user_id.in_(recipients),
                            NotificationDigestSetting.enabled.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for uid in enabled:
                pending = await self._pending(USER_CHANNEL, user_id=uid)
                if any(
                    p.category == item.category and (p.payload or {}).get("entity_id") == item.entity_id
                    for p in pending
                ):
                    continue
                self._add_row(USER_CHANNEL, uid, event_type, item, project_uuid)
                added += 1

        if project_uuid is not None:
            ps = await self.get_project_setting(project_uuid)
            owner = actor_id or (recipients[0] if recipients else None)
            if ps is not None and ps.enabled and owner is not None:
                pending = await self._pending(PROJECT_CHANNEL, project_id=project_uuid)
                if not any(
                    p.category == item.category and (p.payload or {}).get("entity_id") == item.entity_id
                    for p in pending
                ):
                    self._add_row(PROJECT_CHANNEL, owner, event_type, item, project_uuid)
                    added += 1
        if added:
            await self.session.flush()
        return added

    def _add_row(
        self, channel: str, user_id: uuid.UUID, event_type: str, item: DigestItem, project_id: uuid.UUID | None
    ) -> None:
        self.session.add(
            NotificationDigestQueue(
                user_id=user_id,
                event_type=event_type,
                channel=channel,
                payload=item.to_payload(),
                scheduled_for=datetime.now(UTC),
                project_id=project_id,
                category=item.category,
            )
        )

    @staticmethod
    def _items_from_rows(rows: list[NotificationDigestQueue]) -> list[DigestItem]:
        return [DigestItem.from_payload(r.category or "", r.project_id, r.payload or {}) for r in rows if r.category]

    async def _claim(self, rows: list[NotificationDigestQueue], now: datetime) -> list[uuid.UUID]:
        """Stamp ``sent_at`` on the rows before sending; two runs never send the same row."""
        if not rows:
            return []
        got = (
            await self.session.execute(
                update(NotificationDigestQueue)
                .where(NotificationDigestQueue.id.in_([r.id for r in rows]), NotificationDigestQueue.sent_at.is_(None))
                .values(sent_at=now)
                .returning(NotificationDigestQueue.id)
            )
        ).scalars()
        return list(got.all())

    async def _release(self, ids: list[uuid.UUID]) -> None:
        if ids:
            await self.session.execute(
                update(NotificationDigestQueue).where(NotificationDigestQueue.id.in_(ids)).values(sent_at=None)
            )

    # ── Building ────────────────────────────────────────────────────────────

    async def _profile(self, user_id: uuid.UUID) -> tuple[str | None, str | None, bool]:
        """``(locale, timezone, active)`` of the user's profile."""
        from app.modules.users.models import User

        user = await self.session.get(User, user_id)
        if user is None or not user.is_active or user.deleted_at is not None:
            return None, None, False
        return user.locale, user.timezone, True

    async def build_user_digest(
        self,
        setting: NotificationDigestSetting,
        *,
        now: datetime,
        test: bool = False,
        with_ai: bool | None = None,
    ) -> tuple[RenderedDigest, list[NotificationDigestQueue]]:
        """Render the person's digest from pending rows and live collectors; sends nothing."""
        user_locale, _tz, _active = await self._profile(setting.user_id)
        locale = setting.locale or user_locale or "en"
        rows = await self._pending(USER_CHANNEL, user_id=setting.user_id)
        # Live items first: they know a record is late and when it is due, so
        # they win over the queued "just assigned" line for the same record.
        items = await collect_for_user(self.session, setting.user_id, today=now.date(), since=setting.last_sent_at)
        queued = await self._drop_decided_approvals(self._items_from_rows(rows))
        items = await self._drop_unreachable_projects(dedupe(items + queued), setting.user_id)
        await self._name_projects(items)
        digest = await self._render(
            items,
            user_id=setting.user_id,
            locale=locale,
            now=now,
            test=test,
            ai=setting.ai_summary if with_ai is None else with_ai,
            unsubscribe=unsubscribe_url(setting.unsubscribe_token),
        )
        return digest, rows

    async def _drop_decided_approvals(self, items: list[DigestItem]) -> list[DigestItem]:
        """A queued "approval waiting" is stale once its instance is no longer pending."""
        from app.modules.approval_routes.models import Instance

        ids: list[uuid.UUID] = []
        for i in items:
            if i.category == "approval_waiting" and i.entity_id:
                try:
                    ids.append(uuid.UUID(i.entity_id))
                except ValueError:
                    continue
        if not ids:
            return items
        rows = (await self.session.execute(select(Instance.id, Instance.status).where(Instance.id.in_(ids)))).all()
        decided = {str(r[0]) for r in rows if r[1] != "pending"}
        return [i for i in items if not (i.category == "approval_waiting" and i.entity_id in decided)]

    async def _drop_unreachable_projects(self, items: list[DigestItem], user_id: uuid.UUID) -> list[DigestItem]:
        """Leave out items of projects the person cannot open (any more, or ever).

        Rows are queued for followers and assignees at event time; access is
        checked here, at send time, so a removed member gets no project news.
        """
        from app.dependencies import accessible_project_ids

        if not any(i.project_id for i in items):
            return items
        allowed = await accessible_project_ids(self.session, str(user_id))
        if allowed is None:
            return items
        reachable = {str(p) for p in allowed}
        return [i for i in items if not i.project_id or str(i.project_id) in reachable]

    async def _name_projects(self, items: list[DigestItem]) -> None:
        cache: dict[str, str] = {}
        for item in items:
            if item.project_id and not item.project_name:
                if item.project_id not in cache:
                    cache[item.project_id] = await self._project_name(item.project_id)
                item.project_name = cache[item.project_id]

    async def _render(
        self,
        items: list[DigestItem],
        *,
        user_id: uuid.UUID,
        locale: str,
        now: datetime,
        test: bool,
        ai: bool,
        unsubscribe: str | None = None,
        project_name: str | None = None,
    ) -> RenderedDigest:
        summary_text = None
        if ai and items:
            summary = await digest_ai.summarise(
                self.session, user_id, items, locale=locale, today_iso=now.date().isoformat()
            )
            summary_text = summary.text if summary else None
        return render_digest(
            items,
            locale=locale,
            today=now.date(),
            base_url=_frontend_base(),
            project_name=project_name,
            ai_summary=summary_text,
            unsubscribe_url=unsubscribe,
            test=test,
        )

    # ── Delivery ────────────────────────────────────────────────────────────

    async def deliver_user(
        self, setting: NotificationDigestSetting, *, now: datetime | None = None, test: bool = False
    ) -> dict[str, Any]:
        """Send one person's digest to their channels.

        ``test`` ignores the schedule and quiet hours, labels the digest as a
        test, and leaves the queue and ``last_sent_at`` untouched.
        """
        now = now or datetime.now(UTC)
        locale_p, _tz, active = await self._profile(setting.user_id)
        if not active:
            return {"sent": False, "reason": "inactive_user", "count": 0, "channels": {}}
        digest, rows = await self.build_user_digest(setting, now=now, test=test)
        if digest.count == 0 and not test:
            # Rows whose items were all dropped (decided, or out of reach) are spent.
            await self._claim(rows, now)
            setting.last_sent_at = now
            await self.session.flush()
            return {"sent": False, "reason": "empty", "count": 0, "channels": {}}

        claimed: list[uuid.UUID] = []
        if not test:
            claimed = await self._claim(rows, now)
        results: dict[str, bool] = {}
        locale = setting.locale or locale_p or "en"
        for channel in setting.channels or []:
            try:
                results[channel] = await self._send_channel(setting, channel, digest, locale)
            except Exception:
                logger.warning("digest: channel %s failed for user %s", channel, setting.user_id, exc_info=True)
                results[channel] = False
        ok = any(results.values())
        if not test:
            if not ok:
                await self._release(claimed)
            setting.last_sent_at = now
        await self.session.flush()
        return {"sent": ok, "reason": "" if ok else "no_channel_accepted", "count": digest.count, "channels": results}

    async def _send_channel(
        self, setting: NotificationDigestSetting, channel: str, digest: RenderedDigest, locale: str
    ) -> bool:
        if channel == "email":
            return await digest_senders.send_email(
                self.session,
                setting.user_id,
                digest,
                locale=locale,
                base_url=_frontend_base(),
                unsubscribe_url=unsubscribe_url(setting.unsubscribe_token),
            )
        if channel == "inapp":
            return await digest_senders.send_inapp(self.session, setting.user_id, digest)
        if channel in MESSENGER_CHANNELS:
            return await digest_senders.send_messenger(
                self.session, setting.user_id, channel, digest, _frontend_base().rstrip("/") + "/notifications"
            )
        return False

    async def deliver_project(
        self, setting: ProjectDigestSetting, *, now: datetime | None = None, test: bool = False
    ) -> dict[str, Any]:
        """Post a project's digest to its team-chat connectors."""
        now = now or datetime.now(UTC)
        rows = await self._pending(PROJECT_CHANNEL, project_id=setting.project_id)
        items = dedupe(self._items_from_rows(rows))
        await self._name_projects(items)
        name = await self._project_name(str(setting.project_id))
        if not items and not test:
            setting.last_sent_at = now
            await self.session.flush()
            return {"sent": False, "reason": "empty", "count": 0, "accepted": 0}
        owner = setting.updated_by or (rows[0].user_id if rows else None)
        digest = await self._render(
            items,
            user_id=owner or uuid.UUID(int=0),
            locale=setting.locale or "en",
            now=now,
            test=test,
            ai=bool(setting.ai_summary and owner),
            project_name=name,
        )
        claimed = [] if test else await self._claim(rows, now)
        accepted = await digest_senders.send_project_messengers(
            self.session,
            setting.project_id,
            list(setting.integration_ids or []),
            digest,
            f"{_frontend_base().rstrip('/')}/projects/{setting.project_id}",
        )
        if not test:
            if not accepted:
                await self._release(claimed)
            setting.last_sent_at = now
        await self.session.flush()
        return {
            "sent": accepted > 0,
            "reason": "" if accepted else "no_connector",
            "count": digest.count,
            "accepted": accepted,
        }

    async def _claim_slot(self, model: Any, setting: Any, now: datetime) -> bool:
        """Take this send slot so two workers never send the same digest.

        The conditional update waits on a concurrent claimer's row lock and then
        sees its new ``last_sent_at``, so exactly one caller gets a row back.
        """
        stmt = (
            update(model)
            .where(model.id == setting.id, model.last_sent_at.is_not_distinct_from(setting.last_sent_at))
            .values(last_sent_at=now)
            .returning(model.id)
        )
        return (await self.session.execute(stmt)).first() is not None

    async def run_due(self, now: datetime | None = None) -> dict[str, int]:
        """Deliver every digest whose schedule says it is time. Returns counts."""
        now = now or datetime.now(UTC)
        sent_users = sent_projects = 0
        users = (
            (
                await self.session.execute(
                    select(NotificationDigestSetting).where(NotificationDigestSetting.enabled.is_(True))
                )
            )
            .scalars()
            .all()
        )
        for s in users:
            try:
                _loc, user_tz, active = await self._profile(s.user_id)
                if not active:
                    continue
                if not is_due(
                    now=now,
                    last_sent_at=s.last_sent_at,
                    frequency=s.frequency,
                    send_hour=s.send_hour,
                    tz_name=s.timezone or user_tz,
                    quiet_start=s.quiet_start,
                    quiet_end=s.quiet_end,
                ):
                    continue
                async with self.session.begin_nested():
                    if not await self._claim_slot(NotificationDigestSetting, s, now):
                        continue
                    result = await self.deliver_user(s, now=now)
                sent_users += 1 if result["sent"] else 0
            except Exception:
                logger.warning("digest: run failed for user %s", s.user_id, exc_info=True)
        projects = (
            (await self.session.execute(select(ProjectDigestSetting).where(ProjectDigestSetting.enabled.is_(True))))
            .scalars()
            .all()
        )
        for p in projects:
            try:
                if not is_due(
                    now=now,
                    last_sent_at=p.last_sent_at,
                    frequency=p.frequency,
                    send_hour=p.send_hour,
                    tz_name=p.timezone,
                    quiet_start=p.quiet_start,
                    quiet_end=p.quiet_end,
                ):
                    continue
                async with self.session.begin_nested():
                    if not await self._claim_slot(ProjectDigestSetting, p, now):
                        continue
                    result = await self.deliver_project(p, now=now)
                sent_projects += 1 if result["sent"] else 0
            except Exception:
                logger.warning("digest: run failed for project %s", p.project_id, exc_info=True)
        return {"users": sent_users, "projects": sent_projects}

    # ── Unsubscribe ─────────────────────────────────────────────────────────

    async def _setting_by_token(self, token: str) -> NotificationDigestSetting | None:
        if not token or len(token) > 64:
            return None
        stmt = select(NotificationDigestSetting).where(NotificationDigestSetting.unsubscribe_token == token)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def unsubscribe_locale(self, token: str) -> str:
        """The language the token's owner reads their digest in, for the unsubscribe page."""
        row = await self._setting_by_token(token)
        if row is None:
            return "en"
        user_locale, _tz, _active = await self._profile(row.user_id)
        return row.locale or user_locale or "en"

    async def unsubscribe(self, token: str) -> bool:
        """Switch the digest off for the setting that owns ``token``; ``False`` for an unknown token."""
        row = await self._setting_by_token(token)
        if row is None:
            return False
        row.enabled = False
        await self.session.flush()
        return True


def digest_categories() -> tuple[str, ...]:
    from app.modules.notifications.digest_content import CATEGORIES

    return CATEGORIES


async def run_due_digests() -> dict[str, int]:
    """Worker entry: own session, one pass."""
    from app.database import async_session_factory

    async with async_session_factory() as session:
        result = await DigestService(session).run_due()
        await session.commit()
        return result


__all__ = ["DigestService", "run_due_digests", "unsubscribe_url"]
