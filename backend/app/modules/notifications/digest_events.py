# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Subscribers that feed the grouped digest.

Consumed events:

* ``approval_routes.instance.started`` / ``approval_routes.instance.advanced``
  -> an approval is waiting on the person whose step it is now.
* ``cde.revision.published`` -> a document was published; goes to the people
  who follow the project (owner, or the project in their digest settings).
* ``rfi.assigned``, ``task.assigned``, ``punchlist.item.created`` -> a new
  item assigned to the person.
* ``ncr.created`` -> an NCR with a due date, for the person who raised it.

Each handler opens its own session after the publisher committed and never
raises: a digest that cannot be queued must not break the module that
published the event.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.core.events import Event, _log_failures, event_bus
from app.database import async_session_factory
from app.modules.notifications.digest_content import DigestItem, parse_due
from app.modules.notifications.digest_service import DigestService

logger = logging.getLogger(__name__)


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


async def _on_approval_step(event: Event) -> None:
    data = event.data or {}
    instance_id = _uuid(data.get("instance_id"))
    if instance_id is None:
        return
    try:
        from app.modules.approval_routes.models import Instance, Route, Step

        async with async_session_factory() as session:
            inst = await session.get(Instance, instance_id)
            if inst is None or inst.status != "pending":
                return
            route = await session.get(Route, inst.route_id)
            step = (
                await session.execute(
                    select(Step).where(Step.route_id == inst.route_id, Step.ordinal == inst.current_step_ordinal)
                )
            ).scalar_one_or_none()
            approver = inst.current_assignee_user_id or (step.approver_user_id if step is not None else None)
            if approver is None or route is None:
                return
            item = DigestItem(
                category="approval_waiting",
                title=f"{route.name} ({inst.target_kind})",
                project_id=str(route.project_id) if route.project_id else None,
                url="/governance?tab=approvals",
                entity_type="approval",
                entity_id=str(inst.id),
                since=datetime.now(UTC),
            )
            await DigestService(session).enqueue_event(
                event_type=event.name, item=item, recipient_ids=[approver], actor_id=approver
            )
            await session.commit()
    except Exception:
        logger.warning("digest: approval event failed", exc_info=True)


async def _on_revision_published(event: Event) -> None:
    data = event.data or {}
    project_id = _uuid(data.get("project_id"))
    if project_id is None:
        return
    try:
        from app.modules.notifications.models import NotificationDigestSetting
        from app.modules.projects.models import Project

        async with async_session_factory() as session:
            project = await session.get(Project, project_id)
            actor = _uuid(data.get("promoted_by") or data.get("user_id"))
            followers: list[uuid.UUID] = []
            rows = (
                await session.execute(
                    select(NotificationDigestSetting.user_id, NotificationDigestSetting.project_ids).where(
                        NotificationDigestSetting.enabled.is_(True)
                    )
                )
            ).all()
            for uid, followed in rows:
                if uid == actor:
                    continue
                if str(project_id) in {str(p) for p in (followed or [])} or (
                    project is not None and project.owner_id == uid
                ):
                    followers.append(uid)
            code = str(data.get("container_code") or "")
            rev = str(data.get("revision_code") or "")
            item = DigestItem(
                category="document_published",
                title=f"{code} {rev}".strip() or "-",
                project_id=str(project_id),
                url="/cde",
                entity_type="cde_revision",
                entity_id=str(data.get("revision_id") or data.get("container_id") or ""),
                since=datetime.now(UTC),
            )
            await DigestService(session).enqueue_event(
                event_type=event.name, item=item, recipient_ids=followers, actor_id=actor
            )
            await session.commit()
    except Exception:
        logger.warning("digest: revision event failed", exc_info=True)


async def _enqueue_assigned(
    event: Event, *, entity_type: str, entity_id: str, assignee: object, title: str, ref: str, url: str, project: object
) -> None:
    assignee_id = _uuid(assignee)
    entity = _uuid(entity_id)
    if assignee_id is None or entity is None:
        return
    # Assigning a record to yourself is not news to you.
    actor = _uuid((event.data or {}).get("assigned_by") or (event.data or {}).get("created_by"))
    if actor is not None and actor == assignee_id:
        return
    try:
        async with async_session_factory() as session:
            item = DigestItem(
                category="issue_new",
                title=title,
                ref=ref,
                project_id=str(project) if project else None,
                url=url,
                entity_type=entity_type,
                entity_id=str(entity),
                since=datetime.now(UTC),
            )
            await DigestService(session).enqueue_event(
                event_type=event.name, item=item, recipient_ids=[assignee_id], actor_id=assignee_id
            )
            await session.commit()
    except Exception:
        logger.warning("digest: %s event failed", entity_type, exc_info=True)


