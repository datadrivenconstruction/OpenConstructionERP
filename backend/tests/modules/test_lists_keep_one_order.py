# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rows created in the same moment keep one order, so no page repeats or skips a row."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.correspondence.models import Correspondence
from app.modules.correspondence.repository import CorrespondenceRepository
from app.modules.integrations.models import IntegrationConfig
from app.modules.ncr.models import NCR
from app.modules.ncr.repository import NCRRepository
from app.modules.notifications.digest_router import get_project_digest
from app.modules.notifications.models import NotificationPreference
from app.modules.notifications.service import NotificationService
from app.modules.projects.models import Project
from app.modules.rfi.models import RFI
from app.modules.rfi.repository import RFIRepository
from app.modules.tasks.models import Task
from app.modules.tasks.repository import TaskRepository
from app.modules.users.models import User
from tests._pg import transactional_session

AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ROWS = 12

Page = Callable[[int, int], Awaitable[tuple[list[Any], int]]]


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _owner_and_project(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    owner = User(email=f"order-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin")
    session.add(owner)
    await session.flush()
    project = Project(name="Order", owner_id=owner.id)
    session.add(project)
    await session.flush()
    return owner.id, project.id


def _rows(kind: str, project: uuid.UUID, owner: uuid.UUID) -> list[Any]:
    make: dict[str, Callable[[int], Any]] = {
        "tasks": lambda i: Task(project_id=project, task_type="task", title=f"{i}", created_by=str(owner)),
        "rfi": lambda i: RFI(project_id=project, rfi_number=f"RFI-{i}", subject="s", question="q", raised_by=owner),
        "ncr": lambda i: NCR(
            project_id=project, ncr_number=f"NCR-{i}", title="n", description="d", ncr_type="material", severity="minor"
        ),
        "correspondence": lambda i: Correspondence(
            project_id=project,
            reference_number=f"C-{i}",
            direction="incoming",
            subject="s",
            correspondence_type="letter",
        ),
    }
    rows = [make[kind.removeprefix("my-")](i) for i in range(ROWS)]
    for row in rows:
        row.id, row.created_at = uuid.uuid4(), AT
    return rows


def _page(kind: str, session: AsyncSession, project: uuid.UUID, owner: uuid.UUID) -> Page:
    if kind == "my-tasks":
        return lambda offset, limit: TaskRepository(session).list_for_user(str(owner), offset=offset, limit=limit)
    if kind == "tasks":
        tasks = TaskRepository(session)
        return lambda offset, limit: tasks.list_for_project(project, offset=offset, limit=limit)
    repository = {"rfi": RFIRepository, "ncr": NCRRepository, "correspondence": CorrespondenceRepository}[kind](session)
    return lambda offset, limit: repository.list_for_project(project, offset=offset, limit=limit)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["tasks", "my-tasks", "rfi", "ncr", "correspondence"])
async def test_pages_of_rows_from_one_moment_are_in_order_of_id(session: AsyncSession, kind: str) -> None:
    owner, project = await _owner_and_project(session)
    rows = _rows(kind, project, owner)
    session.add_all(rows)
    await session.flush()
    page = _page(kind, session, project, owner)

    seen = [row.id for offset in range(0, ROWS, 5) for row in (await page(offset, 5))[0]]

    assert seen == sorted((row.id for row in rows), reverse=True)


@pytest.mark.asyncio
async def test_preferences_come_in_the_order_they_were_made(session: AsyncSession) -> None:
    owner, _ = await _owner_and_project(session)
    rows = [
        NotificationPreference(
            id=uuid.uuid4(),
            user_id=owner,
            event_type=f"event-{i}",
            channel="email",
            created_at=AT + timedelta(days=i % 2),
        )
        for i in range(ROWS)
    ]
    session.add_all(rows)
    await session.flush()

    seen = await NotificationService(session).get_preferences(owner)

    assert [row.id for row in seen] == [row.id for row in sorted(rows, key=lambda row: (row.created_at, row.id))]


@pytest.mark.asyncio
async def test_digest_connectors_come_in_the_order_they_were_made(session: AsyncSession) -> None:
    owner, project = await _owner_and_project(session)
    rows = [
        IntegrationConfig(
            id=uuid.uuid4(), user_id=owner, project_id=project, integration_type="slack", name=f"{i}", created_at=AT
        )
        for i in range(ROWS)
    ]
    session.add_all(rows)
    await session.flush()

    answer = await get_project_digest(project_id=project, user_id=str(owner), session=session)

    assert [connector["id"] for connector in answer.connectors] == sorted(str(row.id) for row in rows)
