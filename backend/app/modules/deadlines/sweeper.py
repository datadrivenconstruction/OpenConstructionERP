# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Cross-module overdue sweep - background push + escalation + digest.

The thin, impure glue that turns the read-only register (:mod:`service`) into a
proactive push. Modeled on ``approval_routes/sla_monitor.py``: a single
forever-loop wakes every :data:`POLL_INTERVAL_SECONDS`, never raises out, and is
started once from the application lifespan. No Celery, single process.

Per sweep, for every currently-overdue item across every project:

* notify the owner (or, when the owner is not a real user, the project
  managers) with an in-app ``deadline_overdue`` notification,
* fan the same event into the notification digest so users on an hourly/daily
  cadence get one rolled-up email instead of a stream,
* publish a ``deadlines.<module>.overdue`` timeline event, and
* once the item has sat past a grace window, escalate it to the project
  managers exactly once (``deadline_escalated``, metadata ``level=1``).

De-duplication is migration-free, exactly like ``sla_monitor``: before
notifying, the sweep reads the notification store for ``deadline_overdue``
rows on the same entity. One inside :data:`RENOTIFY_WINDOW_HOURS` silences
this tick; :data:`MAX_OVERDUE_NUDGES` of them silence the item for good, which
is what stops an item nobody resolves from being nudged forever.
Because both of those live in a table that others may clear, an item more than
:data:`NUDGE_HORIZON_DAYS` late is not nudged at all; that bound is read from
the item, not from any store. The escalation tier reconstructs from the ``deadline_escalated`` notifications'
``metadata.level`` so a target is escalated at most once. This reuses the
*technique* of ``escalation_service`` (notification-store tier dedup), not the
service itself, which is bound to approval Instance/Route/Step and not reusable.

A few sources also want a heads-up before the date passes. Those listed in
:data:`APPROACHING_NOTIFY` get one ``deadline_approaching`` notification per
due date once the item enters their window, deduped the same migration-free
way on ``(entity, metadata.due_date)``. Payment-plan instalments are the first:
the project managers hear a week ahead that a client payment falls due. The
client is never reminded from here; that is a separate opt-in
(``terms.payment_plan.client_reminders``) this module does not send.

Each pass also heals stale payment-plan forecasts (see
``service.heal_stale_plan_forecasts``).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import event_bus
from app.database import async_session_factory
from app.modules.deadlines import service as deadlines_service
from app.modules.deadlines.schemas import DeadlineItem
from app.modules.notifications.localized import format_day
from app.modules.notifications.models import Notification
from app.modules.notifications.service import NotificationService
from app.modules.projects.models import Project
from app.modules.users.models import User

logger = logging.getLogger(__name__)

#: Date-driven upkeep other modules run on the sweeper's clock: ``(session, now)``.
TickHook = Callable[[AsyncSession, datetime], Awaitable[None]]
_SWEEP_HOOKS: dict[str, TickHook] = {}


def register_tick_hook(name: str, hook: TickHook) -> None:
    """Run ``hook`` inside the overdue sweep, in its own savepoint; re-registering a name replaces it.

    Distinct from :func:`register_sweep_hook`, whose hooks get their own session after the sweep commits.
    """
    _SWEEP_HOOKS[name] = hook


# Deadlines are day-grained, so an hourly cadence is ample and cheaper than the
# approval SLA's 30-minute tick.
POLL_INTERVAL_SECONDS = 3600

# An overdue item is nudged at most once inside this window, so a long-overdue
# item does not spam its owner on every tick.
RENOTIFY_WINDOW_HOURS = 20.0

# ...and at most this many times in total. The window alone sets the interval
# between nudges, never their number, so an item that is never resolved is
# nudged for as long as the process runs. That is what it did: on the public
# demo the seeded items are overdue on purpose and nobody closes them, so the
# sweep re-sent the same reminders twice a day until the mail host disabled
# outbound sending for the whole account.
MAX_OVERDUE_NUDGES = 3

# ...and only while the item is at most this many days late. The two limits
# above are counted from stored notification rows, so anything that clears
# that table (the public demo restores its data every night) hands every
# overdue item a fresh allowance. This one is read off the item's own due
# date, so no truncate, restore or restart can reopen it. Three nudges 20
# hours apart fit well inside a week, so on an untouched store it never bites.
NUDGE_HORIZON_DAYS = 7

