"""Live link: a takeoff measurement that changes moves the position that is linked to it.

The takeoff service announces ``takeoff.measurement.updated``; this subscriber follows it
to the position (if any) and writes the new quantity with a history row. Takeoff stays
unaware of the bill.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.core.events import Event, event_bus
from app.database import async_session_factory

logger = logging.getLogger(__name__)

# The announcing request commits right after it publishes; read the row only then.
COMMIT_GRACE_SECONDS = 0.5

MEASUREMENT_UPDATED = "takeoff.measurement.updated"


async def on_measurement_updated(event: Event, *, grace: float = COMMIT_GRACE_SECONDS) -> None:
    """Sync the position linked to the measurement named by the event."""
    raw = (event.data or {}).get("measurement_id")
    try:
        measurement_id = uuid.UUID(str(raw))
    except (ValueError, AttributeError):
        return
    if grace:
        await asyncio.sleep(grace)
    from app.modules.boq.measurement_link import MeasurementLinkService
    from app.modules.takeoff.models import TakeoffMeasurement

    async with async_session_factory() as session:
        measurement = await session.get(TakeoffMeasurement, measurement_id)
        if measurement is None or not measurement.linked_boq_position_id:
            return
        await MeasurementLinkService(session).sync_measurement(measurement)
        await session.commit()


def register_handlers() -> None:
    """Idempotent; called from the BOQ event module."""
    event_bus.subscribe_once(MEASUREMENT_UPDATED, on_measurement_updated)
