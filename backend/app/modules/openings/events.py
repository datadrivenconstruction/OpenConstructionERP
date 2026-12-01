# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Openings subscribers: a finished clash run closes requests whose clash is gone."""

from __future__ import annotations

import logging
import uuid

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)


async def _on_clash_run_completed(event: Event) -> None:
    data = event.data or {}
    try:
        project_id = uuid.UUID(str(data.get("project_id")))
        run_id = str(data.get("run_id") or "")
    except (ValueError, TypeError):
        return
    if not run_id:
        return
    from app.database import async_session_factory  # noqa: PLC0415
    from app.modules.openings.service import auto_resolve_for_run  # noqa: PLC0415

    try:
        async with async_session_factory() as session:
            touched = await auto_resolve_for_run(session, project_id, run_id)
            await session.commit()
        if touched:
            logger.info("openings: clash run %s resolved %d request(s)", run_id, len(touched))
    except Exception:  # noqa: BLE001 - a subscriber never breaks the clash run
        logger.exception("openings: auto-resolve failed for clash run %s", run_id)


def register_subscribers() -> None:
    event_bus.subscribe_once("clash.run.completed", _on_clash_run_completed)
