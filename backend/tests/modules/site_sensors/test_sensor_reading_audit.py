"""The change log of hand-entered sensor readings answers once it holds an entry."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.site_sensors import router
from app.modules.site_sensors.service import SiteSensorsService


@pytest.mark.asyncio
async def test_the_change_log_of_a_device_lists_its_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    device_id = uuid.uuid4()
    entry = SimpleNamespace(
        id=uuid.uuid4(),
        device_id=device_id,
        recorded_at=datetime(2026, 12, 1, 8, tzinfo=UTC),
        action="update",
        value_before=11.5,
        value_after=12.0,
        note="Read again",
        user_id=None,
        created_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    service = SiteSensorsService(AsyncMock())
    monkeypatch.setattr(service, "repo", SimpleNamespace(audit=AsyncMock(return_value=[entry])))
    monkeypatch.setattr(service, "_user_names", AsyncMock(return_value={}))
    monkeypatch.setattr(router, "SiteSensorsService", lambda session: service)
    monkeypatch.setattr(router, "_device_for_user", AsyncMock())

    answer = await router.reading_audit(device_id, str(uuid.uuid4()), AsyncMock())

    assert answer.total == 1
    assert answer.items[0].device_id == device_id
    assert answer.items[0].value_after == 12.0
