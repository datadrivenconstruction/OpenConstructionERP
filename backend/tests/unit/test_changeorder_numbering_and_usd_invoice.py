"""A change order is numbered after the ones before it, and the receivable
raised for a USD contract carries the contract's sales tax.

Pins the T08-01 fix (change order creation answered 500): the 24th order on a
project is CO-024 even when an earlier one was deleted, and the money from a
certified claim reaches the invoice in USD with the US sales tax on top.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete

from app.modules.changeorders.models import ChangeOrder
from app.modules.changeorders.schemas import ChangeOrderCreate
from app.modules.changeorders.service import ChangeOrderService
from app.modules.contracts.models import Contract, ProgressClaim
from app.modules.finance.service import FinanceService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        s.add(User(id=OWNER_ID, email="owner@test.io", hashed_password="x", full_name="Owner"))
        await s.flush()
        yield s


async def _project(s) -> Project:
    project = Project(
        id=uuid.uuid4(), name="Residential", owner_id=OWNER_ID, currency="USD", status="active", metadata_={}
    )
    s.add(project)
    await s.flush()
    return project


async def _seed_orders(s, project: Project, count: int) -> None:
    for n in range(1, count + 1):
        s.add(ChangeOrder(project_id=project.id, code=f"CO-{n:03d}", title=f"Order {n}", currency="USD"))
    await s.flush()


@pytest.mark.asyncio
async def test_order_24_follows_order_23(session) -> None:
    project = await _project(session)
    await _seed_orders(session, project, 23)

    order = await ChangeOrderService(session).create_order(ChangeOrderCreate(project_id=project.id, title="Add deck"))

    assert order.code == "CO-024"
    assert order.currency == "USD"


@pytest.mark.asyncio
async def test_number_skips_past_a_deleted_order_without_error(session) -> None:
    project = await _project(session)
    await _seed_orders(session, project, 23)
    await session.execute(delete(ChangeOrder).where(ChangeOrder.project_id == project.id, ChangeOrder.code == "CO-010"))

    order = await ChangeOrderService(session).create_order(ChangeOrderCreate(project_id=project.id, title="Add deck"))

    assert order.code == "CO-024"


@pytest.mark.asyncio
async def test_certified_claim_invoice_is_usd_with_sales_tax(session) -> None:
    project = await _project(session)
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        currency="USD",
        total_value=Decimal("102500"),  # 100000 base + 2500 approved change order
        retention_percent=Decimal("0"),
        status="active",
        metadata_={"einvoice": {"vat_rate": "8.875"}},
    )
    session.add(contract)
    await session.flush()
    claim = ProgressClaim(
        id=uuid.uuid4(),
        contract_id=contract.id,
        claim_number="PC-1",
        claim_date="2026-12-01",
        gross_amount=Decimal("2500"),
        retention_amount=Decimal("0"),
        net_due=Decimal("2500"),
        currency="USD",
        status="certified",
    )
    session.add(claim)
    await session.flush()

    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)

    assert invoice.currency_code == "USD"
    assert Decimal(str(invoice.amount_subtotal)) == Decimal("2500.00")
    assert Decimal(str(invoice.tax_amount)) == Decimal("221.88")
    assert Decimal(str(invoice.amount_total)) == Decimal("2721.88")
