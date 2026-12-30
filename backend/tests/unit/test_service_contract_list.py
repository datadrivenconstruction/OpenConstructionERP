"""Listing contracts leaves their assets and tickets alone."""

import uuid

import pytest

from app.modules.service.repository import ContractRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_contract_list_does_not_load_children() -> None:
    session = CaptureSession()

    await ContractRepository(session).list_for_project(uuid.uuid4())  # type: ignore[arg-type]

    statement = session.statements[-1]
    assert len(statement._with_options) == 2
    assert session.order_of_last() == "oe_service_contract.created_at DESC, oe_service_contract.id DESC"
