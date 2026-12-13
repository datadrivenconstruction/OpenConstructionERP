"""A schedule baseline names the BOQ revision its linked positions belong to."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.modules.boq.models import Position
from app.modules.boq.revisions import RevisionService
from app.modules.schedule.baseline_boq_link import boq_revisions_of
from tests._pg import transactional_session
from tests.modules.boq.test_revision_lineage import _seed


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.mark.asyncio
async def test_baseline_reports_the_revision_of_the_bill_it_was_planned_on(session) -> None:
    project_id, r0 = await _seed(session)
    r1 = (await RevisionService(session).create_revision(r0, user_id=None)).id
    slab_r0 = (
        await session.execute(select(Position.id).where(Position.boq_id == r0, Position.ordinal == "1"))
    ).scalar_one()
    slab_r1 = (
        await session.execute(select(Position.id).where(Position.boq_id == r1, Position.ordinal == "1"))
    ).scalar_one()

    assert [e["revision"] for e in await boq_revisions_of(session, project_id, [str(slab_r0)])] == ["R0"]
    assert [e["revision"] for e in await boq_revisions_of(session, project_id, [slab_r1])] == ["R1"]
    assert await boq_revisions_of(session, project_id, ["not-a-uuid", str(uuid.uuid4())]) == []
    assert await boq_revisions_of(session, uuid.uuid4(), [slab_r0]) == []
