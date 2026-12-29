# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A register says how much it holds, and its search and filters read all of it.

Every case stores more rows than one page and looks for the oldest one, the row
a screen that only narrows what it loaded can never find.
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ
from app.modules.boq.router import router as boq_router
from app.modules.contacts.models import Contact
from app.modules.correspondence.models import Correspondence
from app.modules.correspondence.router import router as correspondence_router
from app.modules.projects.models import Project
from app.modules.projects.router import router as projects_router
from app.modules.rfi.models import RFI
from app.modules.rfi.router import router as rfi_router
from app.modules.schedule.models import Activity, Schedule, ScheduleRelationship
from app.modules.schedule.router import router as schedule_router
from app.modules.tasks.models import Task
from app.modules.tasks.router import router as tasks_router
from app.modules.users.models import User
from app.modules.validation.models import ValidationReport
from app.modules.validation.router import router as validation_router
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

START = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


@pytest_asyncio.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session, role="admin")


@pytest_asyncio.fixture
async def project(session: AsyncSession, owner: User) -> Project:
    return await make_project(session, owner, PACKS[0])


async def _store(session: AsyncSession, rows: list) -> None:
    """Store the rows oldest first, one minute apart."""
    for minute, row in enumerate(rows):
        row.created_at = START + timedelta(minutes=minute)
    session.add_all(rows)
    await session.commit()


async def _read(router, session: AsyncSession, owner: User, path: str = "/", **params: object) -> dict:
    async with http(make_app(router, "", session, owner.id)) as client:
        response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _task(project: Project, owner: User, title: str, **fields: object) -> Task:
    values = {"task_type": "task", "status": "open", "created_by": str(owner.id), **fields}
    return Task(project_id=project.id, title=title, **values)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/", "/my-tasks/"])
async def test_the_board_counts_and_finds_tasks_behind_the_page(session, owner, project, path) -> None:
    painter = await make_user(session)
    painter.full_name = "Zoë Painter"
    await _store(
        session,
        [
            _task(project, owner, "Order the crane", status="draft", task_type="decision"),
            _task(project, owner, "Second coat", responsible_id=painter.id),
            _task(project, owner, "Sweep", metadata_={"assignee_name": "Night crew"}),
            *(_task(project, owner, f"Task {i}") for i in range(12)),
        ],
    )
    scope = {"project_id": project.id} if path == "/" else {}

    page = await _read(tasks_router, session, owner, path, limit=10, **scope)
    assert (len(page["items"]), page["total"]) == (10, 15)
    assert page["status_counts"] == {"draft": 1, "open": 14}
    assert "Order the crane" not in [t["title"] for t in page["items"]]

    for typed, title in (("crane order", "Order the crane"), ("zoe", "Second coat"), ("night crew", "Sweep")):
        found = await _read(tasks_router, session, owner, path, limit=10, search=typed, **scope)
        assert [t["title"] for t in found["items"]] == [title], typed
        assert found["total"] == 1

    decisions = await _read(tasks_router, session, owner, path, limit=10, type="decision", **scope)
    assert decisions["total"] == 1


@pytest.mark.asyncio
async def test_a_search_never_counts_somebody_elses_private_task(session, owner, project) -> None:
    other = await make_user(session)
    await _store(session, [_task(project, other, "Private crane", is_private=True), _task(project, owner, "Crane")])
    page = await _read(tasks_router, session, owner, project_id=project.id, search="crane")
    assert (page["total"], page["status_counts"]) == (1, {"open": 1})


def _letter(project: Project, number: int, subject: str, **fields: object) -> Correspondence:
    return Correspondence(
        project_id=project.id,
        reference_number=f"COR-{number:03d}",
        direction="outgoing",
        subject=subject,
        correspondence_type="letter",
        **fields,
    )


@pytest.mark.asyncio
async def test_a_letter_is_found_by_number_subject_and_party(session, owner, project) -> None:
    supplier = Contact(contact_type="supplier", company_name="Müller Stahlbau")
    session.add(supplier)
    await session.flush()
    heating = "Is\u0131tma tesisat\u0131 gecikme bildirimi"
    istanbul = "\u0130stanbul \u015fantiyesi eri\u015fim yaz\u0131s\u0131"
    await _store(
        session,
        [
            _letter(project, 1, heating),
            _letter(project, 2, istanbul),
            _letter(
                project, 3, "Access", from_contact_id="main-contractor", to_contact_ids=["\u0130\u015fveren vekili"]
            ),
            _letter(project, 4, "Delivery", from_contact_id=str(supplier.id)),
            _letter(project, 5, "Drawings", to_contact_ids=[str(supplier.id), "owner-rep"]),
            *(_letter(project, 100 + i, f"Routine {i}") for i in range(12)),
        ],
    )

    async def subjects(typed: str) -> list[str]:
        page = await _read(correspondence_router, session, owner, project_id=project.id, limit=10, search=typed)
        assert page["total"] == len(page["items"])
        return [c["subject"] for c in page["items"]]

    assert await subjects("COR-001") == [heating]
    assert await subjects("ISITMA") == [heating]
    assert await subjects("istanbul") == [istanbul]
    assert await subjects("santiyesi erisim yazisi") == [istanbul]
    assert await subjects("main-contractor") == ["Access"]
    assert await subjects("isveren") == ["Access"]
    assert await subjects("muller") == ["Drawings", "Delivery"]
    assert await subjects("100%_") == []

    whole = await _read(correspondence_router, session, owner, project_id=project.id, limit=10)
    assert (len(whole["items"]), whole["total"]) == (10, 17)


