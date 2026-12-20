"""The scheduled cash-flow line counts only instalments the developer still expects.

Cancelling a sales contract cancels its payment schedule but leaves the
instalment rows as they were, and a waived instalment will never be paid.
The monthly waterfall summed every instalment row of the development, so a
cancelled sale and a waived payment still showed as scheduled income.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.property_dev.models import Development, Instalment, PaymentSchedule, Plot, SalesContract
from app.modules.property_dev.service import PropertyDevService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _add(session: AsyncSession, obj: Any) -> Any:
    session.add(obj)
    await session.flush()
    return obj


async def _sale(
    session: AsyncSession,
    development: Development,
    *,
    contract_status: str = "signed",
    schedule_status: str = "active",
    instalment_status: str = "due",
    amount: str = "100000.00",
) -> None:
    plot = await _add(session, Plot(development_id=development.id, plot_number=f"P-{uuid.uuid4().hex[:4]}"))
    contract = await _add(
        session,
        SalesContract(
            contract_number=f"SPA-{uuid.uuid4().hex[:6]}",
            plot_id=plot.id,
            status=contract_status,
            total_value=Decimal(amount),
            currency="EUR",
        ),
    )
    schedule = await _add(
        session,
        PaymentSchedule(
            sales_contract_id=contract.id, currency="EUR", total_amount=Decimal(amount), status=schedule_status
        ),
    )
    await _add(
        session,
        Instalment(
            schedule_id=schedule.id,
            sequence=1,
            amount=Decimal(amount),
            due_date="2027-03-15",
            status=instalment_status,
        ),
    )


async def test_cancelled_and_waived_instalments_are_not_scheduled_income(session: AsyncSession) -> None:
    development = await _add(session, Development(project_id=uuid.uuid4(), code=f"DEV-{uuid.uuid4().hex[:6]}"))
    await _sale(session, development, amount="100000.00")
    await _sale(session, development, contract_status="cancelled", schedule_status="cancelled", amount="70000.00")
    await _sale(session, development, instalment_status="waived", amount="5000.00")

    out = await PropertyDevService(session).dashboard_cashflow_waterfall(
        development.id, start_month="2027-03", months=1
    )

    assert out["totals"]["scheduled"] == [{"currency": "EUR", "amount": Decimal("100000.00")}]
