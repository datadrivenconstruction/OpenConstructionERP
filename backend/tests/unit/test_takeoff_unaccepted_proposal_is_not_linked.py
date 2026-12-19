# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An AI proposal nobody accepted cannot feed a bill line (AI suggests, human confirms).

Worked example: a 12 m2 proposal is linked and pushed to a line holding 7 m2.
It is refused with 422 and the line keeps 7 m2; once accepted the same push gives 12 m2.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.boq.models import BOQ, Position
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.service import TakeoffService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _setup(session, review_status: str):
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(email=f"prop-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="Prop")
    session.add(user)
    await session.flush()
    project = Project(name="Proposal link", owner_id=user.id)
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Bill")
    session.add(boq)
    await session.flush()
    line = Position(
        boq_id=boq.id, ordinal="01.001", description="Line", unit="m2", quantity="7", unit_rate="10", total="70"
    )
    session.add(line)
    shape = TakeoffMeasurement(
        project_id=project.id,
        type="area",
        measurement_unit="m2",
        measurement_value=Decimal("12"),
        review_status=review_status,
    )
    session.add(shape)
    await session.flush()
    return line, shape


@pytest.mark.parametrize("push", [False, True])
async def test_a_proposed_measurement_is_refused(session, push) -> None:
    line, shape = await _setup(session, "proposed")
    with pytest.raises(HTTPException) as exc:
        await TakeoffService(session).link_measurement_to_boq(
            shape.id, str(line.id), existing=shape, push_quantity=push
        )
    assert exc.value.status_code == 422
    await session.refresh(line)
    await session.refresh(shape)
    assert Decimal(line.quantity) == Decimal("7")
    assert shape.linked_boq_position_id is None


async def test_an_accepted_measurement_still_pushes(session) -> None:
    line, shape = await _setup(session, "confirmed")
    await TakeoffService(session).link_measurement_to_boq(shape.id, str(line.id), existing=shape, push_quantity=True)
    await session.refresh(line)
    assert Decimal(line.quantity) == Decimal("12")
