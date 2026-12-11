"""A sub-section created after its siblings (e.g. from a takeoff link) still prints under its parent."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app.modules.boq.service import BOQService
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        from app.modules.users.models import User

        s.add(User(id=OWNER_ID, email=f"o-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O"))
        await s.flush()
        await s.commit()
        yield s


def _section(boq_id, ordinal, sort_order, parent_id=None):
    from app.modules.boq.models import Position

    return Position(
        id=uuid.uuid4(),
        boq_id=boq_id,
        parent_id=parent_id,
        ordinal=ordinal,
        description=f"Section {ordinal}",
        unit="",
        quantity="0",
        unit_rate="0",
        total="0",
        sort_order=sort_order,
    )


@pytest.mark.asyncio
async def test_child_section_follows_its_parent(session):
    from app.modules.boq.models import BOQ
    from app.modules.projects.models import Project

    project_id = uuid.uuid4()
    session.add(Project(id=project_id, name="P", owner_id=OWNER_ID, currency="EUR"))
    await session.flush()
    boq = BOQ(id=uuid.uuid4(), project_id=project_id, name="B")
    session.add(boq)
    await session.flush()
    a = _section(boq.id, "01", 0)
    b = _section(boq.id, "02", 1)
    session.add_all([a, b])
    await session.flush()
    # Created last, so sort_order alone would put it after "02".
    child = _section(boq.id, "01.1", 9, parent_id=a.id)
    grandchild = _section(boq.id, "01.1.1", 10, parent_id=child.id)
    session.add_all([child, grandchild])
    await session.commit()

    structured = await BOQService(session).get_boq_structured(boq.id)

    assert [s.ordinal for s in structured.sections] == ["01", "01.1", "01.1.1", "02"]
    assert [s.level for s in structured.sections] == [0, 1, 2, 0]
    assert structured.sections[1].parent_id == a.id
