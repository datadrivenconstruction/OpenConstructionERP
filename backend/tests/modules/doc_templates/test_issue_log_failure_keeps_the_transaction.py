"""A failed issue log row must not break the request that printed the document.

The row used to be flushed in a bare try/except: the error was swallowed, but
PostgreSQL had aborted the transaction, so the route's commit after the render
answered 500 instead of the PDF. The row now goes in a savepoint.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.modules.doc_templates.layout_service import record_issue
from app.modules.doc_templates.models import DocTemplateIssue
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


def _row(record_id: str, locale: str = "en") -> DocTemplateIssue:
    return DocTemplateIssue(kind="finance.payment", record_id=record_id, locale=locale, text_locale="en")


async def test_a_failed_issue_row_leaves_the_transaction_usable(db_session) -> None:
    kept = uuid.uuid4().hex
    db_session.add(_row(kept))
    await db_session.flush()

    # Longer than the column allows: PostgreSQL refuses the insert.
    await record_issue(db_session, _row(uuid.uuid4().hex, locale="x" * 40))

    rows = (await db_session.execute(select(DocTemplateIssue.record_id))).scalars().all()
    assert kept in rows


async def test_a_good_issue_row_is_written(db_session) -> None:
    record_id = uuid.uuid4().hex
    await record_issue(db_session, _row(record_id))
    rows = (await db_session.execute(select(DocTemplateIssue.record_id))).scalars().all()
    assert record_id in rows