# Notification types carry the word "overdue"/"escalated" so the inbox severity
# classifier promotes them (see notifications/templates.py:_TYPE_TO_ICON).
OVERDUE_TYPE = "deadline_overdue"
ESCALATED_TYPE = "deadline_escalated"

# Days an item must sit overdue before it escalates up to the managers.
ESCALATE_GRACE_DAYS = 3

# Sources that are reminded ahead of their date, keyed by collector module key,
# with how many days ahead. A source not listed here is only nudged once it is
# overdue.
#
# Built modules are listed with the widest window a spec may ask for
# (``DueFeature.remind_days_before`` is at most 30). Each record then carries
# its own module's window in ``remind_days`` and is reminded only inside it,
# see :func:`_inside_own_window`.
#
# Correspondence is reminded three days ahead, the same "approaching" window
# the deadline register shows by default (``service.compute_deadlines``), so
# the reminder arrives when the row turns amber on screen and not on a
# different day. A letter with a contractual reply date is the one record
# here whose lateness has a legal cost, which is why it is told in advance.
APPROACHING_NOTIFY: dict[str, int] = {
    "contracts_payment_plan": 7,
    deadlines_service.BUILT_MODULES: 30,
    "correspondence": 3,
    "site_notices": 3,
}

# Sources whose reminder names the record itself (register number, project,
# due date) with wording of its own per register, instead of the plain
# sentence with a ``{module}`` word in it. A word in the params is stored in
# one language; a key per register is translated like any other.
RECORD_NAMING_MODULES: frozenset[str] = frozenset({"rfi", "submittals", "correspondence", "variations"})

# A built module's reminder names the module the person built rather than a
# platform source, so it has its own wording.
BUILT_APPROACHING_TITLE_KEY = "notifications.deadline.built.approaching.title"
BUILT_APPROACHING_BODY_KEY = "notifications.deadline.built.approaching.body"

APPROACHING_TYPE = "deadline_approaching"

# One reminder per due date, and at most this many due dates per entity. A
# forecast that slips every few days would otherwise send a fresh "due soon"
# each time it moves, which is the perpetual mailer MAX_OVERDUE_NUDGES exists
# to stop.
MAX_APPROACHING_REMINDERS = 3


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_uuid(value: object) -> uuid.UUID | None:
    """Parse a value as a UUID, or None. Non-UUID owners (free text / role
    labels) are never notified directly - the sweep falls back to managers."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


async def _project_manager_ids(session: AsyncSession, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Resolve the accountable managers for a project.

    Always includes the project owner (guaranteed present and accountable),
    plus any default-team member in a manager-ish role. Fail-soft: if the teams
    module is unavailable the owner alone is returned. Deactivated accounts are
    dropped, so the list can come back empty.
    """
    ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()

    owner = (await session.execute(select(Project.owner_id).where(Project.id == project_id))).scalar_one_or_none()
    if owner is not None:
        ids.append(owner)
        seen.add(owner)

    try:
        from app.modules.teams.models import Team, TeamMembership  # noqa: PLC0415

        team_id = (
            await session.execute(
                select(Team.id).where(Team.project_id == project_id, Team.is_default.is_(True)).limit(1)
            )
        ).scalar_one_or_none()
        if team_id is not None:
            rows = (
                await session.execute(
                    select(TeamMembership.user_id, TeamMembership.role).where(TeamMembership.team_id == team_id)
                )
            ).all()
            for uid, role in rows:
                if uid in seen:
                    continue
                r = (role or "").lower()
                if any(tok in r for tok in ("manag", "admin", "owner", "lead")):
                    ids.append(uid)
                    seen.add(uid)
    except Exception:  # noqa: BLE001 - teams module missing -> owner-only fallback
        logger.debug("Deadline manager resolve fell back to owner for project %s", project_id)

    return await _active_users(session, ids)


