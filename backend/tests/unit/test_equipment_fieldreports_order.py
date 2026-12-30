"""Equipment and field report lists keep one order; fuel use is summed in the database."""

import uuid

import pytest

from app.modules.equipment.repository import (
    DamageReportRepository,
    FuelLogRepository,
    InspectionRepository,
    MaintenanceScheduleRepository,
    PartsLogRepository,
    RentalRepository,
    WorkOrderRepository,
)
from app.modules.fieldreports.repository import FieldReportRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.parametrize(
    ("repository", "method", "args"),
    [
        (WorkOrderRepository, "list_", ()),
        (RentalRepository, "list_", ()),
        (DamageReportRepository, "list_", ()),
        (FuelLogRepository, "list_for_equipment", (uuid.uuid4(),)),
        (PartsLogRepository, "list_for_equipment", (uuid.uuid4(),)),
        (MaintenanceScheduleRepository, "list_for_equipment", (uuid.uuid4(),)),
        (MaintenanceScheduleRepository, "list_active", ()),
        (InspectionRepository, "list_for_equipment", (uuid.uuid4(),)),
        (FieldReportRepository, "list_for_project", (uuid.uuid4(),)),
    ],
)
@pytest.mark.asyncio
async def test_list_order_ends_with_the_id(repository: type, method: str, args: tuple) -> None:
    session = CaptureSession()

    await getattr(repository(session), method)(*args)

    assert session.order_of_last().split(", ")[-1].split()[0].endswith(".id")


@pytest.mark.asyncio
async def test_fuel_use_is_summed_in_the_database() -> None:
    session = CaptureSession()

    await FuelLogRepository(session).fuel_consumption(uuid.uuid4(), "2026-01-01", "2026-01-31")  # type: ignore[arg-type]

    assert "sum(" in str(session.statements[-1])
