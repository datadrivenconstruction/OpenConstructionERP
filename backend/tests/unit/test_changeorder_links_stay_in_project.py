"""A change order may only link purchase orders and RFIs of its own project."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.changeorders.models import ChangeOrder
from app.modules.changeorders.schemas import ChangeOrderUpdate
from app.modules.changeorders.service import ChangeOrderService
from app.modules.procurement.models import PurchaseOrder
from app.modules.projects.models import Project
from app.modules.rfi.models import RFI
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _world(session: AsyncSession) -> dict:
    owner = User(email=f"co{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(owner)
    await session.flush()
    home = Project(name="Home", owner_id=owner.id)
    other = Project(name="Other", owner_id=owner.id)
    session.add_all([home, other])
    await session.flush()
    rows = {
        "order": ChangeOrder(project_id=home.id, code="CO-001", title="Extra slab"),
        "own_po": PurchaseOrder(project_id=home.id, po_number="PO-H1"),
        "other_po": PurchaseOrder(project_id=other.id, po_number="PO-O1"),
        "other_rfi": RFI(project_id=other.id, rfi_number="RFI-1", subject="s", question="q", raised_by=owner.id),
    }
    session.add_all(rows.values())
    await session.flush()
    return rows


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "key"), [("linked_po_ids", "other_po"), ("linked_rfi_ids", "other_rfi")])
async def test_link_to_another_projects_record_is_refused(session: AsyncSession, field: str, key: str) -> None:
    w = await _world(session)
    svc = ChangeOrderService(session)
    with pytest.raises(HTTPException) as exc:
        await svc.update_order(w["order"].id, ChangeOrderUpdate(**{field: [w[key].id]}))
    assert exc.value.status_code == 422
    assert not (await svc.get_order(w["order"].id)).linked_po_ids


@pytest.mark.asyncio
async def test_link_to_own_purchase_order_is_kept(session: AsyncSession) -> None:
    w = await _world(session)
    order = await ChangeOrderService(session).update_order(
        w["order"].id, ChangeOrderUpdate(linked_po_ids=[w["own_po"].id])
    )
    assert [str(x) for x in order.linked_po_ids] == [str(w["own_po"].id)]
