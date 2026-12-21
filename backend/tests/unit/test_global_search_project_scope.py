"""Global search only returns records from projects the searcher can open.

The endpoint matched every project's tasks, RFIs, documents, BOQ positions,
meetings, inspections and NCRs for any signed-in user, and its ``project_id``
filter was not checked against the caller either.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.global_search_router import search
from app.modules.boq.models import BOQ, Position
from app.modules.projects.models import Project
from app.modules.rfi.models import RFI
from app.modules.tasks.models import Task
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _user(session: AsyncSession, role: str = "editor") -> User:
    user = User(email=f"gs-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="U", role=role)
    session.add(user)
    await session.flush()
    return user


async def _project_with_hits(session: AsyncSession, owner: User, token: str, status: str = "active") -> Project:
    project = Project(name=f"P {token}", owner_id=owner.id, currency="EUR", status=status)
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    session.add_all(
        [
            Task(project_id=project.id, task_type="general", title=f"Seal joint {token}"),
            RFI(project_id=project.id, rfi_number="RFI-1", subject=f"Rebar {token}", question="q", raised_by=owner.id),
            Position(boq_id=boq.id, ordinal="01.001", description=f"Concrete {token}", unit="m3"),
        ]
    )
    await session.flush()
    return project


@pytest.mark.asyncio
async def test_a_user_finds_nothing_in_another_users_project(session: AsyncSession) -> None:
    owner = await _user(session)
    outsider = await _user(session)
    token = uuid.uuid4().hex[:10]
    await _project_with_hits(session, owner, token)

    own = await search(session=session, user_id=str(owner.id), q=token, project_id=None, limit=50)
    other = await search(session=session, user_id=str(outsider.id), q=token, project_id=None, limit=50)

    assert {r["module"] for r in own} >= {"tasks", "rfi", "boq"}
    assert other == []


@pytest.mark.asyncio
async def test_project_filter_on_a_foreign_project_is_not_found(session: AsyncSession) -> None:
    owner = await _user(session)
    outsider = await _user(session)
    token = uuid.uuid4().hex[:10]
    project = await _project_with_hits(session, owner, token)

    with pytest.raises(HTTPException) as exc:
        await search(session=session, user_id=str(outsider.id), q=token, project_id=project.id, limit=50)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_an_archived_project_drops_out_of_search(session: AsyncSession) -> None:
    owner = await _user(session)
    token = uuid.uuid4().hex[:10]
    await _project_with_hits(session, owner, token, status="archived")

    assert await search(session=session, user_id=str(owner.id), q=token, project_id=None, limit=50) == []
