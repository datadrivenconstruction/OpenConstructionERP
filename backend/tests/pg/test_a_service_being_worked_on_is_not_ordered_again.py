"""A maintenance schedule whose work order is being worked on gets no second order.

The due-check used to look only for a ``scheduled`` order, so the moment a
fitter started the job (``in_progress``) the next telemetry ping or the
"generate due work orders" button minted a duplicate for the same service.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.equipment.models import Equipment, MaintenanceSchedule, MaintenanceWorkOrder
from app.modules.equipment.service import EquipmentService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _due_service(session, work_order_status: str | None) -> tuple[Equipment, MaintenanceSchedule]:
    machine = Equipment(code=f"EX-{uuid.uuid4().hex[:6]}", name="Excavator", hour_meter=Decimal("1490"))
    session.add(machine)
    await session.flush()
    schedule = MaintenanceSchedule(
        equipment_id=machine.id,
        trigger_type="hours",
        trigger_threshold=Decimal("500"),
        description="500 h service",
        next_due_meter=Decimal("1500"),
        active=True,
    )
    session.add(schedule)
    await session.flush()
    if work_order_status is not None:
        session.add(
            MaintenanceWorkOrder(
                equipment_id=machine.id,
                schedule_id=schedule.id,
                scheduled_for="2026-12-20",
                status=work_order_status,
            )
        )
        await session.flush()
    return machine, schedule


async def test_an_in_progress_order_blocks_a_duplicate(session) -> None:
    machine, _ = await _due_service(session, "in_progress")
    assert await EquipmentService(session).due_schedules(machine.id) == []


async def test_a_completed_order_does_not_block_the_next_one(session) -> None:
    machine, schedule = await _due_service(session, "completed")
    due = await EquipmentService(session).due_schedules(machine.id)
    assert [s.id for s, _ in due] == [schedule.id]
