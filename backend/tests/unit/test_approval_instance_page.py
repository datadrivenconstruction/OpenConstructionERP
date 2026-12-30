"""A project's approvals are picked before the page is cut."""

import uuid

import pytest

from app.modules.approval_routes.repository import ApprovalRouteRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_routes_filter_in_sql() -> None:
    session = CaptureSession()

    await ApprovalRouteRepository(session).list_instances(route_ids={uuid.uuid4()})  # type: ignore[arg-type]

    sql = str(session.statements[-1])
    assert "route_id IN" in sql
    assert session.order_of_last().endswith(".id")
