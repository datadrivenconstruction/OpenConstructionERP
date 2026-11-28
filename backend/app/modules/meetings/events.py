# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Meetings event handlers: a task moved on the board moves its meeting action.

A task created from a tracked action carries ``metadata["action_item_id"]``.
When the task's status changes, the action in the meeting register follows, so
the next meeting of the series sees the real state. Best effort: a failure is
logged and never breaks the task write that triggered it.
"""

import logging
import uuid
from datetime import UTC, datetime

from app.core.events import Event, event_bus
from app.core.json_merge import merge_metadata
from app.database import async_session_factory

logger = logging.getLogger(__name__)


def _uuid(raw: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


async def _on_task_updated(event: Event) -> None:
    data = event.data or {}
    if "status" not in (data.get("updated_fields") or []):
        return
    task_id = _uuid(data.get("task_id"))
    if task_id is None:
        return
    try:
        from app.modules.meetings.action_tasks import TASK_SOURCE, action_status_for
        from app.modules.meetings.models import MeetingActionItem
        from app.modules.tasks.models import Task

        async with async_session_factory() as session:
            task = await session.get(Task, task_id)
            meta = (task.metadata_ or {}) if task is not None else {}
            action_id = _uuid(meta.get("action_item_id"))
            if task is None or meta.get("source") != TASK_SOURCE or action_id is None:
                return
            row = await session.get(MeetingActionItem, action_id)
            if row is None:
                return
            new_status = action_status_for(task.status, row.status)
            if new_status == row.status:
                return
            row.status = new_status
            if new_status in {"done", "cancelled"}:
                row.closed_at = row.closed_at or datetime.now(UTC)
            else:
                row.closed_at = None
                row.closed_in_meeting_id = None
            await session.commit()
            logger.info("Action item %s follows task %s to %s", action_id, task_id, new_status)
    except Exception:
        logger.warning("Meeting action sync from task %s failed", task_id, exc_info=True)


async def _on_task_deleted(event: Event) -> None:
    task_id = _uuid((event.data or {}).get("task_id"))
    if task_id is None:
        return
    try:
        from sqlalchemy import select

        from app.modules.meetings.models import MeetingActionItem

        async with async_session_factory() as session:
            project_id = _uuid((event.data or {}).get("project_id"))
            stmt = select(MeetingActionItem)
            if project_id is not None:
                stmt = stmt.where(MeetingActionItem.project_id == project_id)
            for row in (await session.execute(stmt)).scalars():
                if (row.metadata_ or {}).get("task_id") == str(task_id):
                    row.metadata_ = merge_metadata(row.metadata_, {"task_id": None})
            await session.commit()
    except Exception:
        logger.warning("Meeting action unlink for deleted task %s failed", task_id, exc_info=True)


event_bus.subscribe_once("tasks.task.updated", _on_task_updated)
event_bus.subscribe_once("tasks.task.deleted", _on_task_deleted)
