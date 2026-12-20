"""A payment cannot be recorded against an instalment of a cancelled schedule.

Cancelling a sales contract cancels its payment schedule but leaves the
instalment rows open. Marking one of them paid booked buyer money against a
sale that no longer exists and told finance it had been received.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.property_dev.models import Development, Instalment, PaymentSchedule, Plot, SalesContract
from app.modules.property_dev.schemas import InstalmentMarkPaidRequest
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


async def _instalment(session: AsyncSession, *, schedule_status: str) -> Instalment:
    development = await _add(session, Development(project_id=uuid.uuid4(), code=f"DEV-{uuid.uuid4().hex[:6]}"))
    plot = await _add(session, Plot(development_id=development.id, plot_number=f"P-{uuid.uuid4().hex[:4]}"))
    contract = await _add(
        session,
        SalesContract(
            contract_number=f"SPA-{uuid.uuid4().hex[:6]}",
            plot_id=plot.id,
            status="cancelled" if schedule_status == "cancelled" else "signed",
            total_value=Decimal("100000.00"),
            currency="EUR",
        ),
    )
    schedule = await _add(
        session,
        PaymentSchedule(
            sales_contract_id=contract.id, currency="EUR", total_amount=Decimal("100000.00"), status=schedule_status
        ),
    )
    return await _add(
        session,
        Instalment(schedule_id=schedule.id, sequence=1, amount=Decimal("100000.00"), status="due"),
    )


async def test_a_payment_on_a_cancelled_schedule_is_refused(session: AsyncSession) -> None:
    ins = await _instalment(session, schedule_status="cancelled")
    with pytest.raises(HTTPException) as exc:
        await PropertyDevService(session).mark_instalment_paid(ins.id, InstalmentMarkPaidRequest(amount="1000.00"))
    assert exc.value.status_code == 409


async def test_a_payment_on_an_active_schedule_is_recorded(session: AsyncSession) -> None:
    ins = await _instalment(session, schedule_status="active")
    updated = await PropertyDevService(session).mark_instalment_paid(
        ins.id, InstalmentMarkPaidRequest(amount="1000.00")
    )
    assert updated.amount_paid == Decimal("1000.00")
    assert updated.status == "due"
