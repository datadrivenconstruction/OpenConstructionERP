"""PG: two saves of the same estimate line at the same moment.

Every test runs two real transactions on two connections. The first one has
written and not committed yet when the second one arrives, which is the only
window in which a version check on an unlocked read lets both through.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.boq.models import BOQ, Position
from app.modules.boq.schemas import BulkPositionUpdate, PositionUpdate, SheetEditRequest
from app.modules.boq.service import BOQService
from app.modules.projects.models import Project
from app.modules.users.models import User

_T0 = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
_WAIT = 20


def _resource(rate: str) -> dict[str, Any]:
    return {"code": "SHR-1", "name": "Shared", "type": "material", "unit": "m3", "quantity": "1", "unit_rate": rate}


@pytest_asyncio.fixture
async def factory(pg_engine, monkeypatch):
    """Sessions that really commit. Events are off: their subscribers use another database."""

    async def _quiet(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("app.modules.boq.service._safe_publish", _quiet)
    return async_sessionmaker(bind=pg_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def bill(factory):
    """A committed bill with three lines, removed afterwards."""
    async with factory() as s:
        owner = User(email=f"two-{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name="Two")
        s.add(owner)
        await s.flush()
        project = Project(name="Two writers", owner_id=owner.id, currency="EUR")
        s.add(project)
        await s.flush()
        boq = BOQ(project_id=project.id, name="Bill")
        s.add(boq)
        await s.flush()
        lines = [
            Position(
                boq_id=boq.id,
                ordinal=f"01.{n:03d}",
                description=f"Line {n}",
                unit="m3",
                quantity="10",
                unit_rate="5",
                total="50",
                sort_order=n,
                metadata_={},
                created_at=_T0 + timedelta(minutes=n),
            )
            for n in range(1, 4)
        ]
        s.add_all(lines)
        await s.commit()
        ids = [p.id for p in lines]
    yield boq.id, ids
    async with factory() as s:
        await s.execute(delete(Position).where(Position.boq_id == boq.id))
        await s.execute(delete(BOQ).where(BOQ.id == boq.id))
        await s.execute(delete(Project).where(Project.id == project.id))
        await s.execute(delete(User).where(User.id == owner.id))
        await s.commit()


async def _row(factory, pid: uuid.UUID) -> Position:
    async with factory() as s:
        return (await s.execute(select(Position).where(Position.id == pid))).scalar_one()


async def _set(factory, pids: list[uuid.UUID], **values: Any) -> None:
    async with factory() as s:
        for row in (await s.execute(select(Position).where(Position.id.in_(pids)))).scalars():
            for name, value in values.items():
                setattr(row, name, value)
        await s.commit()


async def _overlap(factory, first, second) -> Any:
    """Run ``second`` while ``first`` has written but not committed; return its result or error."""

    async def _late() -> Any:
        async with factory() as s:
            try:
                result = await second(BOQService(s))
                await s.commit()
                return result
            except HTTPException as exc:
                await s.rollback()
                return exc

    async with factory() as s:
        await first(BOQService(s))
        task = asyncio.create_task(_late())
        await asyncio.sleep(0.7)
        assert not task.done(), "the second save must wait for the first one"
        await s.commit()
    return await asyncio.wait_for(task, _WAIT)


async def test_the_second_save_of_the_same_version_is_refused(factory, bill) -> None:
    _, (pid, *_rest) = bill
    late = await _overlap(
        factory,
        lambda svc: svc.update_position(pid, PositionUpdate(description="First", version=0)),
        lambda svc: svc.update_position(pid, PositionUpdate(description="Second", version=0)),
    )
    assert isinstance(late, HTTPException), "both saves passed the version check"
    assert late.status_code == 409
    row = await _row(factory, pid)
    assert (row.description, row.version) == ("First", 1)
    assert late.detail["code"] == "version_conflict"
    assert late.detail["current_version"] == 1
    assert late.detail["current"]["id"] == str(pid)
    assert late.detail["current"]["description"] == "First"


async def test_a_save_without_a_version_builds_on_the_committed_row(factory, bill) -> None:
    """No version means no refusal, but the total must use the other person's quantity."""
    _, (pid, *_rest) = bill
    await _overlap(
        factory,
        lambda svc: svc.update_position(pid, PositionUpdate(quantity=20)),
        lambda svc: svc.update_position(pid, PositionUpdate(unit_rate=Decimal("7"))),
    )
    row = await _row(factory, pid)
    assert Decimal(row.total) == Decimal(140)
    assert row.version == 2


