"""Sidebar badges cost one SQL statement and count only open items of the project."""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sidebar_badges_router import sidebar_badges
from app.modules.rfi.models import RFI
from app.modules.tasks.models import Task


@pytest_asyncio.fixture
async def session():
    import app.modules.file_versions.models  # noqa: F401
    import app.modules.projects.models  # noqa: F401
    import app.modules.safety.models  # noqa: F401
    import app.modules.users.models  # noqa: F401
    from app.database import Base, async_session_factory, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_session_factory() as s:
        yield s
        await s.rollback()


async def _project(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(email=f"badges-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="B", role="editor")
    session.add(user)
    await session.flush()
    project = Project(name="Badges", owner_id=user.id)
    session.add(project)
    await session.flush()
    return project.id, user.id


async def _allow(*_args, **_kwargs) -> None:
    return None


async def _insert(session: AsyncSession, table, **values) -> None:
    await session.execute(table.insert().values(id=uuid.uuid4(), **values))


@pytest.mark.asyncio
async def test_badges_issue_one_statement_and_count_open_items(session: AsyncSession, monkeypatch) -> None:  # noqa: ANN001
    # The access check has its own IDOR test; this one counts the badge query only.
    monkeypatch.setattr("app.core.sidebar_badges_router.verify_project_access", _allow)
    project, owner = await _project(session)
    other, _ = await _project(session)
    statements: list[str] = []

    def _record(conn, cursor, statement, *args) -> None:  # noqa: ANN001
        statements.append(statement)

    for status in ("draft", "open", "completed"):
        await _insert(session, Task.__table__, project_id=project, task_type="task", title="t", status=status)
    await _insert(session, Task.__table__, project_id=other, task_type="task", title="t", status="open")
    for status in ("draft", "open", "closed"):
        await _insert(
            session,
            RFI.__table__,
            project_id=project,
            rfi_number=f"RFI-{status}",
            subject="s",
            question="q",
            raised_by=uuid.uuid4(),
            status=status,
        )
    await session.flush()

    sync_engine = session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _record)
    try:
        result = await sidebar_badges(session=session, project_id=project, user_id=str(owner))
    finally:
        event.remove(sync_engine, "before_cursor_execute", _record)

    assert len(statements) == 1
    assert result.tasks_open == 2
    assert result.rfi_open == 2
    assert result.safety_open == 0
