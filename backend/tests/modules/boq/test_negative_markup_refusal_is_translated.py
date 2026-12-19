"""A negative percentage on a markup that is not a tender adjustment is refused in the reader's language."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def test_negative_overhead_is_refused_in_german(session: AsyncSession) -> None:
    from app.core.i18n import set_locale, t
    from app.modules.boq.models import BOQ, BOQMarkup
    from app.modules.boq.schemas import MarkupUpdate
    from app.modules.boq.service import BOQService
    from app.modules.projects.models import Project

    project = Project(name=f"Markup {uuid.uuid4().hex[:6]}", currency="EUR", region="DACH", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Bill", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    markup = BOQMarkup(
        boq_id=boq.id,
        name="Overhead",
        markup_type="percentage",
        category="overhead",
        percentage="10",
        fixed_amount="0",
        apply_to="direct_cost",
        sort_order=0,
        is_active=True,
        metadata_={},
    )
    session.add(markup)
    await session.flush()

    set_locale("de")
    try:
        with pytest.raises(HTTPException) as caught:
            await BOQService(session).update_markup(markup.id, MarkupUpdate(percentage=-5))
    finally:
        set_locale("en")

    assert caught.value.status_code == 422
    expected = t("boq.markup_negative_percentage", locale="de")
    assert caught.value.detail == expected
    assert "Angebotsanpassung" in expected
