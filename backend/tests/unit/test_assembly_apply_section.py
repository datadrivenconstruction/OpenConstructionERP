"""Apply-to-BOQ places the new position inside the chosen section and refuses a bad parent_id."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.assemblies.schemas import ApplyToBOQRequest, AssemblyCreate, ComponentCreate
from app.modules.assemblies.service import AssemblyService
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()
PROJECT_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        from app.modules.projects.models import Project
        from app.modules.users.models import User

        s.add(
            User(
                id=OWNER_ID,
                email=f"sect-{uuid.uuid4().hex[:6]}@test.io",
                hashed_password="x",
                full_name="SectionOwner",
            )
        )
        await s.flush()
        s.add(Project(id=PROJECT_ID, name="Section Test", owner_id=OWNER_ID, currency="EUR"))
        await s.commit()
        yield s


async def _assembly(session):
    svc = AssemblyService(session)
    asm = await svc.create_assembly(
        AssemblyCreate(code=f"SEC-{uuid.uuid4().hex[:6]}", name="Wall", unit="m3"),
        owner_id=str(OWNER_ID),
    )
    await svc.add_component(
        asm.id,
        ComponentCreate(description="Concrete", unit="m3", factor=1.0, quantity=1.0, unit_cost=Decimal("100")),
    )
    return svc, asm


async def _boq_with_two_sections(session):
    from app.modules.boq.models import BOQ, Position

    boq = BOQ(project_id=PROJECT_ID, name="Sections BOQ")
    session.add(boq)
    await session.flush()
    rows = [
        Position(boq_id=boq.id, ordinal="01", description="Sec A", unit="section", sort_order=0),
        Position(boq_id=boq.id, ordinal="02", description="Sec B", unit="section", sort_order=1),
    ]
    session.add_all(rows)
    await session.flush()
    return boq, rows[0], rows[1]


@pytest.mark.asyncio
async def test_position_lands_in_chosen_section_before_later_sections(session):
    svc, asm = await _assembly(session)
    boq, sec_a, sec_b = await _boq_with_two_sections(session)

    pos = await svc.apply_to_boq(asm.id, ApplyToBOQRequest(boq_id=boq.id, quantity=2.0, parent_id=sec_a.id))

    assert pos.parent_id == sec_a.id
    await session.refresh(sec_b)
    assert sec_a.sort_order < pos.sort_order < sec_b.sort_order
    assert pos.ordinal not in {"01", "02"}


@pytest.mark.asyncio
async def test_omitted_section_keeps_end_of_boq(session):
    svc, asm = await _assembly(session)
    boq, _sec_a, sec_b = await _boq_with_two_sections(session)

    pos = await svc.apply_to_boq(asm.id, ApplyToBOQRequest(boq_id=boq.id, quantity=1.0))

    assert pos.parent_id is None
    assert pos.sort_order > sec_b.sort_order


@pytest.mark.asyncio
async def test_foreign_or_non_section_parent_is_400(session):
    from app.modules.boq.models import BOQ, Position

    svc, asm = await _assembly(session)
    boq, _sec_a, _sec_b = await _boq_with_two_sections(session)
    other = BOQ(project_id=PROJECT_ID, name="Other BOQ")
    session.add(other)
    await session.flush()
    foreign = Position(boq_id=other.id, ordinal="01", description="Foreign", unit="section", sort_order=0)
    line = Position(
        boq_id=boq.id, ordinal="10", description="Line", unit="m3", quantity="2", unit_rate="5", sort_order=5
    )
    session.add_all([foreign, line])
    await session.flush()

    for bad in (foreign.id, line.id, uuid.uuid4()):
        with pytest.raises(HTTPException) as exc:
            await svc.apply_to_boq(asm.id, ApplyToBOQRequest(boq_id=boq.id, quantity=1.0, parent_id=bad))
        assert exc.value.status_code == 400
