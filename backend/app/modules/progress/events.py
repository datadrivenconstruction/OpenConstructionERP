# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Progress event handlers.

``progress.zone.updated``: when the project's location settings turn on auto writeback, the new zone
status is written onto the project's model elements (see :meth:`ZoneProgressService.writeback`).
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select

from app.core.events import Event, event_bus
from app.database import async_session_factory

logger = logging.getLogger(__name__)


async def _on_zone_updated(event: Event) -> None:
    data = event.data or {}
    if not data.get("auto_writeback"):
        return
    try:
        project_id = uuid.UUID(str(data.get("project_id")))
    except ValueError:
        return
    try:
        from app.modules.bim_hub.models import BIMModel
        from app.modules.progress.zones import ZoneProgressService

        async with async_session_factory() as session:
            model_ids = (
                (await session.execute(select(BIMModel.id).where(BIMModel.project_id == project_id))).scalars().all()
            )
            zones = ZoneProgressService(session)
            for model_id in model_ids:
                await zones.writeback(project_id, model_id)
            await session.commit()
    except Exception:  # noqa: BLE001 - a writeback failure must never break the reading that triggered it
        logger.exception("Zone status writeback failed for project %s", project_id)


event_bus.subscribe_once("progress.zone.updated", _on_zone_updated)