async def _on_rfi_assigned(event: Event) -> None:
    d = event.data or {}
    await _enqueue_assigned(
        event,
        entity_type="rfi",
        entity_id=str(d.get("rfi_id") or ""),
        assignee=d.get("assigned_to"),
        title=str(d.get("subject") or ""),
        ref=str(d.get("rfi_number") or ""),
        url=f"/rfi?id={d.get('rfi_id')}",
        project=d.get("project_id"),
    )


async def _on_task_assigned(event: Event) -> None:
    d = event.data or {}
    await _enqueue_assigned(
        event,
        entity_type="task",
        entity_id=str(d.get("task_id") or ""),
        assignee=d.get("responsible_id"),
        title=str(d.get("title") or ""),
        ref="",
        url=f"/tasks?id={d.get('task_id')}",
        project=d.get("project_id"),
    )


async def _on_punch_created(event: Event) -> None:
    d = event.data or {}
    if not d.get("assigned_to"):
        return
    title = ""
    try:
        from app.modules.punchlist.models import PunchItem

        async with async_session_factory() as session:
            item_id = _uuid(d.get("item_id"))
            row = await session.get(PunchItem, item_id) if item_id else None
            title = row.title if row is not None else ""
    except Exception:
        logger.debug("digest: punch lookup failed", exc_info=True)
    await _enqueue_assigned(
        event,
        entity_type="punch",
        entity_id=str(d.get("item_id") or ""),
        assignee=d.get("assigned_to"),
        title=title,
        ref="",
        url=f"/punchlist?id={d.get('item_id')}",
        project=d.get("project_id"),
    )


async def _on_ncr_created(event: Event) -> None:
    d = event.data or {}
    ncr_id = _uuid(d.get("ncr_id"))
    if ncr_id is None:
        return
    try:
        from app.modules.ncr.models import NCR

        async with async_session_factory() as session:
            row = await session.get(NCR, ncr_id)
            due = parse_due(row.due_date) if row is not None else None
            creator = _uuid(d.get("created_by"))
            item = DigestItem(
                category="ncr_due",
                title=str(d.get("title") or ""),
                ref=str(d.get("ncr_number") or ""),
                project_id=str(d.get("project_id") or "") or None,
                url=f"/ncr?id={ncr_id}",
                entity_type="ncr",
                entity_id=str(ncr_id),
                due=due,
                since=datetime.now(UTC),
            )
            # The person's own digest lists an NCR only once it has a due date;
            # the project's team chat hears about every new one.
            await DigestService(session).enqueue_event(
                event_type=event.name,
                item=item,
                recipient_ids=[creator] if creator and due else [],
                actor_id=creator,
            )
            await session.commit()
    except Exception:
        logger.warning("digest: ncr event failed", exc_info=True)


_SUBSCRIPTIONS = [
    ("approval_routes.instance.started", _on_approval_step),
    ("approval_routes.instance.advanced", _on_approval_step),
    ("cde.revision.published", _on_revision_published),
    ("rfi.assigned", _on_rfi_assigned),
    ("task.assigned", _on_task_assigned),
    ("punchlist.item.created", _on_punch_created),
    ("ncr.created", _on_ncr_created),
]


_DETACHED: dict[str, Any] = {}


def _detached(handler: Any) -> Any:
    """One stable wrapper per feeder that runs it as its own task.

    Each feeder opens a session of its own; awaited inline it would hold back every
    subscriber registered after it on the same event.
    """
    key = handler.__qualname__
    if key not in _DETACHED:

        async def run(event: Event) -> None:
            _log_failures(handler(event), name=f"digest.{key}")

        run.__qualname__ = f"detached_{key}"
        _DETACHED[key] = run
    return _DETACHED[key]


def register_digest_subscribers() -> None:
    """Subscribe the digest feeders. Idempotent."""
    for name, handler in _SUBSCRIPTIONS:
        event_bus.subscribe_once(name, _detached(handler))
