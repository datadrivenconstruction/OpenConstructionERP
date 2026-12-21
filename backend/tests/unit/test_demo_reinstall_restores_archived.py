"""Asking again for a sample project that was archived restores that project.

Before, the installer found the archived row, answered "already installed" and
the person was left with nothing visible; a fresh install instead would collide
with the archived project's deterministic ids.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.core.demo_projects import install_demo_project
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

DEMO_ID = "residential-berlin"


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


@pytest.mark.asyncio
async def test_an_archived_sample_comes_back_instead_of_a_duplicate(session) -> None:
    owner = User(email=f"d-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(owner)
    await session.flush()
    archived = Project(
        name="Sample Berlin",
        owner_id=owner.id,
        currency="EUR",
        status="archived",
        metadata_={"demo_id": DEMO_ID},
    )
    session.add(archived)
    await session.flush()
    archived_id = archived.id

    result = await install_demo_project(session, DEMO_ID, owner_id=owner.id)

    assert result["project_id"] == str(archived_id)
    assert result.get("restored") is True
    status = (await session.execute(select(Project.status).where(Project.id == archived_id))).scalar_one()
    assert status == "active"
    count = await session.execute(select(func.count()).select_from(Project).where(Project.owner_id == owner.id))
    assert count.scalar() == 1
