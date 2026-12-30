"""Variations created at the same moment keep one order."""

import uuid

import pytest

from app.modules.variations.repository import VariationOrderRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_list_and_currency_break_ties_by_id() -> None:
    session = CaptureSession()
    repo = VariationOrderRepository(session)  # type: ignore[arg-type]

    await repo.list_for_project(uuid.uuid4())
    assert session.order_of_last().endswith(".id")
    await repo.first_currency(uuid.uuid4())
    assert session.order_of_last().endswith(".id")
