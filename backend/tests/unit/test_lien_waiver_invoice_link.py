"""A waiver filed against a pay application is linked to the payable raised from it."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subcontractors import finance_bridge
from app.modules.subcontractors.models import LienWaiver
from tests._pg import transactional_session
from tests.unit.test_lien_waiver_states import _seed


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


def _waiver(sub_id, payment_id, **kw) -> LienWaiver:
    return LienWaiver(
        subcontractor_id=sub_id, payment_application_id=payment_id, waiver_type="conditional_partial",
        document_url="uploads/w.pdf", amount=Decimal("5000"), **kw,
    )  # fmt: skip


@pytest.mark.asyncio
@pytest.mark.parametrize("subdivision", ["US-CA", "DE-BY"])
async def test_waivers_on_file_are_linked_when_the_payable_is_raised(session: AsyncSession, subdivision: str) -> None:
    from app.modules.subcontractors.models import SubcontractAgreement

    project, sub, payment = await _seed(session, subdivision)
    waiver = _waiver(sub.id, payment.id)
    other = _waiver(sub.id, None)
    session.add_all([waiver, other])
    await session.flush()
    agreement = await session.get(SubcontractAgreement, payment.agreement_id)
    invoice = await finance_bridge.raise_payable_for_pay_app(session, payment, agreement)
    await session.refresh(waiver)
    await session.refresh(other)
    assert waiver.invoice_id == invoice.id
    assert other.invoice_id is None
