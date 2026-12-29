# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""List, detail and editor state the same header facts about one bill."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ
from app.modules.boq.router import _boq_list_items
from app.modules.boq.service import BOQService
from tests._pg import transactional_session
from tests.modules.boq._bills import make_boq, make_project

HEADER = {
    "is_locked": True,
    "base_date": "2026-01-01",
    "tax_date": "2026-02-01",
    "estimate_type": "tender",
    "parent_estimate_id": uuid.uuid4(),
    "approved_by": str(uuid.uuid4()),
    "approved_at": "2026-03-01T10:00:00",
    "created_by": uuid.uuid4(),
    "branch_of_id": uuid.uuid4(),
}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["list", "detail", "structured"])
async def test_a_locked_bill_shows_its_header_everywhere(session: AsyncSession, reader: str) -> None:
    boq_id = await make_boq(session, await make_project(session), **HEADER)
    service = BOQService(session)
    if reader == "list":
        shown = (await _boq_list_items(service, [await session.get(BOQ, boq_id)]))[0]
    elif reader == "detail":
        shown = await service.get_boq_with_positions(boq_id)
    else:
        shown = await service.get_boq_structured(boq_id)

    assert {key: getattr(shown, key) for key in HEADER} == HEADER