@pytest.mark.asyncio
async def test_the_quick_views_and_tiles_of_the_rfi_register_agree(session, owner, project) -> None:
    other = await make_user(session)
    today = datetime.now(UTC).date()

    def rfi(number: int, **fields: object) -> RFI:
        values = {"status": "open", "raised_by": other.id, **fields}
        return RFI(project_id=project.id, rfi_number=f"RFI-{number:03d}", subject="s", question="q", **values)

    past, moment = str(today - timedelta(days=3)), (datetime.now(UTC) - timedelta(hours=30)).isoformat()
    await _store(
        session,
        [
            rfi(1, raised_by=owner.id, priority="high", discipline="structural"),
            rfi(2, ball_in_court=owner.id, assigned_to=other.id),
            rfi(3, assigned_to=owner.id),
            rfi(4, ball_in_court=other.id, assigned_to=owner.id),
            rfi(5, assigned_to=owner.id, status="answered", response_due_date=past),
            rfi(6, response_due_date=past),
            rfi(7, response_due_date=moment),
            rfi(8, response_due_date=str(today)),
            rfi(9, response_due_date="as agreed"),
            *(rfi(100 + i) for i in range(12)),
        ],
    )

    async def numbers(**params: str) -> list[str]:
        page = await _read(rfi_router, session, owner, project_id=project.id, limit=10, **params)
        assert page["total"] == len(page["items"])
        return [r["rfi_number"] for r in reversed(page["items"])]

    assert await numbers(view="mine") == ["RFI-001"]
    assert await numbers(view="awaiting") == ["RFI-002", "RFI-003"]
    assert await numbers(view="overdue") == ["RFI-006", "RFI-007"]
    assert await numbers(priority="high", discipline="structural") == ["RFI-001"]
    assert await numbers(view="mine", priority="low") == []

    stats = await _read(rfi_router, session, owner, "/stats/", project_id=project.id)
    assert (stats["total"], stats["overdue"], stats["awaiting_me"]) == (21, 2, 2)


@pytest.mark.asyncio
async def test_a_bare_list_carries_its_total_in_a_header(session, owner, project) -> None:
    session.add_all(BOQ(project_id=project.id, name=f"Bill {i}") for i in range(4))
    await session.commit()
    async with http(make_app(boq_router, "", session, owner.id)) as client:
        bills = await client.get("/boqs/", params={"project_id": str(project.id), "limit": 3})
    assert (len(bills.json()), bills.headers["X-Total-Count"]) == (3, "4")

    member = await make_user(session)
    for pack in PACKS:
        await make_project(session, member, pack)
    app = make_app(projects_router, "", session, member.id, role="editor")
    async with http(app) as client:
        projects = await client.get("/", params={"limit": 2})
    assert (len(projects.json()), projects.headers["X-Total-Count"]) == (2, "3")


@pytest.mark.asyncio
async def test_every_link_of_a_programme_can_be_read(session, owner, project) -> None:
    programme = Schedule(project_id=project.id, name="Main")
    session.add(programme)
    await session.flush()
    bars = [
        Activity(schedule_id=programme.id, name=f"Bar {i}", start_date="2026-03-01", end_date="2026-03-05")
        for i in range(6)
    ]
    session.add_all(bars)
    await session.flush()
    links = [
        ScheduleRelationship(schedule_id=programme.id, predecessor_id=a.id, successor_id=b.id)
        for a, b in itertools.pairwise(bars)
    ]
    await _store(session, links)

    async with http(make_app(schedule_router, "", session, owner.id)) as client:
        path = f"/schedules/{programme.id}/relationships/"
        pages = [await client.get(path, params={"limit": 2, "offset": offset}) for offset in (0, 2, 4)]
    assert [link["id"] for page in pages for link in page.json()] == [str(link.id) for link in links]
    assert {page.headers["X-Total-Count"] for page in pages} == {"5"}


@pytest.mark.asyncio
async def test_the_last_check_of_a_bill_is_found_behind_newer_ones(session, owner, project) -> None:
    def report(target: str) -> ValidationReport:
        return ValidationReport(
            project_id=project.id, target_type="boq", target_id=target, rule_set="boq_quality", status="passed"
        )

    wanted = report("bill-1")
    await _store(session, [report("bill-1"), wanted, *(report("bill-2") for _ in range(3))])
    params = {"project_id": project.id, "target_type": "boq", "target_id": "bill-1", "limit": 1}
    found = await _read(validation_router, session, owner, "/reports/", **params)
    assert [row["id"] for row in found] == [str(wanted.id)]
