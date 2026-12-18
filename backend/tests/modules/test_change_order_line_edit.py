# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Editing a change order line moves the order's total, and only while it is a draft."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.changeorders.schemas import ChangeOrderCreate, ChangeOrderItemCreate, ChangeOrderItemUpdate
from app.modules.changeorders.service import ChangeOrderService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


async def test_an_edited_line_reprices_the_order_without_a_contract_and_locks_on_submit() -> None:
    async with transactional_session() as session:
        owner = User(id=uuid.uuid4(), email=f"co-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x")
        session.add(owner)
        await session.flush()
        project = Project(id=uuid.uuid4(), name="Line edit", owner_id=owner.id, currency="USD", country_code="US")
        session.add(project)
        await session.flush()
        service = ChangeOrderService(session)
        order = await service.create_order(ChangeOrderCreate(project_id=project.id, title="Slab"))
        order_id = order.id
        kept = await service.add_item(
            order_id, ChangeOrderItemCreate(description="Kept", change_type="added", new_quantity="1", new_rate="50")
        )
        item = await service.add_item(
            order_id,
            ChangeOrderItemCreate(
                description="Slab", original_quantity="10", new_quantity="12", original_rate="100", new_rate="100"
            ),
        )
        item_id = item.id
        assert kept.id != item_id

        edited = await service.update_item(
            order_id, item_id, ChangeOrderItemUpdate(description="Slab 300", new_quantity="8", unit="m3")
        )
        assert (edited.description, edited.unit) == ("Slab 300", "m3")
        assert Decimal(str(edited.cost_delta)) == Decimal("-200.00")
        order = await service.get_order(order_id)
        await session.refresh(order)
        assert Decimal(str(order.cost_impact)) == Decimal("-150.00")

        await service.submit_order(order_id, str(owner.id))
        with pytest.raises(HTTPException) as refused:
            await service.update_item(order_id, item_id, ChangeOrderItemUpdate(new_quantity="9"))
        assert refused.value.status_code == 400
