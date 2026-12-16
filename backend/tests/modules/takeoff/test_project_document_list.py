"""Takeoff document list: a project listing is shared by every project member."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.database import engine as app_engine
from app.modules.projects.models import Project
from app.modules.takeoff import router as takeoff_router
from app.modules.takeoff.models import TakeoffDocument
from app.modules.takeoff.service import TakeoffService
from app.modules.users.models import User

PROJECT = uuid.uuid4()
OTHER_PROJECT = uuid.uuid4()
USER_A = uuid.uuid4()
USER_B = uuid.uuid4()
OUTSIDER = uuid.uuid4()


@pytest.fixture
async def session():
    # Real PostgreSQL of the suite, with real user/project rows for the FKs.
    engine = create_async_engine(app_engine.url)
    tables = [User.__table__, Project.__table__, TakeoffDocument.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        for uid in (USER_A, USER_B):
            s.add(User(id=uid, email=f"{uid.hex}@takeoff-list.test", hashed_password="x"))
        await s.flush()
        for pid in (PROJECT, OTHER_PROJECT):
            s.add(Project(id=pid, name=f"takeoff-list-{pid.hex[:6]}", owner_id=USER_A))
        await s.flush()
        for owner, project, name in (
            (USER_A, PROJECT, "a-in-project.pdf"),
            (USER_B, PROJECT, "b-in-project.pdf"),
            (USER_A, OTHER_PROJECT, "a-elsewhere.pdf"),
        ):
            s.add(TakeoffDocument(filename=name, project_id=project, owner_id=owner, pages=1, size_bytes=1))
        await s.commit()
        try:
            yield s
        finally:
            await s.rollback()
            await s.execute(delete(Project).where(Project.id.in_([PROJECT, OTHER_PROJECT])))
            await s.execute(delete(User).where(User.id.in_([USER_A, USER_B])))
            await s.commit()
    await engine.dispose()


def _members_only(monkeypatch):
    async def _verify(project_id, user_id, _session):
        if str(project_id) == str(PROJECT) and user_id in {str(USER_A), str(USER_B)}:
            return
        raise HTTPException(status_code=404, detail="Project not found")

    async def _reachable(_session, user_id, *, live_only=False):
        # A owns both projects, B reaches none: the cross-project list follows this set.
        return {PROJECT, OTHER_PROJECT} if user_id == str(USER_A) else set()

    monkeypatch.setattr(takeoff_router, "verify_project_access", _verify)
    monkeypatch.setattr(takeoff_router, "accessible_project_ids", _reachable)


async def _names(session, user, project_id):
    rows = await takeoff_router.list_documents(
        user_id=str(user), project_id=project_id, service=TakeoffService(session), session=session
    )
    return sorted(r["filename"] for r in rows)


@pytest.mark.asyncio
async def test_member_sees_documents_created_by_another_member(session, monkeypatch):
    _members_only(monkeypatch)
    expected = ["a-in-project.pdf", "b-in-project.pdf"]
    assert await _names(session, USER_B, str(PROJECT)) == expected
    assert await _names(session, USER_A, str(PROJECT)) == expected


@pytest.mark.asyncio
async def test_non_member_gets_404_and_sees_nothing(session, monkeypatch):
    _members_only(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await _names(session, OUTSIDER, str(PROJECT))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_listing_without_project_shows_every_reachable_project(session, monkeypatch):
    _members_only(monkeypatch)
    # A reaches both projects, so A also sees what B uploaded into one of them.
    assert await _names(session, USER_A, None) == ["a-elsewhere.pdf", "a-in-project.pdf", "b-in-project.pdf"]
    # B reaches no project: only B's own uploads.
    assert await _names(session, USER_B, None) == ["b-in-project.pdf"]
