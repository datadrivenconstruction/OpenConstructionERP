# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A section header carrying a subtotal is never a cost line of its own.

Worked example: section 01 holds a nested section 01.01 with two lines
(1,000 + 500), and an approved change order adds a section with +300 and -150.
All three headers carry the subtotal of their children, as a change order
writeback stores it. The direct cost is 1,650; every analysis of the bill has
to start from that figure.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.boq.risk_contingency import RiskContingencyService, RunParams
from app.modules.boq.router import get_abc_report, get_cost_risk, get_sensitivity
from app.modules.boq.service import BOQService
from app.modules.costmodel.service import CostModelService
from app.modules.costmodel.structure import PositionView, line_contributions
from app.modules.projects.models import Project
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

D = Decimal
DIRECT = D("1650")
LEAVES = {"01.01.001", "01.01.002", "CO-1.001", "CO-1.002"}


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _bill(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID, dict[str, str]]:
    """The bill of the worked example. Returns (project, bill, an admin's token payload)."""
    owner = uuid.uuid4()
    project = Project(name=f"Leaf {uuid.uuid4().hex[:6]}", currency="EUR", owner_id=owner)
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Estimate", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    ids: dict[str, uuid.UUID] = {}
    rows = (
        ("01", None, "section", "0", "0", "1500"),
        ("01.01", "01", "section", "0", "0", "1500"),
        ("01.01.001", "01.01", "m2", "10", "100", "1000"),
        ("01.01.002", "01.01", "m2", "5", "100", "500"),
        ("CO-1", None, "section", "0", "0", "150"),
        ("CO-1.001", "CO-1", "m2", "3", "100", "300"),
        ("CO-1.002", "CO-1", "m2", "-1.5", "100", "-150"),
    )
    for n, (ordinal, parent, unit, qty, rate, total) in enumerate(rows):
        pos = Position(
            boq_id=boq.id,
            parent_id=ids.get(parent) if parent else None,
            ordinal=ordinal,
            description=f"Row {ordinal}",
            unit=unit,
            quantity=qty,
            unit_rate=rate,
            total=total,
            sort_order=n,
        )
        session.add(pos)
        await session.flush()
        ids[ordinal] = pos.id
    return project.id, boq.id, {"sub": str(owner), "role": "admin"}


async def test_sensitivity_and_cost_risk_start_from_the_direct_cost(session: AsyncSession) -> None:
    _, boq_id, payload = await _bill(session)
    service = BOQService(session)
    bill = await service.get_boq_with_positions(boq_id)
    assert bill.direct_cost_total == DIRECT

    tornado = await get_sensitivity(
        boq_id, payload["sub"], payload, session, variation_pct=10.0, top_n=15, service=service
    )
    assert tornado.base_total == DIRECT
    assert {i.ordinal for i in tornado.items} == LEAVES

    risk = await get_cost_risk(
        boq_id,
        payload["sub"],
        payload,
        session,
        iterations=1000,
        optimistic_pct=15.0,
        pessimistic_pct=25.0,
        correlation=0.2,
        target_confidence=80,
        service=service,
    )
    assert risk.base_total == DIRECT
    assert {d.ordinal for d in risk.risk_drivers} == LEAVES


async def test_the_contingency_preview_reports_the_direct_cost_as_its_base(session: AsyncSession) -> None:
    _, boq_id, _ = await _bill(session)
    status = await RiskContingencyService(BOQService(session)).status(boq_id, RunParams(percentile=80))
    suggestion = status["suggestion"]
    assert D(str(suggestion["base_total"])) == DIRECT
    assert D(str(suggestion["direct_cost"])) == DIRECT


async def test_the_abc_report_ranks_leaves_only(session: AsyncSession) -> None:
    _, boq_id, payload = await _bill(session)
    report = await get_abc_report(boq_id, payload["sub"], payload, session, service=BOQService(session))
    # The ranking lists positive totals only, so the credit line is left out by design.
    assert {p.ordinal for p in report.positions} == LEAVES - {"CO-1.002"}


async def test_the_variance_figure_does_not_read_a_subtotal_as_an_overrun(session: AsyncSession) -> None:
    project_id, _, _ = await _bill(session)
    variance = await CostModelService(session).get_variance(project_id)
    assert D(str(variance.budget)) == DIRECT
    assert D(str(variance.current)) == DIRECT
    assert D(str(variance.variance_abs)) == 0


async def test_a_cost_line_takes_nothing_from_a_section_pointed_at_it() -> None:
    header = PositionView(
        id="S", boq_id="B", total="150", quantity="0", unit="section", cost_line_id="L", unit_rate="0"
    )
    credit = PositionView(id="P", boq_id="B", total="-150", quantity="-1", unit="m2", cost_line_id="L", unit_rate="150")
    out = line_contributions([header, credit], [])
    assert out["L"].amount == D("-150")
    assert out["L"].positions == {"P"}
