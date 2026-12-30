"""Subcontractor lists filter before paging and look as far ahead as asked."""

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.modules.subcontractors.repository import SubcontractorRepository
from app.modules.subcontractors.service import SubcontractorService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_trade_category_filters_the_count_and_the_page_in_sql() -> None:
    session = CaptureSession()

    await SubcontractorRepository(session).list_all(trade_category="roofing")  # type: ignore[arg-type]

    for statement in session.statements[-2:]:
        assert "@>" in str(statement.compile(dialect=postgresql.dialect()))


@pytest.mark.asyncio
async def test_expiring_reaches_the_requested_days() -> None:
    today = date(2026, 1, 1)
    certs = [
        SimpleNamespace(
            id=uuid.uuid4(),
            subcontractor_id=uuid.uuid4(),
            cert_type="insurance",
            valid_until=today + timedelta(days=days),
            revoked=False,
        )
        for days in (5, 200)
    ]

    async def within(**_kwargs: object) -> list:
        return certs

    service = SubcontractorService.__new__(SubcontractorService)
    service.certs = SimpleNamespace(list_expiring_within=within)  # type: ignore[assignment]

    alerts = await service.list_expiring_certificates(days=365, today=today)

    assert [(a.days_until_expiry, a.window) for a in alerts] == [(5, 7), (200, 365)]


@pytest.mark.asyncio
async def test_firms_of_one_name_break_ties_by_id() -> None:
    session = CaptureSession()

    await SubcontractorRepository(session).list_all()  # type: ignore[arg-type]

    assert session.order_of_last().endswith("oe_subcontractors_subcontractor.id")
