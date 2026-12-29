# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The user and the session a token names are read together, with the same verdicts as before."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

import app.dependencies as deps
from app.config import get_settings
from app.core import rls
from app.modules.users.models import User, UserSession
from app.modules.users.service import create_access_token
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:

        @contextlib.asynccontextmanager
        async def same_session() -> AsyncIterator[AsyncSession]:
            # Every check starts from the database, as a new session would.
            s.expunge_all()
            yield s

        monkeypatch.setattr(deps, "async_session_factory", same_session)
        yield s


async def _person(s: AsyncSession, **fields: Any) -> tuple[User, str]:
    user = User(
        id=uuid.uuid4(),
        email=f"caller-{uuid.uuid4().hex[:8]}@test.io",
        hashed_password="x" * 60,
        full_name="Caller Test",
        role="editor",
        metadata_={},
        **fields,
    )
    s.add(user)
    await s.flush()
    return user, await _open_session(s, user)


async def _open_session(s: AsyncSession, user: User, revoked_at: datetime | None = None) -> str:
    sid = uuid.uuid4().hex
    s.add(
        UserSession(sid=sid, user_id=user.id, expires_at=datetime.now(UTC) + timedelta(days=1), revoked_at=revoked_at)
    )
    await s.flush()
    return sid


async def _verify(user: User, sid: str | None, issued_at: float | None = None) -> User:
    now = datetime.now(UTC).timestamp() if issued_at is None else issued_at
    return await deps.verify_user_exists_and_active(str(user.id), issued_at=now, session_id=sid)


@contextlib.contextmanager
def _statements(bind: Any) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        seen.append(statement)

    event.listen(bind, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", record)


async def test_both_rows_come_from_one_statement(session: AsyncSession) -> None:
    user, sid = await _person(session)
    with _statements((await session.connection()).sync_connection) as seen:
        found = await _verify(user, sid)
    assert found.id == user.id
    assert found.role == "editor"
    selects = [s for s in seen if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    assert "oe_users_session" in selects[0]


async def test_a_revoked_session_is_refused_and_the_other_one_is_not(session: AsyncSession) -> None:
    user, live = await _person(session)
    gone = await _open_session(session, user, revoked_at=datetime.now(UTC))
    assert (await _verify(user, live)).id == user.id
    with pytest.raises(HTTPException) as refused:
        await _verify(user, gone)
    assert (refused.value.status_code, refused.value.detail) == (
        401,
        "This session has been signed out. Please log in again.",
    )


async def test_a_deactivated_user_is_refused_before_the_session_is_judged(session: AsyncSession) -> None:
    user, _ = await _person(session, is_active=False)
    gone = await _open_session(session, user, revoked_at=datetime.now(UTC))
    for sid in (gone, None):
        with pytest.raises(HTTPException) as refused:
            await _verify(user, sid)
        assert refused.value.detail == "User not found or inactive"


async def test_a_password_change_is_judged_before_the_session(session: AsyncSession) -> None:
    changed = datetime.now(UTC)
    user, live = await _person(session, password_changed_at=changed)
    gone = await _open_session(session, user, revoked_at=changed)
    before = changed.timestamp() - 60
    for sid in (live, gone, None):
        with pytest.raises(HTTPException) as refused:
            await _verify(user, sid, issued_at=before)
        assert "password change" in refused.value.detail
    assert (await _verify(user, live, issued_at=changed.timestamp() + 1)).id == user.id


async def test_a_session_of_somebody_else_says_nothing_about_this_user(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a ``sid`` counts as not on file: honoured, and reported, as before."""
    user, _ = await _person(session)
    stranger, _ = await _person(session)
    foreign = await _open_session(session, stranger, revoked_at=datetime.now(UTC))
    reported: list[str] = []
    monkeypatch.setattr(deps, "_first_sighting_of_missing_session", lambda sid: bool(reported.append(sid)))
    missing = uuid.uuid4().hex
    for sid in (foreign, missing):
        assert (await _verify(user, sid)).id == user.id
    assert reported == [foreign, missing]


async def test_an_unknown_user_is_refused(session: AsyncSession) -> None:
    _, sid = await _person(session)
    nobody = User(id=uuid.uuid4())
    for claimed in (sid, None):
        with pytest.raises(HTTPException) as refused:
            await _verify(nobody, claimed)
        assert refused.value.detail == "User not found or inactive"


async def test_the_tenant_is_not_bound_while_the_caller_is_read(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row-level security still scopes the request to a caller who was verified first."""
    user, sid = await _person(session)
    token = create_access_token(user, get_settings(), sid=sid)
    bound: list[str | None] = []
    real = deps._load_caller

    async def watching(*args: Any) -> Any:
        bound.append(rls.current_request_tenant())
        return await real(*args)

    monkeypatch.setattr(deps, "_load_caller", watching)
    from starlette.requests import Request

    request = Request({"type": "http", "headers": []})
    payload = await deps.get_optional_user_payload(request, token, get_settings())
    assert payload is not None
    context = deps.rls_request_context(str(user.id), payload)
    await anext(context)
    assert rls.current_request_tenant() == str(user.id)
    await context.aclose()
    assert bound == [None]
    assert rls.current_request_tenant() is None
