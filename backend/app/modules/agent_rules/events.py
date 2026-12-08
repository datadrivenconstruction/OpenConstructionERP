# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Event-triggered rules: a bus event re-checks the changed record against the rules watching it.

Only rules on the event's own project fire, each as its owner, and only for the record the event
names, so an event in one project can never run, or reveal data to, a rule elsewhere.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select

from app.core.events import Event, event_bus
from app.modules.agent_rules.sources import event_names

logger = logging.getLogger(__name__)

# Event payload keys that name the changed record, per event family.
_ENTITY_KEYS = ("position_id", "rfi_id", "submittal_id", "change_order_id", "co_id", "budget_id")


def _uuid(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except (ValueError, TypeError):
        return None


async def _project_of(session: Any, data: dict[str, Any]) -> uuid.UUID | None:
    pid = _uuid(data.get("project_id"))
    if pid is not None:
        return pid
    boq_id = _uuid(data.get("boq_id"))
    if boq_id is not None:
        from app.modules.boq.models import BOQ

        return (await session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
    co_id = _uuid(data.get("co_id") or data.get("change_order_id"))
    if co_id is not None:
        from app.modules.changeorders.models import ChangeOrder

        return (
            await session.execute(select(ChangeOrder.project_id).where(ChangeOrder.id == co_id))
        ).scalar_one_or_none()
    return None


async def handle_event(event_name: str, data: dict[str, Any], session: Any | None = None) -> int:
    """Run the enabled rules on the event's project that subscribe to ``event_name``."""
    from app.modules.agent_rules.models import AgentRule
    from app.modules.agent_rules.service import fire_rules

    async def _go(s: Any) -> int:
        project_id = await _project_of(s, data)
        if project_id is None:
            return 0
        rules = list(
            (
                await s.execute(
                    select(AgentRule).where(
                        AgentRule.enabled.is_(True),
                        AgentRule.trigger_type == "event",
                        AgentRule.trigger_event == event_name,
                        AgentRule.project_id == project_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rules:
            return 0
        entity_ids = {str(v) for k in _ENTITY_KEYS if (v := _uuid(data.get(k))) is not None} or None
        return await fire_rules(s, rules, trigger=f"event:{event_name}", entity_ids=entity_ids)

    if session is not None:
        return await _go(session)
    from app.database import async_session_factory

    async with async_session_factory() as s:
        fired = await _go(s)
        await s.commit()
        return fired


def _make_handler(event_name: str):  # type: ignore[no-untyped-def]
    async def _handler(event: Event) -> None:
        try:
            await handle_event(event_name, event.data or {})
        except Exception:  # noqa: BLE001 - a bus handler must never raise out
            logger.exception("agent_rules handler for %s failed", event_name)

    _handler.__qualname__ = f"agent_rules.on_{event_name}"
    return _handler


for _name in event_names():
    event_bus.subscribe(_name, _make_handler(_name))
