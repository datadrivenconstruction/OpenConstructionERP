"""The bill follows a measurement announced on the event bus, not only a sync call."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.core.events import Event, event_bus
from app.modules.boq import measurement_events


def test_the_boq_module_subscribes_to_the_takeoff_announcement() -> None:
    import app.modules.boq.events  # noqa: F401  registers the handlers on import

    assert measurement_events.MEASUREMENT_UPDATED in event_bus._handlers  # noqa: SLF001


@pytest.mark.asyncio
async def test_an_event_without_a_usable_id_is_ignored() -> None:
    await measurement_events.on_measurement_updated(Event(name="x", data={"measurement_id": "nope"}), grace=0)
    await measurement_events.on_measurement_updated(Event(name="x", data={}), grace=0)


@pytest.mark.asyncio
async def test_an_announced_measurement_is_synced_to_its_position(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    measurement = SimpleNamespace(linked_boq_position_id=str(uuid.uuid4()))

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def get(self, model: object, key: object) -> object:
            return measurement

        async def commit(self) -> None:
            seen.append("commit")

    class _Link:
        def __init__(self, session: object) -> None:
            pass

        async def sync_measurement(self, m: object) -> None:
            seen.append(m)

    monkeypatch.setattr(measurement_events, "async_session_factory", lambda: _Session())
    monkeypatch.setattr("app.modules.boq.measurement_link.MeasurementLinkService", _Link)

    await measurement_events.on_measurement_updated(
        Event(name=measurement_events.MEASUREMENT_UPDATED, data={"measurement_id": str(uuid.uuid4())}), grace=0
    )

    assert seen == [measurement, "commit"]
