"""A change order on a project with no contract takes line items; only draft orders do (PostgreSQL)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.changeorders.schemas import ChangeOrderCreate, ChangeOrderItemCreate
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


async def _project(session: AsyncSession) -> uuid.UUID:
    user = User(email=f"nc-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="CO", role="admin")
    session.add(user)
    await session.flush()
    proj = Project(name=f"NC {uuid.uuid4().hex[:6]}", owner_id=user.id, currency="USD")
    session.add(proj)
    await session.flush()
    return proj.id


@pytest.mark.asyncio
async def test_a_draft_without_a_contract_takes_priced_lines(session):
    pid = await _project(session)
    svc = ChangeOrderService(session)
    order = await svc.create_order(ChangeOrderCreate(project_id=pid, title="Extra slab"))
    assert not (order.metadata_ or {}).get("contract_id")
    item = await svc.add_item(
        order.id,
        ChangeOrderItemCreate(description="Slab", change_type="added", new_quantity="12", new_rate="30", unit="m2"),
    )
    assert Decimal(item.cost_delta) == Decimal("360.00")
    refreshed = await svc.get_order(order.id)
    assert Decimal(str(refreshed.cost_impact)) == Decimal("360.00")


@pytest.mark.asyncio
async def test_lines_are_refused_once_the_order_is_submitted(session):
    pid = await _project(session)
    svc = ChangeOrderService(session)
    order = await svc.create_order(ChangeOrderCreate(project_id=pid, title="Locked"))
    await svc.add_item(
        order.id, ChangeOrderItemCreate(description="A", change_type="added", new_quantity="1", new_rate="5")
    )
    await svc.submit_order(order.id, str(uuid.uuid4()))
    with pytest.raises(HTTPException) as err:
        await svc.add_item(
            order.id, ChangeOrderItemCreate(description="B", change_type="added", new_quantity="1", new_rate="5")
        )
    assert err.value.status_code == 400
