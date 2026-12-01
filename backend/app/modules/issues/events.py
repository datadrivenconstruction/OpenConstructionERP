# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register events.

Published (all after commit, ``source_module="oe_issues"``):

* ``issues.guest_response.created`` - a guest replied on an issue through a link.
  ``{response_id, project_id, source, source_id, kind, share_link_id, guest_name,
  guest_company, title, assignee}``
* ``issues.register.exported`` - a register export was stored as a document.
  ``{project_id, document_id, format, rows, exported_by}``
* ``issues.share_link.created`` - a guest link over an issue set was minted.
  ``{project_id, share_link_id, permission, saved_view_id, created_by}``
* ``issues.share_link.revoked`` - ``{project_id, share_link_id, revoked_by}``

Subscribed, to tell an assignee about new work (``rfi.assigned`` already has
its own subscriber in the notifications module, so it is not repeated here):

* ``punchlist.item.created`` / ``punchlist.item.updated`` (``assigned_to`` changed)
* ``task.assigned`` for issue-type tasks
* ``issues.guest_response.created`` - the assignee, or the project owner when
  the issue has no user to tell.

Due and overdue reminders are not sent from here: ``issues.deadlines`` feeds
the deadlines sweeper, which owns nudging.
"""

from __future__ import annotations

import logging
import uuid

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)

PUBLISHED_EVENTS: tuple[str, ...] = (
    "issues.guest_response.created",
    "issues.register.exported",
    "issues.share_link.created",
    "issues.share_link.revoked",
)


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def _user_exists(session: object, user_id: uuid.UUID) -> bool:
    from sqlalchemy import select

    from app.modules.users.models import User

    return (await session.execute(select(User.id).where(User.id == user_id))).first() is not None  # type: ignore[attr-defined]


async def notify_assignee(
    *,
    assignee: object,
    actor: object,
    source: str,
    entity_type: str,
    entity_id: str,
    title: str,
    action_url: str,
) -> bool:
    """Tell a user an issue is now theirs. Skips self-assignment and non-user assignees (contacts, free text)."""
    uid = _uuid(assignee)
    if uid is None or (actor and _uuid(actor) == uid):
        return False
    from app.database import async_session_factory
    from app.modules.notifications.service import NotificationService

    try:
        async with async_session_factory() as session:
            if not await _user_exists(session, uid):
                return False
            await NotificationService(session).create(
                user_id=uid,
                notification_type="issue_assigned",
                title_key="notifications.issues.assigned.title",
                body_key="notifications.issues.assigned.body",
                body_context={"source": source, "title": title or ""},
                entity_type=entity_type,
                entity_id=entity_id,
                action_url=action_url,
            )
            await session.commit()
            return True
    except Exception:  # noqa: BLE001 - a notification must never break the write that caused it
        logger.warning("issues: assignment notification failed", exc_info=True)
        return False


async def _on_punch_created(event: Event) -> None:
    data = event.data or {}
    if not data.get("assigned_to"):
        return
    item_id = str(data.get("item_id") or "")
    await notify_assignee(
        assignee=data.get("assigned_to"),
        actor=data.get("created_by"),
        source="punch",
        entity_type="punch_item",
        entity_id=item_id,
        title=str(data.get("title") or ""),
        action_url=f"/punchlist?highlight={item_id}",
    )


async def _on_punch_updated(event: Event) -> None:
    data = event.data or {}
    if "assigned_to" not in (data.get("updated_fields") or []) or not data.get("assigned_to"):
        return
    item_id = str(data.get("item_id") or "")
    await notify_assignee(
        assignee=data.get("assigned_to"),
        actor=data.get("updated_by"),
        source="punch",
        entity_type="punch_item",
        entity_id=item_id,
        title=str(data.get("title") or ""),
        action_url=f"/punchlist?highlight={item_id}",
    )


async def _on_task_assigned(event: Event) -> None:
    """Only issue-type tasks: plain to-dos are the tasks module's business."""
    data = event.data or {}
    task_id = _uuid(data.get("task_id"))
    if task_id is None:
        return
    from app.database import async_session_factory
    from app.modules.issues.sources import ISSUE_TASK_TYPES
    from app.modules.tasks.models import Task

    try:
        async with async_session_factory() as session:
            task = await session.get(Task, task_id)
            if task is None or task.task_type not in ISSUE_TASK_TYPES:
                return
    except Exception:  # noqa: BLE001
        logger.debug("issues: task lookup failed", exc_info=True)
        return
    await notify_assignee(
        assignee=data.get("responsible_id"),
        actor=data.get("assigned_by"),
        source="task",
        entity_type="task",
        entity_id=str(task_id),
        title=str(data.get("title") or ""),
        action_url=f"/tasks?id={task_id}",
    )


async def _on_guest_response(event: Event) -> None:
    """A guest replied: tell the assignee, else the project owner."""
    data = event.data or {}
    project_id = _uuid(data.get("project_id"))
    if project_id is None:
        return
    from app.database import async_session_factory
    from app.modules.notifications.service import NotificationService
    from app.modules.projects.models import Project

    try:
        async with async_session_factory() as session:
            target = _uuid(data.get("assignee"))
            if target is None or not await _user_exists(session, target):
                project = await session.get(Project, project_id)
                target = project.owner_id if project is not None else None
            if target is None:
                return
            source, source_id = data.get("source"), data.get("source_id")
            await NotificationService(session).create(
                user_id=target,
                notification_type="issue_guest_response",
                title_key="notifications.issues.guest_response.title",
                body_key="notifications.issues.guest_response.body",
                body_context={
                    "guest": data.get("guest_name") or "",
                    "company": data.get("guest_company") or "-",
                    "title": data.get("title") or "",
                },
                # entity_id is 36 chars wide: the source names the module, the id the record.
                entity_type=str(source),
                entity_id=str(source_id),
                action_url=f"/issues?project={project_id}&issue={source}:{source_id}",
                metadata={"response_id": data.get("response_id"), "share_link_id": data.get("share_link_id")},
            )
            await session.commit()
    except Exception:  # noqa: BLE001
        logger.warning("issues: guest response notification failed", exc_info=True)


_SUBSCRIPTIONS = (
    ("punchlist.item.created", _on_punch_created),
    ("punchlist.item.updated", _on_punch_updated),
    ("task.assigned", _on_task_assigned),
    ("issues.guest_response.created", _on_guest_response),
)


def register_subscribers() -> None:
    for name, handler in _SUBSCRIPTIONS:
        event_bus.subscribe_once(name, handler)
