"""PG: records that carry a version refuse the second of two overlapping saves.

One case per module that compares the client's version in Python. The first save
has written and not committed when the second one, made on the same version,
arrives on its own connection.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.projects.models import Project
from app.modules.users.models import User


@pytest_asyncio.fixture
async def factory(pg_engine, monkeypatch):
    """Sessions that really commit. Events are off: their subscribers use another database."""
    from app.core.events import EventBus

    async def _quiet(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(EventBus, "publish", _quiet)
    return async_sessionmaker(bind=pg_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def project(factory):
    async with factory() as s:
        owner = User(email=f"stale-{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name="Stale")
        s.add(owner)
        await s.flush()
        row = Project(name="Overlap", owner_id=owner.id, currency="EUR")
        s.add(row)
        await s.commit()
    yield row
    async with factory() as s:
        await s.execute(delete(Project).where(Project.id == row.id))
        await s.execute(delete(User).where(User.id == owner.id))
        await s.commit()


def _punch(project):
    from app.modules.punchlist.models import PunchItem
    from app.modules.punchlist.router import update_item
    from app.modules.punchlist.schemas import PunchItemUpdate
    from app.modules.punchlist.service import PunchListService

    row = PunchItem(project_id=project.id, title="Start", description="Start")

    async def save(s, rid, text):
        await update_item(
            rid, PunchItemUpdate(title=text, version=1), s, str(project.owner_id), None, None, PunchListService(s)
        )

    return row, "title", save


def _inspection(project):
    from app.modules.inspections.models import QualityInspection
    from app.modules.inspections.router import update_inspection
    from app.modules.inspections.schemas import InspectionUpdate
    from app.modules.inspections.service import InspectionService

    row = QualityInspection(project_id=project.id, inspection_number="I-1", inspection_type="general", title="Start")

    async def save(s, rid, text):
        await update_inspection(
            rid, InspectionUpdate(title=text, version=1), s, str(project.owner_id), None, None, InspectionService(s)
        )

    return row, "title", save


def _diary(project):
    from app.modules.daily_diary.models import DailyDiary
    from app.modules.daily_diary.router import update_diary
    from app.modules.daily_diary.schemas import DailyDiaryUpdate
    from app.modules.daily_diary.service import DailyDiaryService

    row = DailyDiary(project_id=project.id, diary_date="2026-01-05", notes="Start")

    async def save(s, rid, text):
        await update_diary(
            rid, DailyDiaryUpdate(notes=text, version=1), s, str(project.owner_id), None, None, DailyDiaryService(s)
        )

    return row, "notes", save


def _diary_merge(project):
    from app.core.offline_merge import OfflineMergeRequest
    from app.modules.daily_diary.router import merge_diary
    from app.modules.daily_diary.service import DailyDiaryService

    row, column, _save = _diary(project)

    async def save(s, rid, text):
        body = OfflineMergeRequest(base_version=1, against_version=1, fields={"notes": text})
        await merge_diary(rid, body, s, str(project.owner_id), None, DailyDiaryService(s))

    return row, column, save


def _takeoff(project):
    from app.modules.takeoff.models import TakeoffMeasurement
    from app.modules.takeoff.schemas import TakeoffMeasurementUpdate
    from app.modules.takeoff.service import TakeoffService

    row = TakeoffMeasurement(project_id=project.id, type="count", group_name="Start")

    async def save(s, rid, text):
        await TakeoffService(s).update_measurement(rid, TakeoffMeasurementUpdate(group_name=text, version=1))

    return row, "group_name", save


def _bid_outcome(project):
    from app.modules.win_loss.models import BidOutcome
    from app.modules.win_loss.schemas import BidOutcomeUpdate
    from app.modules.win_loss.service import WinLossService

    row = BidOutcome(title="Start", project_id=project.id)

    async def save(s, rid, text):
        await WinLossService(s).update(rid, BidOutcomeUpdate(title=text, version=1), str(project.owner_id))

    return row, "title", save


def _scorecard(project):
    from app.modules.bid_no_bid.models import BidNoBidScorecard
    from app.modules.bid_no_bid.schemas import ScorecardUpdate
    from app.modules.bid_no_bid.service import BidNoBidService

    row = BidNoBidScorecard(project_id=project.id, tender_id=uuid.uuid4(), notes={"client": "Start"})

    async def save(s, rid, text):
        svc = BidNoBidService(s)
        await svc.update(await svc.card(rid), ScorecardUpdate(notes={"client": text}, version=1), None)

    return row, "notes", save


def _bid_day(project):
    from app.modules.bid_day.models import BidDayBoard, BidDayRow
    from app.modules.bid_day.router import _load
    from app.modules.bid_day.schemas import RowUpdate

    row = BidDayBoard(project_id=project.id, tender_id=uuid.uuid4(), currency="EUR")
    row.rows.append(BidDayRow(name="Start"))

    async def save(s, rid, text):
        svc, board = await _load(rid, s, str(project.owner_id), write=True)
        await svc.update_row(board, board.rows[0].id, RowUpdate(name=text, rev=1), None)

    return row, None, save


def _block_graph(project):
    from app.modules.eac.models import EacBlockGraph
    from app.modules.eac.router import update_block_graph
    from app.modules.eac.schemas_graph import GraphUpdate

    row = EacBlockGraph(tenant_id=project.owner_id, name="Start")

    async def save(s, rid, text):
        await update_block_graph(
            rid, GraphUpdate(name=text, blocks=[], connections=[], expected_revision=start[0]), str(project.owner_id), s
        )

    start = [1]
    row._start = start  # type: ignore[attr-defined]
    return row, "name", save


CASES = [
    _punch,
    _inspection,
    _diary,
    _diary_merge,
    _takeoff,
    _bid_outcome,
    _scorecard,
    _bid_day,
    _block_graph,
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.__name__.strip("_"))
async def test_the_second_overlapping_save_gets_a_409(factory, project, case) -> None:
    row, column, save = case(project)
    async with factory() as s:
        s.add(row)
        await s.commit()
        if hasattr(row, "_start"):
            row._start[0] = row.revision
        rid, model = row.id, type(row)

    async def _late() -> HTTPException | None:
        async with factory() as s:
            try:
                await save(s, rid, "Second")
                await s.commit()
            except HTTPException as exc:
                await s.rollback()
                return exc
            return None

    try:
        async with factory() as s:
            await save(s, rid, "First")
            await s.flush()
            task = asyncio.create_task(_late())
            await asyncio.sleep(0.7)
            await s.commit()
        late = await asyncio.wait_for(task, 20)
        async with factory() as s:
            stored = await s.get(model, rid)
            value = stored.rows[0].name if column is None else getattr(stored, column)
        assert "First" in str(value), "the second save overwrote the first one"
        assert late is not None
        assert late.status_code == 409
    finally:
        async with factory() as s:
            await s.execute(delete(model).where(model.id == rid))
            await s.commit()
