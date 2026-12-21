# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A change order's lines and total are rounded to the order's own currency (PostgreSQL).

Every line delta and the order total were rounded to cents whatever the
currency, so an order in won or dong carried half-units that do not exist and
posted them into the contract sum it amends.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.changeorders.schemas import ChangeOrderCreate, ChangeOrderItemCreate, ChangeOrderItemUpdate
from app.modules.changeorders.service import ChangeOrderService
from app.modules.changeorders.validators import register_changeorders_validation_rules
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    register_changeorders_validation_rules()
    async with transactional_session() as s:
        yield s


async def _project(session: AsyncSession, currency: str) -> uuid.UUID:
    user = User(email=f"rc-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="CO", role="admin")
    session.add(user)
    await session.flush()
    proj = Project(name=f"RC {uuid.uuid4().hex[:6]}", owner_id=user.id, currency=currency)
    session.add(proj)
    await session.flush()
    return proj.id


@pytest.mark.asyncio
async def test_a_won_order_has_no_fractional_won(session):
    svc = ChangeOrderService(session)
    order = await svc.create_order(ChangeOrderCreate(project_id=await _project(session, "KRW"), title="Extra wall"))
    assert order.currency == "KRW"

    item = await svc.add_item(
        order.id,
        ChangeOrderItemCreate(description="Wall", change_type="added", new_quantity="1.5", new_rate="333", unit="m2"),
    )
    assert Decimal(str(item.cost_delta)) == Decimal("500")
    await svc.add_item(
        order.id,
        ChangeOrderItemCreate(description="Lintel", change_type="added", new_quantity="0.5", new_rate="101", unit="m"),
    )
    refreshed = await svc.get_order(order.id)
    assert Decimal(str(refreshed.cost_impact)) == Decimal("551")

    updated = await svc.update_item(order.id, item.id, ChangeOrderItemUpdate(new_quantity="2.5"))
    assert Decimal(str(updated.cost_delta)) == Decimal("833")


@pytest.mark.asyncio
async def test_a_dollar_order_still_rounds_to_cents(session):
    svc = ChangeOrderService(session)
    order = await svc.create_order(ChangeOrderCreate(project_id=await _project(session, "USD"), title="Extra wall"))
    item = await svc.add_item(
        order.id,
        ChangeOrderItemCreate(description="Wall", change_type="added", new_quantity="1.5", new_rate="3.33", unit="m2"),
    )
    assert Decimal(str(item.cost_delta)) == Decimal("5.00")
    refreshed = await svc.get_order(order.id)
    assert Decimal(str(refreshed.cost_impact)) == Decimal("5.00")
