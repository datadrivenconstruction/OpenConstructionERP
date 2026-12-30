"""Company reports of one year keep one order."""

import pytest

from app.modules.carbon.lifecycle_service import CarbonLifecycleService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_reports_break_ties_by_id() -> None:
    service = CarbonLifecycleService.__new__(CarbonLifecycleService)
    service.session = CaptureSession()  # type: ignore[assignment]

    await service.list_company_reports(None, True)

    assert service.session.order_of_last().endswith(".id")
