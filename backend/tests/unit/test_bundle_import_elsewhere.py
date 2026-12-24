"""A project bundle imports where the rows it refers to are missing or already present."""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from sqlalchemy import delete, select

from app.modules.assemblies.models import Assembly
from app.modules.projects.models import Project
from app.modules.projects.service import ProjectService
from app.modules.users.models import User
from tests.unit.test_bundle_carries_the_whole_project import (
    _add,
    _bundle,
    _seed,
    _snapshot,
    session,  # noqa: F401 - the fixture
)


def _user() -> User:
    return User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", full_name="U")


async def _forget(session, source, *users) -> None:  # noqa: F811
    """Leave the database as an instance that never held the source project or its people."""
    await session.execute(delete(Project).where(Project.id == source.id))
    await session.execute(delete(User).where(User.id.in_([source.owner_id, *(u.id for u in users)])))
    session.expunge_all()


@pytest.mark.asyncio
async def test_a_project_from_another_server_belongs_to_the_importing_user(session):  # noqa: F811
    from app.modules.projects.router import post_import_bundle

    source = await _seed(session)
    await _add(session, Assembly(id=uuid.uuid4(), code="A1", name="Wall", unit="m2", project_id=source.id))
    expected = await _snapshot(session, source.id)
    raw = await _bundle(session, source)
    await session.execute(delete(Assembly).where(Assembly.project_id == source.id))
    await _forget(session, source)
    importer = _user()
    await _add(session, importer)

    result = await post_import_bundle(
        user_id=str(importer.id),
        payload={"sub": str(importer.id), "role": "admin"},
        session=session,
        file=UploadFile(io.BytesIO(raw), filename="p.ocep"),
        mode="new_project",
        target_project_id=None,
        new_project_name=None,
        service=ProjectService(session, SimpleNamespace()),
    )

    pid = uuid.UUID(result.project_id)
    assert (await session.execute(select(Project.owner_id).where(Project.id == pid))).scalar_one() == importer.id
    assert (await session.execute(select(Assembly.owner_id).where(Assembly.project_id == pid))).scalar_one() == (
        importer.id
    )
    assert await _snapshot(session, pid) == expected
