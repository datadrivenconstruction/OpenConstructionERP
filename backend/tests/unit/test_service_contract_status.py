"""The status filter of service contracts works inside a project."""

import uuid

import pytest

from app.modules.service.repository import ContractRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_project_listing_filters_by_status() -> None:
    session = CaptureSession()

    await ContractRepository(session).list_for_project(uuid.uuid4(), status="active")  # type: ignore[arg-type]

    for statement in session.statements:
        assert "status =" in str(statement)
