"""Every warehouse is listed, and a price list is counted without loading its entries."""

import uuid
from types import SimpleNamespace

import pytest

from app.modules.supplier_catalogs.pricelist_service import PriceListOps
from app.modules.supplier_catalogs.repository import WarehouseRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_warehouse_list_is_not_cut() -> None:
    session = CaptureSession()

    await WarehouseRepository(session).list()  # type: ignore[arg-type]

    assert " LIMIT " not in str(session.statements[-1])


@pytest.mark.asyncio
async def test_price_list_entries_are_not_loaded() -> None:
    session = CaptureSession()
    service = PriceListOps.__new__(PriceListOps)
    service.session = session  # type: ignore[assignment]

    async def found(_vendor_id: uuid.UUID) -> object:
        return SimpleNamespace()

    service._vendor_or_404 = found  # type: ignore[method-assign]

    await service.list_price_lists(uuid.uuid4())

    assert session.statements[-1]._with_options
