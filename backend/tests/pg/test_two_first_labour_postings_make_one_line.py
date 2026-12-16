# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Two first labour postings on one project, handled at the same moment, share one labour line.

With no line yet, each handler found none and created its own, so the project carried two
auto labour lines and each held half the money. Creation is slowed so the two overlap every time.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.costmodel.models import BudgetLine
from app.modules.costmodel.repository import BudgetLineRepository
from app.modules.costmodel.service import LabourActualsService
from tests._pg import isolated_engine

from .test_a_labour_reversal_racing_its_posting import _row, _world

pytestmark = pytest.mark.asyncio


async def test_two_first_postings_share_one_labour_line(monkeypatch) -> None:
    original = BudgetLineRepository.create

    async def slow_create(self, line):
        await asyncio.sleep(0.4)  # both handlers have looked for the line by now
        return await original(self, line)

    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        project_id, worker, other = await _world(factory)
        monkeypatch.setattr(BudgetLineRepository, "create", slow_create)

        async def post(report_id: str, resource_id: uuid.UUID) -> None:
            async with factory() as session:
                await LabourActualsService(session).apply_labour_event(
                    project_id=project_id,
                    report_id=report_id,
                    status_value="approved",
                    rows=[_row(resource_id, 4.0)],
                    work_date="2026-06-04",
                    source_module="field_time",
                )
                await session.commit()

        await asyncio.gather(post("timesheet-a", worker), post("timesheet-b", other))

        async with factory() as session:
            lines = (
                (await session.execute(select(BudgetLine).where(BudgetLine.project_id == project_id))).scalars().all()
            )
        assert len(lines) == 1
        assert Decimal(str(lines[0].actual_amount)) == Decimal("320")
