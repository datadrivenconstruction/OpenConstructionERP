"""Clashes of one depth keep one order across pages."""

import uuid

import pytest

from app.modules.clash.repository import ClashRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_results_break_ties_by_id() -> None:
    for order in ("severity", None):
        session = CaptureSession()

        await ClashRepository(session).list_results(uuid.uuid4(), order_by=order)  # type: ignore[arg-type]

        assert session.order_of_last().endswith(".id")
