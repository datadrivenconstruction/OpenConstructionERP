"""A typed percent sign or underscore searches for itself."""

import uuid

import pytest

from app.modules.rfi.repository import RFIRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_wildcards_in_the_search_are_literal() -> None:
    session = CaptureSession()

    await RFIRepository(session).list_for_project(uuid.uuid4(), search="100%_", with_total=False)  # type: ignore[arg-type]

    params = session.statements[-1].compile().params.values()
    assert "%100\\%\\_%" in params
