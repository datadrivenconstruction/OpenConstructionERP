"""A document id that is no UUID names no document."""

import pytest

from app.modules.takeoff.service import TakeoffService


@pytest.mark.asyncio
async def test_an_id_that_is_no_uuid_finds_nothing() -> None:
    service = TakeoffService.__new__(TakeoffService)

    assert await service.get_document("nothing") is None
