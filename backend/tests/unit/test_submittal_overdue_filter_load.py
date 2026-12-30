"""The overdue filter reads the dates of the register, not whole rows."""

import uuid

import pytest

from app.modules.submittals.repository import SubmittalRepository
from app.modules.submittals.service import SubmittalService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_overdue_filter_does_not_load_whole_rows() -> None:
    session = CaptureSession()
    service = SubmittalService.__new__(SubmittalService)
    service.repo = SubmittalRepository(session)  # type: ignore[arg-type]

    await service.list_submittals(uuid.uuid4(), review_overdue=True)

    assert "title" not in str(session.statements[0]).split(" FROM ")[0]
