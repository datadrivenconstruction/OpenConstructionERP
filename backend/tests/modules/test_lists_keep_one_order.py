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
from app.modules.daily_diary.models import DiaryPhoto, WeatherRecord
from app.modules.daily_diary.repository import DiaryPhotoRepository, WeatherRecordRepository
from app.modules.inspections.models import QualityInspection
from app.modules.inspections.repository import InspectionRepository
from app.modules.integrations.models import IntegrationConfig
from app.modules.meetings.models import Meeting
from app.modules.meetings.repository import MeetingRepository
from app.modules.ncr.models import NCR
from app.modules.ncr.repository import NCRRepository
from app.modules.notifications.digest_router import get_project_digest
from app.modules.notifications.models import NotificationPreference
from app.modules.notifications.service import NotificationService
from app.modules.projects.models import Project
from app.modules.punchlist.models import PunchItem
from app.modules.punchlist.repository import PunchListRepository
from app.modules.rfi.models import RFI
from app.modules.rfi.repository import RFIRepository
from app.modules.risk.models import RiskItem
from app.modules.risk.repository import RiskRepository
from app.modules.safety.models import SafetyIncident, SafetyObservation
from app.modules.safety.repository import IncidentRepository, ObservationRepository
from app.modules.tasks.models import Task
from app.modules.tasks.repository import TaskRepository
from app.modules.users.models import User
from tests._pg import transactional_session

AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ROWS = 12
KINDS = [
    "tasks",
    "my-tasks",
    "rfi",
    "ncr",
    "correspondence",
    "inspections",
    "punchlist",
    "incidents",
    "observations",
    "risk",
    "meetings",
    "weather",
    "photos",
]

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
        "inspections": lambda i: QualityInspection(
            project_id=project, inspection_number=f"I-{i}", inspection_type="general", title="i"
        ),
        "punchlist": lambda i: PunchItem(project_id=project, title=f"{i}"),
        "incidents": lambda i: SafetyIncident(
            project_id=project,
            incident_number=f"S-{i}",
            incident_date="2026-05-06",
            incident_type="injury",
            description="d",
        ),
        "observations": lambda i: SafetyObservation(
            project_id=project, observation_number=f"O-{i}", observation_type="unsafe_act", description="d"
        ),
        "risk": lambda i: RiskItem(project_id=project, code=f"R-{i}", title="r"),
        "meetings": lambda i: Meeting(
            project_id=project, meeting_number=f"M-{i}", meeting_type="progress", title="m", meeting_date="2026-05-06"
        ),
        "weather": lambda i: WeatherRecord(project_id=project, captured_at=AT),
        "photos": lambda i: DiaryPhoto(project_id=project, taken_at=AT, file_url=f"/{i}"),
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
    if kind == "photos":
        photos = DiaryPhotoRepository(session)
        return lambda offset, limit: photos.photos_for_project_in_range(project, offset=offset, limit=limit)
    repository = {
        "rfi": RFIRepository,
        "ncr": NCRRepository,
        "correspondence": CorrespondenceRepository,
        "inspections": InspectionRepository,
        "punchlist": PunchListRepository,
        "incidents": IncidentRepository,
        "observations": ObservationRepository,
        "risk": RiskRepository,
        "meetings": MeetingRepository,
        "weather": WeatherRecordRepository,
    }[kind](session)
    return lambda offset, limit: repository.list_for_project(project, offset=offset, limit=limit)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_pages_of_rows_from_one_moment_are_in_order_of_id(session: AsyncSession, kind: str) -> None:
    owner, project = await _owner_and_project(session)
    rows = _rows(kind, project, owner)
    session.add_all(rows)
    await session.flush()
    page = _page(kind, session, project, owner)

    seen = [row.id for offset in range(0, ROWS, 5) for row in (await page(offset, 5))[0]]

    assert seen == sorted((row.id for row in rows), reverse=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["attendees", "metadata", "metadata_", "attendance_records", "registry", "nothing"])
async def test_meetings_sorted_by_what_has_no_order_come_latest_first(session: AsyncSession, name: str) -> None:
    owner, project = await _owner_and_project(session)
    rows = _rows("meetings", project, owner)
    for day, row in enumerate(rows, 1):
        row.meeting_date = f"2026-05-{day:02}"
    session.add_all(rows)
    await session.flush()

    seen, _ = await MeetingRepository(session).list_for_project(project, sort_by=name, sort_order="asc")

    assert [row.id for row in seen] == [row.id for row in reversed(rows)]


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
