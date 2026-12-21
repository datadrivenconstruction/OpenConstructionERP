# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Completing a variation order moves the contract sum only once the completion is committed (PostgreSQL).

``variations.contract_sum.updated`` was published the moment the order was
marked completed. Its subscriber bumps ``Contract.total_value`` in a session
of its own and commits, so a completion whose request then rolled back still
left the contract sum raised by the variation.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import patch

import pytest
import pytest_asyncio

from app.modules.contracts.models import Contract
from app.modules.projects.models import Project
from app.modules.users.models import User
from app.modules.variations.schemas import VariationOrderCreate
from app.modules.variations.service import VariationsService
from tests._pg import transactional_session

CONTRACT_SUM_EVENT = "variations.contract_sum.updated"


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


def _published(mock) -> list[str]:
    return [c.args[0] for c in mock.call_args_list if c.args]


@pytest.mark.asyncio
async def test_the_contract_sum_event_waits_for_the_commit(session) -> None:
    owner = User(id=uuid.uuid4(), email=f"vo-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x")
    session.add(owner)
    await session.flush()
    project = Project(id=uuid.uuid4(), name="Sum", owner_id=owner.id, currency="EUR", country_code="DE")
    session.add(project)
    await session.flush()
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        currency="EUR",
        total_value=Decimal("100000"),
        status="active",
    )
    session.add(contract)
    await session.flush()

    svc = VariationsService(session)
    vo = await svc.create_order(
        VariationOrderCreate(
            project_id=project.id,
            title="Extra drainage",
            final_cost_impact=Decimal("4200"),
            currency="EUR",
            affected_contract_id=contract.id,
        )
    )
    with patch("app.core.events.event_bus.publish_detached") as publish:
        await svc.transition_variation_order(vo.id, "in_progress")
        await svc.transition_variation_order(vo.id, "completed")
        assert "variations.vo.completed" in _published(publish)
        assert CONTRACT_SUM_EVENT not in _published(publish)

        await session.rollback()
        assert CONTRACT_SUM_EVENT not in _published(publish)
