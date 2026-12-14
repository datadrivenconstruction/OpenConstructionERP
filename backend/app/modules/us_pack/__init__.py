# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""US regional pack."""

import logging

logger = logging.getLogger(__name__)


async def on_startup() -> None:
    """Seed the US pool, ADU and landscape assembly templates. Best effort."""
    try:
        from app.database import async_session_factory
        from app.modules.us_pack.assembly_templates import seed_us_assembly_templates

        async with async_session_factory() as session:
            await seed_us_assembly_templates(session)
    except Exception:  # noqa: BLE001 - a startup hook must not stop module boot
        logger.warning("US assembly templates seed failed at startup", exc_info=True)
