# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A tracked meeting action is also a task on the project board.

Adding an action creates the task for its owner; editing the action carries
the change onto the task; closing it closes the task; deleting an open action
removes its task. A task moved on the board moves its action (pure mapping).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.meetings.action_tasks import action_status_for, task_status_for
from app.modules.meetings.schemas import ActionRegisterItemCreate, ActionRegisterItemUpdate, MeetingCreate
from app.modules.meetings.service import MeetingService
from app.modules.projects.models import Project
from app.modules.tasks.models import Task
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as sess:
        yield sess


async def _setup(session: AsyncSession) -> tuple[MeetingService, object, str]:
    user = User(email=f"u{uuid.uuid4().hex[:6]}@test.com", hashed_password="x", full_name="Site Manager")
    session.add(user)
    await session.flush()
    project = Project(name="Action Tasks", owner_id=user.id)
    session.add(project)
    await session.flush()
    svc = MeetingService(session)
    meeting = await svc.create_meeting(
        MeetingCreate(project_id=project.id, meeting_type="progress", title="Weekly site", meeting_date="2026-11-20"),
        user_id=str(user.id),
    )
    return svc, meeting, str(user.id)


async def _task(session: AsyncSession, task_id: str) -> Task:
    task = await session.get(Task, uuid.UUID(task_id))
    assert task is not None
    await session.refresh(task)
    return task


@pytest.mark.asyncio
async def test_adding_an_action_puts_a_task_on_the_owners_list(session: AsyncSession) -> None:
    svc, meeting, uid = await _setup(session)
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(description="Clean submittal list", owner_id=uid, due_date="2026-11-28"),
        user_id=uid,
    )
    assert action["task_id"]
    task = await _task(session, action["task_id"])
    assert task.project_id == meeting.project_id
    assert task.title == "Clean submittal list"
    assert str(task.responsible_id) == uid
    assert task.due_date == "2026-11-28"
    assert task.status == "open"
    assert task.meeting_id == str(meeting.id)
    assert task.metadata_["action_item_id"] == action["id"]


@pytest.mark.asyncio
async def test_a_typed_owner_name_travels_as_the_task_assignee_name(session: AsyncSession) -> None:
    svc, meeting, uid = await _setup(session)
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(description="Order rebar", owner_name="Structural sub", due_date="2026-12-01"),
        user_id=uid,
    )
    task = await _task(session, action["task_id"])
    assert task.responsible_id is None
    assert task.metadata_["assignee_name"] == "Structural sub"


@pytest.mark.asyncio
async def test_editing_and_closing_the_action_follows_through_to_the_task(session: AsyncSession) -> None:
    svc, meeting, uid = await _setup(session)
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(description="Check pour", owner_id=uid, due_date="2026-11-28"),
        user_id=uid,
    )
    row = await svc.get_action(uuid.UUID(action["id"]))
    await svc.update_action(
        row, ActionRegisterItemUpdate(description="Check pour sequence", status="in_progress"), user_id=uid
    )
    task = await _task(session, action["task_id"])
    assert task.title == "Check pour sequence"
    assert task.status == "in_progress"

    await svc.update_action(row, ActionRegisterItemUpdate(status="done", closing_meeting_id=meeting.id), user_id=uid)
    assert (await _task(session, action["task_id"])).status == "completed"

    await svc.update_action(row, ActionRegisterItemUpdate(status="open"), user_id=uid)
    assert (await _task(session, action["task_id"])).status == "open"


@pytest.mark.asyncio
async def test_deleting_an_open_action_removes_its_task(session: AsyncSession) -> None:
    svc, meeting, uid = await _setup(session)
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(description="Temporary item", owner_id=uid, due_date="2026-11-30"),
        user_id=uid,
    )
    row = await svc.get_action(uuid.UUID(action["id"]))
    await svc.delete_action(row, user_id=uid)
    await session.flush()
    assert await session.get(Task, uuid.UUID(action["task_id"])) is None


@pytest.mark.asyncio
async def test_completing_the_meeting_does_not_duplicate_a_followed_up_action(session: AsyncSession) -> None:
    svc, meeting, uid = await _setup(session)
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(description="Send minutes", owner_id=uid, due_date="2026-11-29"),
        user_id=uid,
    )
    meeting.status = "scheduled"
    await session.flush()
    await svc.complete_meeting(meeting.id, user_id=uid)
    from sqlalchemy import func, select

    count = (
        await session.execute(select(func.count()).select_from(Task).where(Task.meeting_id == str(meeting.id)))
    ).scalar_one()
    assert count == 1
    assert action["task_id"]


def test_status_mapping_both_ways() -> None:
    assert task_status_for("open") == "open"
    assert task_status_for("in_progress") == "in_progress"
    assert task_status_for("done") == "completed"
    assert task_status_for("cancelled") == "completed"
    assert action_status_for("draft", "open") == "open"
    assert action_status_for("in_progress", "open") == "in_progress"
    assert action_status_for("completed", "open") == "done"
    assert action_status_for("completed", "cancelled") == "cancelled"
    assert action_status_for("open", "done") == "open"
