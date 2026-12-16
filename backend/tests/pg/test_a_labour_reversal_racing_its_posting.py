# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""A labour posting and its reversal handled at the same moment still net to nothing.

The two handlers run as separate tasks on one project. Each reads the labour
line's metadata (replay keys, the reversed-before-posted memory), changes it and
writes the whole value back, so without a row lock the second writer overwrote
the first one's keys: the reversal was forgotten, or the posting was counted
twice. The write is slowed down here so the two handlers overlap every time.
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
from app.modules.projects.models import Project
from app.modules.resources.models import Resource
from app.modules.users.models import User
from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

WORK_DAY = "2026-06-04"


def _row(resource_id: uuid.UUID, hours: float) -> dict:
    return {
        "worker_type": "labour",
        "hours": hours,
        "headcount": 1,
        "resource_id": str(resource_id),
        "cost_rate": "40",
        "currency": "EUR",
    }


async def _world(factory):
    async with factory() as session:
        user = User(
            email=f"{uuid.uuid4().hex[:8]}@example.test",
            hashed_password="x",
            full_name="Owner",
            role="manager",
            locale="en",
            is_active=True,
            metadata_={},
        )
        session.add(user)
        await session.flush()
        project = Project(name="Race fixture", currency="EUR", status="active", owner_id=user.id, metadata_={})
        session.add(project)
        await session.flush()
        workers = []
        for name in ("Marta Nowak", "Jan Kowal"):
            r = Resource(
                code=f"R-{uuid.uuid4().hex[:6]}",
                name=name,
                resource_type="person",
                home_project_id=project.id,
                default_cost_rate=Decimal("40"),
                currency="EUR",
                status="active",
                metadata_={},
            )
            session.add(r)
            workers.append(r)
        await session.flush()
        ids = (project.id, workers[0].id, workers[1].id)
        await session.commit()
    return ids


async def _actual(factory, project_id) -> Decimal:
    async with factory() as session:
        line = (await session.execute(select(BudgetLine).where(BudgetLine.project_id == project_id))).scalar_one()
        return Decimal(str(line.actual_amount))


@pytest.mark.parametrize("reversal_first", [True, False])
async def test_a_posting_and_its_reversal_handled_together_net_to_nothing(monkeypatch, reversal_first) -> None:
    original = BudgetLineRepository.update_fields

    async def slow_update(self, line_id, **fields):
        await asyncio.sleep(0.4)  # both handlers have read the line by now
        return await original(self, line_id, **fields)

    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        project_id, worker, other = await _world(factory)

        # Another sheet already put money on the line, so it exists and can be locked.
        async with factory() as session:
            await LabourActualsService(session).apply_labour_event(
                project_id=project_id,
                report_id="timesheet-0",
                status_value="approved",
                rows=[_row(other, 4.0)],
                work_date="2026-06-03",
                source_module="field_time",
            )
            await session.commit()
        before = await _actual(factory, project_id)
        assert before == Decimal("160")

        monkeypatch.setattr(BudgetLineRepository, "update_fields", slow_update)

        async def post() -> None:
            async with factory() as session:
                await LabourActualsService(session).apply_labour_event(
                    project_id=project_id,
                    report_id="timesheet-1",
                    status_value="approved",
                    rows=[_row(worker, 8.0)],
                    work_date=WORK_DAY,
                    source_module="field_time",
                )
                await session.commit()

        async def reverse() -> None:
            async with factory() as session:
                await LabourActualsService(session).reverse_labour_event(
                    project_id=project_id,
                    report_id="reversal-1",
                    reverses_id="timesheet-1",
                    rows=[_row(worker, 8.0)],
                    work_date=WORK_DAY,
                    source_module="field_time",
                )
                await session.commit()

        tasks = (reverse(), post()) if reversal_first else (post(), reverse())
        await asyncio.gather(*tasks)

        assert await _actual(factory, project_id) == before, "the reversed sheet stayed on, or its credit was lost"
