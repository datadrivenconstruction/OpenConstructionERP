"""Snapshot totals leave out a provisional line priced without a total.

A Bedarfsposition ohne Gesamtbetrag carries a unit rate and an amount, but
every rollup of the bill skips it. A snapshot that summed it anyway reported a
total the bill never had, and the version compare showed that figure as the
total before and after.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _bill(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    from app.modules.boq.models import BOQ, Position
    from app.modules.projects.models import Project

    project = Project(name=f"Snap {uuid.uuid4().hex[:6]}", currency="EUR", region="DACH", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Tender bill", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    priced = Position(
        boq_id=boq.id,
        ordinal="1.1",
        description="Concrete C30/37",
        unit="m3",
        quantity="10",
        unit_rate="100.00",
        total="1000.00",
        sort_order=0,
        metadata_={},
    )
    provisional = Position(
        boq_id=boq.id,
        ordinal="1.2",
        description="Extra dewatering if required",
        unit="h",
        quantity="5",
        unit_rate="100.00",
        total="500.00",
        sort_order=1,
        metadata_={"gaeb_provis": "WithoutTotal"},
    )
    session.add_all([priced, provisional])
    await session.flush()
    return boq.id, priced.id


async def test_snapshot_total_and_compare_match_the_bill(session: AsyncSession) -> None:
    from app.modules.boq.models import Position
    from app.modules.boq.service import BOQService

    boq_id, priced_id = await _bill(session)
    service = BOQService(session)

    snap_a = await service.create_snapshot(boq_id, name="Before")
    await session.flush()
    structured = await service.get_boq_structured(boq_id)
    assert Decimal(str(structured.direct_cost)) == Decimal("1000.00")
    assert Decimal(snap_a.total_value) == Decimal("1000.00")
    snap_a_id = snap_a.id

    await session.execute(update(Position).where(Position.id == priced_id).values(quantity="12", total="1200.00"))
    await session.flush()
    session.expire_all()
    snap_b = await service.create_snapshot(boq_id, name="After")
    await session.flush()

    diff = await service.compare_snapshots(boq_id, snap_a_id, snap_b.id)
    assert Decimal(diff["summary"]["total_a"]) == Decimal("1000.00")
    assert Decimal(diff["summary"]["total_b"]) == Decimal("1200.00")
    assert Decimal(diff["summary"]["total_change_amount"]) == Decimal("200.00")
