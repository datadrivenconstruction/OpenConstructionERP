"""Catalogues created at the same moment keep one order."""

import pytest

from app.modules.costs.service import CostCatalogService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_catalogues_break_ties_by_id() -> None:
    service = CostCatalogService.__new__(CostCatalogService)
    service.session = CaptureSession()  # type: ignore[assignment]

    await service.list_catalogs(owner_id=None, is_admin=True)

    assert service.session.order_of_last() == "oe_costs_catalog.created_at DESC, oe_costs_catalog.id"
