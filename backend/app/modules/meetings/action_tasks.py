# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Keep each tracked meeting action and its project task in step.

A live action owned by someone is work the project has to follow up, so it is
also a task on the project's task board and in its owner's My Tasks. The action
row keeps the link in ``metadata["task_id"]``; the task keeps
``metadata["action_item_id"]`` so a status change on the board flows back to the
register (see ``events.py``).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.json_merge import merge_metadata
from app.modules.meetings.models import Meeting, MeetingActionItem

logger = logging.getLogger(__name__)

TASK_SOURCE = "meeting_action_item"

# Action status -> task status. A cancelled action has no task column of its own;
# the task is closed with a result that says so.
_TASK_STATUS_FOR_ACTION = {
    "open": "open",
    "in_progress": "in_progress",
    "done": "completed",
    "cancelled": "completed",
}


def task_status_for(action_status: str) -> str:
    """Return the task status that mirrors an action status."""
    return _TASK_STATUS_FOR_ACTION.get(action_status, "open")


def action_status_for(task_status: str, current_action_status: str) -> str:
    """Return the action status that mirrors a task status.

    A completed task closes the action as done, except one already cancelled.
    A draft task is still owed work, so it reads as open.
    """
    if task_status == "completed":
        return current_action_status if current_action_status in {"done", "cancelled"} else "done"
    if task_status == "in_progress":
        return "in_progress"
    return "open"


def linked_task_id(row: MeetingActionItem) -> uuid.UUID | None:
    """Return the id of the task linked to an action, if any."""
    raw = (row.metadata_ or {}).get("task_id")
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


def _assignee(row: MeetingActionItem) -> dict[str, Any]:
    """The task assignee fields an action owner maps to."""
    contact_id = (row.metadata_ or {}).get("owner_contact_id")
    if contact_id:
        return {"assignee_contact_id": uuid.UUID(str(contact_id))}
    return {
        "responsible_id": row.owner_id or None,
        "assignee_contact_id": None,
        "metadata": {"assignee_name": None if row.owner_id else (row.owner_name or None)},
    }


async def create_task_for_action(
    session: AsyncSession,
    row: MeetingActionItem,
    meeting: Meeting,
    *,
    user_id: str | None,
) -> uuid.UUID | None:
    """Create the project task for a live action and link both ways."""
    from app.modules.tasks.schemas import TaskCreate
    from app.modules.tasks.service import TaskService

    if linked_task_id(row) is not None or row.status not in {"open", "in_progress"}:
        return linked_task_id(row)
    assignee = _assignee(row)
    metadata = {
        "source": TASK_SOURCE,
        "action_item_id": str(row.id),
        **assignee.pop("metadata", {}),
    }
    data = TaskCreate(
        project_id=row.project_id,
        task_type="task",
        title=row.description[:500],
        description=f"Auto-created from meeting {meeting.meeting_number}: {meeting.title}"[:5000],
        due_date=row.due_date,
        meeting_id=str(meeting.id),
        status=task_status_for(row.status),
        priority="normal",
        metadata=metadata,
        **assignee,
    )
    task = await TaskService(session).create_task(data, user_id=user_id)
    row.metadata_ = merge_metadata(row.metadata_, {"task_id": str(task.id)})
    await session.flush()
    return task.id


async def sync_task_from_action(
    session: AsyncSession,
    row: MeetingActionItem,
    changed: set[str],
    *,
    user_id: str | None,
) -> None:
    """Carry an action edit onto its linked task."""
    from app.modules.tasks.models import Task
    from app.modules.tasks.schemas import TaskUpdate
    from app.modules.tasks.service import TaskService

    task_id = linked_task_id(row)
    if task_id is None:
        return
    task = await session.get(Task, task_id)
    if task is None:
        row.metadata_ = merge_metadata(row.metadata_, {"task_id": None})
        return
    service = TaskService(session)
    target = task_status_for(row.status)

    # A completed task only accepts a reopening, so reopen first, then edit.
    if task.status == "completed" and target != "completed":
        await service.update_task(task_id, TaskUpdate(status=target), current_user_id=user_id)

    fields: dict[str, Any] = {}
    if "description" in changed:
        fields["title"] = row.description[:500]
    if "due_date" in changed:
        fields["due_date"] = row.due_date
    if changed & {"owner_id", "owner_name", "owner_contact_id"}:
        fields.update(_assignee(row))
    if target != "completed" and task.status != target:
        fields["status"] = target
    # A task that stays completed is read-only; its closed state wins.
    if fields and task.status != "completed":
        await service.update_task(task_id, TaskUpdate(**fields), current_user_id=user_id)

    if target == "completed" and task.status != "completed":
        result = "Cancelled in the meeting" if row.status == "cancelled" else None
        await service.complete_task(task_id, result=result, current_user_id=user_id)


async def drop_task_for_action(session: AsyncSession, row: MeetingActionItem, *, user_id: str | None) -> None:
    """Delete the linked task when its action is deleted, unless work on it was finished."""
    from app.modules.tasks.models import Task
    from app.modules.tasks.service import TaskService

    task_id = linked_task_id(row)
    if task_id is None:
        return
    task = await session.get(Task, task_id)
    if task is None or task.status == "completed":
        return
    await TaskService(session).delete_task(task_id, current_user_id=user_id)
