"""PG: the duplicate-upload guard finds exactly the rows still parsing the same file.

Gated by ``OE_TEST_DB=pg`` (see conftest). The query filters on owner, project,
file name, size and the ``processing`` status; each of those must exclude a row
that differs only in that one value, and a standalone upload (no project) must
match only other standalone uploads.
"""

from __future__ import annotations

import uuid

import pytest

from app.modules.projects.models import Project
from app.modules.takeoff.models import TakeoffDocument
from app.modules.takeoff.repository import TakeoffRepository
from app.modules.users.models import User


async def _seed(session) -> tuple[User, Project]:
    owner = User(email=f"takeoff-proc-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(owner)
    await session.flush()
    project = Project(name="Processing guard", owner_id=owner.id, currency="EUR")
    session.add(project)
    await session.flush()
    return owner, project


def _row(owner, project, *, name="plan.pdf", size=2048, status="processing") -> TakeoffDocument:
    return TakeoffDocument(
        filename=name,
        pages=0,
        size_bytes=size,
        status=status,
        project_id=project.id if project else None,
        owner_id=owner.id,
    )


@pytest.mark.asyncio
async def test_list_processing_matches_only_the_same_file_still_parsing(pg_session):
    owner, project = await _seed(pg_session)
    other_owner, _ = await _seed(pg_session)
    _, other_project = await _seed(pg_session)

    target = _row(owner, project)
    pg_session.add_all(
        [
            target,
            _row(owner, project, name="other.pdf"),
            _row(owner, project, size=4096),
            _row(owner, project, status="uploaded"),
            _row(owner, project, status="error"),
            _row(other_owner, project),
            _row(owner, other_project),
        ]
    )
    await pg_session.flush()

    found = await TakeoffRepository(pg_session).list_processing(
        owner.id, project_id=project.id, filename="plan.pdf", size_bytes=2048
    )
    assert [d.id for d in found] == [target.id]


@pytest.mark.asyncio
async def test_list_processing_without_a_project_matches_standalone_uploads_only(pg_session):
    owner, project = await _seed(pg_session)
    standalone = _row(owner, None)
    pg_session.add_all([standalone, _row(owner, project)])
    await pg_session.flush()

    repo = TakeoffRepository(pg_session)
    found = await repo.list_processing(owner.id, project_id=None, filename="plan.pdf", size_bytes=2048)
    assert [d.id for d in found] == [standalone.id]
    assert await repo.list_processing(owner.id, project_id=None, filename="none.pdf", size_bytes=2048) == []
