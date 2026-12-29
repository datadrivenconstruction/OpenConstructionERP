# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A new snapshot stores the total of the editor; an old one keeps its sum and says so."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQSnapshot
from app.modules.boq.router import list_snapshots
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, mixed_bill

ADMIN: dict[str, Any] = {"sub": str(uuid.uuid4()), "role": "admin"}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.mark.asyncio
async def test_new_and_old_snapshots_are_told_apart(session: AsyncSession) -> None:
    """2,239.00 with markups and conversion; the old record is 1,000 + 1,000 + 90 as typed."""
    _, boq_id = await mixed_bill(session)
    old = BOQSnapshot(boq_id=boq_id, name="Old", description="", snapshot_data={"positions": []}, total_value="2090")
    session.add(old)
    service = BOQService(session)
    new = await service.create_snapshot(boq_id, name="New")

    listed = {
        s.name: s.model_dump(mode="json")
        for s in await list_snapshots(boq_id, ADMIN["sub"], ADMIN, session, service=service)
    }

    assert Decimal(new.total_value) == (await service.get_boq_structured(boq_id)).grand_total
    assert Decimal(listed["New"]["grand_total"]) == Decimal("2239.00")
    assert (listed["New"]["grand_total_basis"], listed["New"]["currency"]) == ("grand_total", "EUR")
    assert listed["New"]["is_total_complete"] is True
    assert Decimal(listed["Old"]["grand_total"]) == Decimal("2090")
    assert (listed["Old"]["grand_total_basis"], listed["Old"]["is_total_complete"]) == ("positions_only", None)


@pytest.mark.asyncio
async def test_a_snapshot_remembers_the_money_it_left_out(session: AsyncSession) -> None:
    _, boq_id = await mixed_bill(session)
    await add_line(session, boq_id, "6", "2", "250", currency="GBP", sort_order=60)
    service = BOQService(session)
    await service.create_snapshot(boq_id, name="New")

    (listed,) = await list_snapshots(boq_id, ADMIN["sub"], ADMIN, session, service=service)

    assert listed.is_total_complete is False
    assert [(m.currency, m.amount) for m in listed.fx_missing] == [("GBP", Decimal("500"))]
