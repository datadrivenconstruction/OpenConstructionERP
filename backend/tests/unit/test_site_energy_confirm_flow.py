# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Invoice -> suggested activity -> human confirmation -> energy balance and group report."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.carbon.lifecycle_service import CarbonLifecycleService
from tests._pg import transactional_session

D = Decimal


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _site(session: AsyncSession, name: str) -> uuid.UUID:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4().hex[:8]}@test.local", hashed_password="x", full_name="T", role="editor"
    )
    session.add(user)
    await session.flush()
    proj = Project(id=uuid.uuid4(), name=name, owner_id=user.id)
    session.add(proj)
    await session.flush()
    return proj.id


@pytest.mark.asyncio
async def test_suggestion_stays_out_of_reports_until_confirmed(session: AsyncSession) -> None:
    svc = CarbonLifecycleService(session)
    site = await _site(session, "Site Alpha")
    row = await svc.suggest_from_invoice(
        {"project_id": site, "text": "Stromrechnung Nr. SR-77\nZeitraum 03/2025\nVerbrauch 10.000 kWh"}, None
    )
    assert row.status == "suggested" and row.carrier == "electricity" and row.scope == 2
    assert row.co2e_kg == D("3800.000") and row.period == "2025-03" and row.reporting_year == 2025

    bal = await svc.energy_balance(2025, None, True)
    assert bal["sites"] == [] and bal["pending_confirmation"] == 1
    rows, _ = await svc.collect_rows(2025, None, None, True)
    assert not [r for r in rows if r["source"] == "oe_carbon_company_activity"]

    done = await svc.confirm_activity(row.id, {"amount": D("12000")}, None, True)
    assert done.status == "confirmed" and done.co2e_kg == D("4560.000") and done.data_quality == "measured"
    bal = await svc.energy_balance(2025, None, True)
    assert bal["pending_confirmation"] == 0
    assert bal["sites"][0]["site_name"] == "Site Alpha" and D(bal["total"]["co2e_kg"]) == D("4560")
    rows, _ = await svc.collect_rows(2025, None, None, True)
    act = [r for r in rows if r["source"] == "oe_carbon_company_activity"]
    assert len(act) == 1 and act[0]["project_id"] == site

    with pytest.raises(HTTPException):
        await svc.confirm_activity(row.id, {}, None, True)


@pytest.mark.asyncio
async def test_changing_carrier_on_confirm_resets_the_factor(session: AsyncSession) -> None:
    svc = CarbonLifecycleService(session)
    site = await _site(session, "Site Beta")
    row = await svc.suggest_from_invoice(
        {"project_id": site, "carrier": "diesel", "amount": D("100"), "unit": "L", "period": "2025-05"}, None
    )
    assert row.co2e_kg == D("266.00")
    done = await svc.confirm_activity(row.id, {"carrier": "heating_oil"}, None, True)
    assert done.carrier == "heating_oil" and done.co2e_kg == D("268.00")


@pytest.mark.asyncio
async def test_unreadable_invoice_and_unknown_site_are_rejected(session: AsyncSession) -> None:
    svc = CarbonLifecycleService(session)
    site = await _site(session, "Site Gamma")
    with pytest.raises(HTTPException):
        await svc.suggest_from_invoice({"project_id": site, "text": "hello"}, None)
    with pytest.raises(HTTPException):
        await svc.suggest_from_invoice(
            {"project_id": uuid.uuid4(), "carrier": "diesel", "amount": D("1"), "unit": "L", "period": "2025-01"}, None
        )
