"""A price edit on a bill of thousands of positions does not scan the whole bill (T05-06).

The duplicate-content check ran on every price edit and quantised the money of
every row of the bill (two decimal parses per row) before comparing anything.
It now compares the text first and quantises only the rows that already read
the same, so the work per edit no longer carries the bill's size in
quantisations.
"""

from __future__ import annotations

import time
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import insert

from app.modules.boq import service as boq_service
from app.modules.boq.models import BOQ, Position
from app.modules.boq.schemas import PositionUpdate
from app.modules.boq.service import BOQService
from tests._pg import transactional_session

N = 6000


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _seed(session):
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    owner = uuid.uuid4()
    session.add(User(id=owner, email=f"p-{owner.hex[:6]}@test.io", hashed_password="x", full_name="P"))
    await session.flush()
    pid = uuid.uuid4()
    session.add(Project(id=pid, name="Big", owner_id=owner, currency="EUR"))
    await session.flush()
    boq = BOQ(id=uuid.uuid4(), project_id=pid, name="Big BOQ")
    session.add(boq)
    await session.flush()
    ids = [uuid.uuid4() for _ in range(N)]
    await session.execute(
        insert(Position),
        [
            {
                "id": ids[i],
                "boq_id": boq.id,
                "ordinal": f"{i // 100:02d}.{i % 100:03d}",
                "description": f"Item {i}",
                "unit": "m2",
                "quantity": "10",
                "unit_rate": str(i + 1),
                "total": str(10 * (i + 1)),
                "sort_order": i,
            }
            for i in range(N)
        ],
    )
    await session.flush()
    return owner, boq.id, ids


@pytest.mark.asyncio
async def test_price_edit_quantises_only_rows_that_read_the_same(session, monkeypatch):
    owner, _boq_id, ids = await _seed(session)
    calls = 0
    real = boq_service._quantize_money_str

    def counting(value):
        nonlocal calls
        calls += 1
        return real(value)

    monkeypatch.setattr(boq_service, "_quantize_money_str", counting)
    started = time.perf_counter()
    updated = await BOQService(session).update_position(ids[0], PositionUpdate(unit_rate="99"), actor_id=owner)
    elapsed = time.perf_counter() - started
    assert str(updated.unit_rate).startswith("99")
    # The edit's own arithmetic needs a handful; one per bill row would be 12000.
    assert calls < 50, calls
    assert elapsed < 5.0, elapsed


@pytest.mark.asyncio
async def test_duplicate_is_still_found_after_text_normalisation(session):
    owner, boq_id, ids = await _seed(session)
    svc = BOQService(session)
    # Item 7 reads "Item 7", m2, 10, 8: make position 0 the same work, spelled differently.
    await svc.update_position(ids[0], PositionUpdate(description="  ITEM   7 ", unit_rate="8"), actor_id=owner)
    found = await svc._find_content_duplicate(
        boq_id, description="item 7", unit="M2", quantity="10.0000", unit_rate="8.00", exclude_id=ids[7]
    )
    assert found == "00.000"