async def test_a_shared_resource_price_does_not_undo_a_quantity_being_saved(factory, bill) -> None:
    _, (master, other, _third) = bill
    await _set(factory, [master, other], metadata_={"resources": [_resource("5")]})
    await _overlap(
        factory,
        lambda svc: svc.update_position(other, PositionUpdate(quantity=20, long_text="typed meanwhile")),
        lambda svc: svc.update_position(master, PositionUpdate(metadata={"resources": [_resource("7")]})),
    )
    row = await _row(factory, other)
    assert row.metadata_["resources"][0]["unit_rate"] in (7, "7", 7.0)
    assert row.metadata_["gaeb_long_text"] == "typed meanwhile"
    assert Decimal(row.total) == Decimal(140)
    assert row.version == 2


async def test_a_linked_occurrence_rewritten_meanwhile_refuses_the_old_version(factory, bill) -> None:
    _, (source, peer, _third) = bill
    await _set(factory, [source, peer], link_group_id=uuid.uuid4(), link_role="peer")
    late = await _overlap(
        factory,
        lambda svc: svc.update_position(source, PositionUpdate(unit_rate=Decimal("7"), version=0)),
        lambda svc: svc.update_position(peer, PositionUpdate(unit_rate=Decimal("9"), version=0)),
    )
    assert isinstance(late, HTTPException)
    assert late.status_code == 409
    assert late.detail["current"]["unit_rate"] is not None
    assert Decimal((await _row(factory, peer)).unit_rate) == Decimal(7)


async def test_a_sheet_batch_is_refused_whole_when_one_line_moves(factory, bill) -> None:
    boq_id, (a, b, _third) = bill
    late = await _overlap(
        factory,
        lambda svc: svc.update_position(b, PositionUpdate(description="First", version=0)),
        lambda svc: svc.apply_sheet_edits(
            boq_id,
            SheetEditRequest(edits=[{"id": str(p), "version": 0, "fields": {"description": "Sheet"}} for p in (a, b)]),
        ),
    )
    assert isinstance(late, HTTPException)
    assert late.status_code == 409
    assert late.detail["code"] == "version_conflict"
    assert late.detail["ids"] == [str(b)]
    assert [r["description"] for r in late.detail["current"]] == ["First"]
    assert (await _row(factory, a)).description == "Line 1"


async def test_a_bulk_factor_multiplies_the_rate_that_was_just_saved(factory, bill) -> None:
    boq_id, (a, b, _third) = bill
    await _overlap(
        factory,
        lambda svc: svc.update_position(a, PositionUpdate(unit_rate=Decimal("10"))),
        lambda svc: svc.bulk_update_positions(boq_id, BulkPositionUpdate(ids=[a, b], rate_factor=2)),
    )
    assert Decimal((await _row(factory, a)).unit_rate) == Decimal(20)
    assert Decimal((await _row(factory, b)).unit_rate) == Decimal(10)


@pytest.mark.parametrize("round_no", range(3))
async def test_crosswise_saves_of_linked_lines_do_not_deadlock(factory, bill, round_no) -> None:
    """Each edit rewrites the other line, so without an agreed order they wait for each other."""
    _, ids = bill
    await _set(factory, ids, link_group_id=uuid.uuid4(), link_role="peer")

    async def _save(pid: uuid.UUID, rate: int) -> None:
        async with factory() as s:
            await BOQService(s).update_position(pid, PositionUpdate(unit_rate=Decimal(rate)))
            await s.commit()

    await asyncio.wait_for(asyncio.gather(*(_save(p, 11 + n) for n, p in enumerate(ids))), _WAIT)
    rows = [await _row(factory, p) for p in ids]
    assert len({Decimal(r.unit_rate) for r in rows}) == 1
    assert {r.version for r in rows} == {3}
