"""Price rows with one name keep one order across pages."""

import pytest

from app.modules.costs.resource_pricing import ResourcePriceService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_prices_break_ties_by_id() -> None:
    service = ResourcePriceService.__new__(ResourcePriceService)
    service.session = CaptureSession()  # type: ignore[assignment]

    await service.list_prices("DE_BERLIN")

    assert service.session.order_of_last().endswith("oe_resource_price.id")
