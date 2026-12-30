"""Rows created at the same moment keep one order across pages."""

import uuid

import pytest

from app.modules.takeoff.repository import MeasurementRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_measurements_break_ties_by_id() -> None:
    session = CaptureSession()

    await MeasurementRepository(session).list_for_project(uuid.uuid4())  # type: ignore[arg-type]

    assert session.order_of_last().endswith("oe_takeoff_measurement.id")
