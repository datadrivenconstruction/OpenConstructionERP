"""One project's assignments in one request.

The schedule grid used to ask for the bookings of every activity separately,
one request per row. These tests pin the project-scoped read that replaces
it: the project scope and the activity filter live in the SQL (count and
page alike), paging has a stable order, and the route is reachable rather
than swallowed by ``/assignments/{assignment_id}``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.resources.repository import AssignmentRepository
from app.modules.resources.router import router


class _StubSession:
    def __init__(self) -> None:
        self.executed: list[Any] = []

    async def execute(self, stmt: Any) -> Any:
        self.executed.append(stmt)
        return SimpleNamespace(
            scalar_one=lambda: 0,
            scalars=lambda: SimpleNamespace(all=lambda: []),
        )


def _where_text(stmt: Any) -> str:
    clause = getattr(stmt, "whereclause", None)
    return str(clause) if clause is not None else ""


@pytest.mark.asyncio
async def test_project_list_scopes_the_project_in_count_and_page() -> None:
    session = _StubSession()
    await AssignmentRepository(session).list_for_project(uuid.uuid4())

    count_stmt, page_stmt = session.executed[0], session.executed[-1]
    assert "project_id" in str(count_stmt)
    assert "project_id" in _where_text(page_stmt)
    assert "activity_id" not in _where_text(page_stmt)


@pytest.mark.asyncio
async def test_project_list_keeps_only_activity_bookings_when_asked() -> None:
    session = _StubSession()
    await AssignmentRepository(session).list_for_project(uuid.uuid4(), linked_to_activity=True)

    count_stmt, page_stmt = session.executed[0], session.executed[-1]
    assert "activity_id IS NOT NULL" in str(count_stmt)
    assert "activity_id IS NOT NULL" in _where_text(page_stmt)


@pytest.mark.asyncio
async def test_project_list_pages_in_a_stable_order() -> None:
    session = _StubSession()
    await AssignmentRepository(session).list_for_project(uuid.uuid4())

    first, tie_break = (str(c) for c in session.executed[-1]._order_by_clauses)
    assert first.endswith("start_at DESC")
    assert tie_break.endswith(".id")


def test_by_project_route_is_matched_before_the_assignment_id_route() -> None:
    paths = [getattr(r, "path", "") for r in router.routes]
    by_project = paths.index("/assignments/by-project/")
    by_id = paths.index("/assignments/{assignment_id}")
    assert by_project < by_id