async def _active_users(session: AsyncSession, user_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """The ids, in order, that name an active, non-erased row in the users table.

    Parsing as a UUID says the value is well formed, not that anybody is behind
    it. ``owner_user_id`` is normalised from columns that carry no foreign key,
    so it can hold the id of a user who was never created or has since been
    removed. Notifying such an id violates the notification foreign key, and the
    failed flush poisons the session for the rest of the sweep.

    Existing is not enough either. A deactivated account is someone who no
    longer takes part, and the showcase kept piling overdue reminders on one,
    dozens a day, that nobody would ever act on while the item sat unowned.
    """
    if not user_ids:
        return []
    rows = await session.execute(
        select(User.id).where(
            User.id.in_(user_ids),
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    active = set(rows.scalars().all())
    return [uid for uid in user_ids if uid in active]


async def _overdue_recipients(session: AsyncSession, item: DeadlineItem) -> list[uuid.UUID]:
    """Who to nudge for an overdue item: the owner if an active user, else managers.

    "An active user" has to mean present in the table and switched on. An id
    that merely parses, or names a deactivated account, is exactly the case the
    managers fallback exists to cover. With no active manager either, nobody
    is nudged.
    """
    owner = _as_uuid(item.owner_user_id)
    if owner is not None and await _active_users(session, [owner]):
        return [owner]
    project_id = _as_uuid(item.project_id)
    if project_id is None:
        return []
    managers = await _project_manager_ids(session, project_id)
    if not managers:
        logger.info(
            "Overdue %s %s has no active owner or manager to notify; skipped",
            item.entity_type,
            item.entity_id,
        )
    return managers


async def _already_notified(session: AsyncSession, item: DeadlineItem, now: datetime) -> bool:
    """True when this entity should not be nudged again right now.

    Two reasons to stay quiet, and the second one is the point of this
    function. The first is the window: one nudge per entity per
    :data:`RENOTIFY_WINDOW_HOURS`. The second is the ceiling: an entity gets
    at most :data:`MAX_OVERDUE_NUDGES` overdue nudges in its life.

    Without the ceiling this is a perpetual mailer. A due date that has passed
    stays passed, so an item nobody resolves qualifies on every sweep forever,
    and the window only sets the interval. On the public demo, where the
    seeded items are permanently overdue by design and no one ever closes
    them, that produced two bursts a day for as long as the instance was up.
    Re-nudging is worth something; re-nudging without end is not, and it is
    the same message every time.

    The query drops the time bound so the rows can answer both questions at
    once: a lifetime count for the ceiling, and the newest timestamp for the
    window.
    """
    cutoff = now - timedelta(hours=RENOTIFY_WINDOW_HOURS)
    rows = (
        (
            await session.execute(
                select(Notification).where(
                    Notification.entity_type == item.entity_type,
                    Notification.entity_id == item.entity_id,
                    Notification.notification_type == OVERDUE_TYPE,
                )
            )
        )
        .scalars()
        .all()
    )
    mine = [n for n in rows if (n.metadata_ or {}).get("module") == item.module]
    if len(mine) >= MAX_OVERDUE_NUDGES:
        return True
    return any(n.created_at is not None and n.created_at >= cutoff for n in mine)


async def _already_escalated(session: AsyncSession, item: DeadlineItem) -> bool:
    """True when this entity was already escalated (metadata level >= 1)."""
    rows = (
        (
            await session.execute(
                select(Notification).where(
                    Notification.entity_type == item.entity_type,
                    Notification.entity_id == item.entity_id,
                    Notification.notification_type == ESCALATED_TYPE,
                )
            )
        )
        .scalars()
        .all()
    )
    for n in rows:
        meta = n.metadata_ or {}
        if meta.get("module") == item.module and int(meta.get("level", 0)) >= 1:
            return True
    return False


@dataclass(frozen=True)
class Reader:
    """How one recipient reads: interface language and date format."""

    locale: str = "en"
    date_format: str | None = None


async def _readers(session: AsyncSession, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, Reader]:
    """Language and date format of each recipient, from their own settings."""
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.locale, User.date_format).where(User.id.in_(user_ids)))
    return {uid: Reader(locale=locale or "en", date_format=date_format) for uid, locale, date_format in rows.all()}


def _names_its_record(item: DeadlineItem) -> bool:
    """Whether this item gets its register's own wording.

    Needs the register number and the project name, because the sentence is
    built around both. An item missing either keeps the plain wording.
    """
    return item.module in RECORD_NAMING_MODULES and bool(item.reference) and bool(item.project_name)


def _record_context(item: DeadlineItem, reader: Reader | None) -> dict[str, object]:
    """The params a register's own wording needs, written for one reader.

    The date travels twice: ``due_date_iso`` is the canonical value any later
    reader is re-rendered from, ``due_date_display`` is the same day in the
    recipient's format for a client that interpolates params as they are.
    """
    if not _names_its_record(item):
        return {}
    reader = reader or Reader()
    return {
        "reference": item.reference,
        "project": item.project_name,
        "due_date_iso": item.due_date,
        "due_date_display": format_day(item.due_date, reader.locale, reader.date_format),
    }


def _overdue_context(item: DeadlineItem, reader: Reader | None = None) -> dict[str, object]:
    # ``source_label`` when there is one: "built_modules" would mean nothing to
    # the reader, the module's own name does.
    return {
        "module": item.source_label or item.module,
        "title": item.title,
        "days_overdue": item.days_overdue,
        **_record_context(item, reader),
    }


def _inside_own_window(item: DeadlineItem) -> bool:
    """Whether a due-soon item is within the window its own source asked for."""
    return item.remind_days is None or -item.days_overdue <= item.remind_days


def _keys(item: DeadlineItem, kind: str) -> tuple[str, str]:
    """Title and body key for ``kind`` (overdue | escalated | approaching)."""
    if _names_its_record(item):
        stem = f"notifications.deadline.{item.module}.{kind}"
    else:
        stem = f"notifications.deadline.{kind}"
    return f"{stem}.title", f"{stem}.body"


def _approaching_keys(item: DeadlineItem) -> tuple[str, str]:
    if item.module == deadlines_service.BUILT_MODULES:
        return BUILT_APPROACHING_TITLE_KEY, BUILT_APPROACHING_BODY_KEY
    return _keys(item, "approaching")


async def _notify_overdue(
    session: AsyncSession,
    item: DeadlineItem,
    recipients: list[uuid.UUID],
    outbox: list[tuple[str, dict[str, object]]],
) -> None:
    """Create the in-app notification and fan the digest for each recipient.

    Called ONLY inside the renotify-dedup gate so a still-overdue item does not
    pile a fresh in-app row or digest row on every tick.

    Realtime emails land in ``outbox`` rather than going out here. The in-app
    row is the dedupe record, and it is written inside a savepoint that can
    still roll back; an email sent before that is decided would be sent again
    on the next tick, because the record of it is gone.
    """
    svc = NotificationService(session)
    title_key, body_key = _keys(item, "overdue")
    readers = await _readers(session, recipients)
    for recipient in recipients:
        # Per recipient, because the display date is written in their format.
        context = _overdue_context(item, readers.get(recipient))
        await svc.create(
            user_id=recipient,
            notification_type=OVERDUE_TYPE,
            title_key=title_key,
            entity_type=item.entity_type,
            entity_id=item.entity_id,
            body_key=body_key,
            body_context=context,
            action_url=item.action_url,
            metadata={"module": item.module, "due_date": item.due_date, "level": 0},
        )
        # Digest fan-out: hourly/daily users get a rolled-up email digest (via
        # the existing NotificationDigestQueue + notification_worker flusher);
        # realtime users get an email dispatch event now.
        await svc.enqueue_or_dispatch(
            event_type=f"deadlines.{item.module}.overdue",
            user_id=recipient,
            payload={
                "title_key": title_key,
                "body_key": body_key,
                "body_context": context,
                "action_url": item.action_url,
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "project_id": item.project_id,
            },
            channel="email",
            deferred=outbox,
        )


async def _maybe_escalate(session: AsyncSession, item: DeadlineItem, now: datetime) -> bool:
    """Escalate an item that has sat overdue past the grace window, once.

    Notifies the project managers (excluding the owner who already holds it),
    publishes ``deadlines.<module>.escalated``, and writes ``metadata.level=1``
    which doubles as the migration-free dedup record.
    """
    if item.days_overdue <= ESCALATE_GRACE_DAYS:
        return False
    if item.days_overdue > ESCALATE_GRACE_DAYS + NUDGE_HORIZON_DAYS:
        # "Exactly once" is a stored row too; see NUDGE_HORIZON_DAYS.
        return False
    if await _already_escalated(session, item):
        return False
    project_id = _as_uuid(item.project_id)
    if project_id is None:
        return False
    managers = await _project_manager_ids(session, project_id)
    owner = _as_uuid(item.owner_user_id)
    targets = [m for m in managers if m != owner]
    if not targets:
        # Nobody higher than the current holder - nothing to escalate to.
        return False

    svc = NotificationService(session)
    title_key, body_key = _keys(item, "escalated")
    readers = await _readers(session, targets)
    for recipient in targets:
        await svc.create(
            user_id=recipient,
            notification_type=ESCALATED_TYPE,
            title_key=title_key,
            entity_type=item.entity_type,
            entity_id=item.entity_id,
            body_key=body_key,
            body_context=_overdue_context(item, readers.get(recipient)),
            action_url=item.action_url,
            metadata={"module": item.module, "due_date": item.due_date, "level": 1},
        )
    event_bus.publish_detached(
        f"deadlines.{item.module}.escalated",
        {
            "entity_type": item.entity_type,
            "entity_id": item.entity_id,
            "project_id": item.project_id,
            "module": item.module,
            "days_overdue": item.days_overdue,
            "level": 1,
        },
        source_module="deadlines",
    )
    return True


async def _already_reminded(session: AsyncSession, item: DeadlineItem) -> bool:
    """True when this entity was already told its current due date is close.

    Counted per due date, not per row: one reminder writes a row for every
    recipient, so a row count would hit the ceiling after a single reminder
    to a team of three.
    """
    rows = (
        (
            await session.execute(
                select(Notification).where(
                    Notification.entity_type == item.entity_type,
                    Notification.entity_id == item.entity_id,
                    Notification.notification_type == APPROACHING_TYPE,
                )
            )
        )
        .scalars()
        .all()
    )
    dates = {(n.metadata_ or {}).get("due_date") for n in rows if (n.metadata_ or {}).get("module") == item.module}
    return item.due_date in dates or len(dates) >= MAX_APPROACHING_REMINDERS


def _approaching_context(item: DeadlineItem, reader: Reader | None = None) -> dict[str, object]:
    return {
        "module": item.source_label or item.module,
        "title": item.title,
        "due_date": item.due_date,
        "days_until": -item.days_overdue,
        **_record_context(item, reader),
    }


async def _notify_approaching(
    session: AsyncSession,
    item: DeadlineItem,
    recipients: list[uuid.UUID],
    outbox: list[tuple[str, dict[str, object]]],
) -> None:
    """The approaching twin of :func:`_notify_overdue`, with the same outbox rule."""
    svc = NotificationService(session)
    title_key, body_key = _approaching_keys(item)
    readers = await _readers(session, recipients)
    for recipient in recipients:
        context = _approaching_context(item, readers.get(recipient))
        await svc.create(
            user_id=recipient,
            notification_type=APPROACHING_TYPE,
            title_key=title_key,
            entity_type=item.entity_type,
            entity_id=item.entity_id,
            body_key=body_key,
            body_context=context,
            action_url=item.action_url,
            metadata={"module": item.module, "due_date": item.due_date, "level": 0},
        )
        await svc.enqueue_or_dispatch(
            event_type=f"deadlines.{item.module}.approaching",
            user_id=recipient,
            payload={
                "title_key": title_key,
                "body_key": body_key,
                "body_context": context,
                "action_url": item.action_url,
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "project_id": item.project_id,
            },
            channel="email",
            deferred=outbox,
        )


async def _remind_approaching(session: AsyncSession, items: list[DeadlineItem]) -> int:
    """Send the ahead-of-time reminders, one savepoint per item. Returns how many."""
    reminded = 0
    for item in items:
        outbox: list[tuple[str, dict[str, object]]] = []
        try:
            async with session.begin_nested():
                recipients = await _overdue_recipients(session, item)
                if not recipients or await _already_reminded(session, item):
                    continue
                await _notify_approaching(session, item, recipients, outbox)
        except Exception:
            logger.exception("Deadline reminder failed for item %s", item.id)
            continue
        for name, data in outbox:
            event_bus.publish_detached(name, data, source_module="oe_notifications")
        event_bus.publish_detached(
            f"deadlines.{item.module}.approaching",
            {
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "project_id": item.project_id,
                "module": item.module,
                "days_until": -item.days_overdue,
                "due_date": item.due_date,
            },
            source_module="deadlines",
        )
        reminded += 1
    return reminded


async def sweep_overdue(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Scan every overdue item and nudge/escalate the ones not yet handled.

    Operates on the supplied session and flushes its writes (via
    :class:`NotificationService`) but does not commit - the caller owns the
    transaction. Returns the number of fresh overdue nudges actioned this pass.

    Each item runs inside its own SAVEPOINT, so a row that cannot be written
    rolls back alone and the session stays usable for the rest of the pass.
    Catching the exception is not enough on its own: a failed flush leaves the
    session in a rollback-only state, and every later item would then raise
    ``PendingRollbackError`` instead of doing its work. That is how one
    unresolvable row silences deadline notifications for every project.

    The nudge and the escalation get a savepoint each. They shared one, so an
    escalation that raised rolled back the nudge's dedupe record after its
    email had already been published, and every later tick sent it again.

    Every collection runs before the first write. A collector that fails rolls
    the whole session back (see ``service._collect_all``), and a rollback after
    a nudge would erase the dedupe record of an email that already went out.
    The forecast heal therefore runs after collecting too: it changes no date
    a reminder reads, only those of instalments not reached yet. The
    approaching reminders run last and are not counted in the return value.
    """
    now = now or _utc_now()
    overdue = await deadlines_service.collect_overdue_for_sweep(session, now=now)
    approaching: list[DeadlineItem] = []
    for module, days in APPROACHING_NOTIFY.items():
        approaching.extend(await deadlines_service.collect_approaching_for_sweep(session, module, days, now=now))
    approaching = [item for item in approaching if _inside_own_window(item)]
    try:
        async with session.begin_nested():
            await deadlines_service.heal_stale_plan_forecasts(session)
    except Exception:
        logger.exception("Payment-plan forecast heal failed")
    for name, hook in list(_SWEEP_HOOKS.items()):
        try:
            async with session.begin_nested():
                await hook(session, now)
        except Exception:
            logger.exception("Sweep hook %s failed", name)
    actioned = 0
    for item in overdue:
        if item.days_overdue > ESCALATE_GRACE_DAYS + NUDGE_HORIZON_DAYS:
            # Past both horizons: neither a nudge nor an escalation can fire.
            continue
        notified = False
        outbox: list[tuple[str, dict[str, object]]] = []
        try:
            async with session.begin_nested():
                recipients = await _overdue_recipients(session, item)
                if (
                    recipients
                    and item.days_overdue <= NUDGE_HORIZON_DAYS
                    and not await _already_notified(session, item, now)
                ):
                    await _notify_overdue(session, item, recipients, outbox)
                    notified = True
        except Exception:
            logger.exception("Deadline sweep failed for item %s", item.id)
            continue
        try:
            # Escalation is independently deduped (once per entity), so it
            # runs every tick but fires at most once past the grace window.
            async with session.begin_nested():
                await _maybe_escalate(session, item, now)
        except Exception:
            logger.exception("Deadline escalation failed for item %s", item.id)
        # The nudge's savepoint has released, so its record stands.
        for name, data in outbox:
            event_bus.publish_detached(name, data, source_module="oe_notifications")
        if notified:
            # Published only after the savepoint released, so the timeline never
            # announces a nudge whose write was rolled back.
            event_bus.publish_detached(
                f"deadlines.{item.module}.overdue",
                {
                    "entity_type": item.entity_type,
                    "entity_id": item.entity_id,
                    "project_id": item.project_id,
                    "module": item.module,
                    "days_overdue": item.days_overdue,
                    "due_date": item.due_date,
                },
                source_module="deadlines",
            )
            actioned += 1
    reminded = await _remind_approaching(session, approaching)
    if reminded:
        logger.info("deadline sweeper sent %d due-soon reminder(s)", reminded)
    return actioned


SweepHook = Callable[[AsyncSession], Awaitable[object]]
#: Extra periodic jobs other modules ride on this timer instead of running a
#: scheduler of their own (scheduled dashboard snapshots, say).
SWEEP_HOOKS: dict[str, SweepHook] = {}


def register_sweep_hook(name: str, hook: SweepHook) -> None:
    """Run ``hook(session)`` on every sweeper tick, in its own session and commit."""
    SWEEP_HOOKS[name] = hook


async def run_sweep_hooks() -> list[str]:
    """Run every registered hook; one failing hook never stops the others."""
    ran: list[str] = []
    for name, hook in list(SWEEP_HOOKS.items()):
        try:
            async with async_session_factory() as session:
                await hook(session)
                await session.commit()
            ran.append(name)
        except Exception:
            logger.exception("deadline sweeper hook %s failed", name)
    return ran


async def _run_once() -> int:
    """Open a session, run one overdue sweep, commit. Returns nudges actioned."""
    async with async_session_factory() as session:
        actioned = await sweep_overdue(session)
        await session.commit()
    await run_sweep_hooks()
    return actioned


async def _loop() -> None:
    """Forever-loop: sweep every :data:`POLL_INTERVAL_SECONDS`. Never raises out."""
    while True:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        try:
            count = await _run_once()
            if count:
                logger.info("deadline sweeper raised %d overdue nudge(s)", count)
        except Exception:
            logger.exception("deadline sweeper tick failed")


def start_deadline_sweeper() -> asyncio.Task[None]:
    """Spawn the background overdue sweep as an asyncio task (wired from main.py)."""
    return asyncio.create_task(_loop())
