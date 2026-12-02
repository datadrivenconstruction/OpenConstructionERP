# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice event handlers.

Published by the service (after commit): ``site_notices.notice.created``,
``.issued``, ``.responded``, ``.closed``, ``.escalated``, ``.withdrawn`` and
``site_notices.remark.verified`` / ``.rejected``; ``site_notices.draft.created_from_photo``
when a draft is confirmed from photo suggestions (``photo_draft.py``).

Subscribed: ``deadlines.site_notices.escalated``. The deadline sweep reminds
and escalates overdue remarks on its own; this handler only marks the notice
escalated so the register shows it.
"""

from __future__ import annotations

import logging

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)

ESCALATION_EVENT = "deadlines.site_notices.escalated"


async def _on_deadline_escalated(event: Event) -> None:
    data = event.data or {}
    if data.get("entity_type") != "site_notice_remark":
        return
    try:
        from app.database import async_session_factory
        from app.modules.site_notices.service import escalate_from_deadline

        async with async_session_factory() as session:
            if await escalate_from_deadline(session, str(data.get("entity_id") or "")):
                await session.commit()
    except Exception:  # noqa: BLE001 - a subscriber never breaks the sweep
        logger.warning("site_notices: escalation from deadline failed", exc_info=True)


def register_site_notices_subscriptions() -> None:
    """Idempotent: safe to call on every startup."""
    event_bus.subscribe_once(ESCALATION_EVENT, _on_deadline_escalated)
