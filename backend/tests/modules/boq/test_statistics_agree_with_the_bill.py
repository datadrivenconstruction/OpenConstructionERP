"""The statistics endpoint reports the same money and count as the bill itself.

A bill with one line priced in a foreign currency must convert that line into
the project base before it is summed, the way the structured view, the bill
list and every export do. A blank row the editor created and nobody typed into
is not a line of the bill, so it neither counts nor drags the completion down.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _seed(session: AsyncSession) -> uuid.UUID:
    from app.modules.boq.models import BOQ, Position
    from app.modules.projects.models import Project

    project = Project(
        name=f"Stats {uuid.uuid4().hex[:6]}",
        currency="EUR",
        region="DACH",
        owner_id=uuid.uuid4(),
        fx_rates=[{"code": "USD", "rate": "0.90"}],
    )
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Mixed currency bill", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    rows = [
        ("01", "Concrete C30/37", "m3", "10", "100.00", "1000.00", {}),
        ("02", "Imported steel", "t", "1", "1000.00", "1000.00", {"currency": "USD"}),
        ("03", "", "m2", "0", "0", "0", {}),
    ]
    for i, (ordinal, desc, unit, qty, rate, total, meta) in enumerate(rows):
        session.add(
            Position(
                boq_id=boq.id,
                ordinal=ordinal,
                description=desc,
                unit=unit,
                quantity=qty,
                unit_rate=rate,
                total=total,
                sort_order=i,
                metadata_=meta,
            )
        )
    await session.flush()
    return boq.id


@pytest.mark.asyncio
async def test_statistics_money_matches_the_structured_bill(session: AsyncSession) -> None:
    from app.modules.boq.service import BOQService

    boq_id = await _seed(session)
    service = BOQService(session)

    stats = await service.get_statistics(boq_id)
    structured = await service.get_boq_structured(boq_id)

    # 1000 EUR + 1000 USD at 0.90 = 1900 EUR, not a 2000 blend of two currencies.
    assert Decimal(str(stats.direct_cost)) == Decimal("1900.00")
    assert Decimal(str(stats.direct_cost)) == Decimal(str(structured.direct_cost))
    assert Decimal(str(stats.grand_total)) == Decimal(str(structured.grand_total))


@pytest.mark.asyncio
async def test_statistics_do_not_count_the_untouched_row(session: AsyncSession) -> None:
    from app.modules.boq.service import BOQService

    boq_id = await _seed(session)
    service = BOQService(session)

    stats = await service.get_statistics(boq_id)
    detail = await service.get_boq_with_positions(boq_id)

    assert stats.position_count == 2
    assert stats.position_count == detail.position_count
    assert stats.completion_pct == 100.0


@pytest.mark.asyncio
async def test_statistics_average_rates_per_unit_and_currency(session: AsyncSession) -> None:
    """A rate per m3 in EUR and a rate per t in USD have no common average."""
    from app.modules.boq.service import BOQService

    boq_id = await _seed(session)
    stats = await BOQService(session).get_statistics(boq_id)

    assert stats.avg_unit_rate is None
    groups = {(g.unit, g.currency): (g.avg_unit_rate, g.position_count) for g in stats.avg_unit_rate_by_unit}
    assert groups == {("m3", "EUR"): (Decimal("100.00"), 1), ("t", "USD"): (Decimal("1000.00"), 1)}
