# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Live sync of measurements, BOQ positions and their links (RFC 38 R10).

Domain services publish their ordinary events after commit; this bridge turns
them into one ``entity_changed`` frame and fans it out over the presence rooms
that already exist. A room is keyed ``(entity_type, entity_id)`` and a socket
can only join it after the tenant gate in the presence route has passed, so a
client of another project never receives these frames: delivery is scoped by
room membership, not by a filter applied afterwards.

Rooms used: ``("boq", boq_id)`` for positions and links, ``("document",
document_id)`` / ``("takeoff_document", document_id)`` for measurements. A
measurement linked to a position is sent to both a document and a BOQ room.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from app.modules.collaboration_locks.presence_hub import presence_hub

logger = logging.getLogger(__name__)

ENTITY_CHANGED = "entity_changed"

# bus event -> (entity kind, operation); the room is derived from the payload.
_EVENTS: dict[str, tuple[str, str]] = {
    "boq.position.created": ("position", "created"),
    "boq.position.updated": ("position", "updated"),
    "boq.position.deleted": ("position", "deleted"),
    "boq.position.duplicated": ("position", "created"),
    "boq.section.created": ("position", "created"),
    "boq.positions.bulk_created": ("position", "bulk"),
    "boq.positions.sheet_edited": ("position", "bulk"),
    "boq.positions.resource_propagated": ("position", "bulk"),
    "boq.quantity_link.created": ("link", "created"),
    "boq.quantity_link.applied": ("link", "bulk"),
    "takeoff.measurement.created": ("measurement", "created"),
    "takeoff.measurement.updated": ("measurement", "updated"),
    "takeoff.measurement.deleted": ("measurement", "deleted"),
    "takeoff.measurement.bulk_created": ("measurement", "bulk"),
    "takeoff.measurement.linked": ("link", "created"),
    "takeoff.document.page_scales_updated": ("page_scales", "updated"),
}


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _frame(kind: str, op: str, data: dict[str, Any]) -> dict[str, Any]:
    ids = data.get("position_ids") or data.get("measurement_ids")
    return {
        "event": ENTITY_CHANGED,
        "entity": kind,
        "op": op,
        "id": data.get("measurement_id") or data.get("position_id") or data.get("link_id"),
        "ids": [str(i) for i in ids] if ids else None,
        "position_id": data.get("position_id") or data.get("boq_position_id"),
        "boq_id": data.get("boq_id"),
        "document_id": data.get("document_id"),
        # Monotonic row version where the domain has one (BOQ positions);
        # clients keep the higher of the cached and the incoming value.
        "version": data.get("version"),
        "ts": datetime.now(UTC).isoformat(),
    }


def _rooms(data: dict[str, Any]) -> list[tuple[str, uuid.UUID]]:
    rooms: list[tuple[str, uuid.UUID]] = []
    boq_id = _uuid(data.get("boq_id"))
    document_id = _uuid(data.get("document_id"))
    if boq_id is not None:
        rooms.append(("boq", boq_id))
    if document_id is not None:
        # A measurement's document is a takeoff upload or a Project Files
        # document; a room with no subscribers costs one dict lookup.
        rooms.append(("document", document_id))
        rooms.append(("takeoff_document", document_id))
    return rooms


def _make_handler(kind: str, op: str):
    async def _handler(event: Any) -> None:
        data = getattr(event, "data", {}) or {}
        frame = _frame(kind, op, data)
        for key in _rooms(data):
            try:
                await presence_hub.broadcast(key, frame)
            except Exception:  # noqa: BLE001 - a dead peer must never fail the publisher
                logger.exception("live sync fan-out failed for %s", key)

    return _handler


# Built once so subscribe_once recognises them on a second startup.
_HANDLERS = {name: _make_handler(kind, op) for name, (kind, op) in _EVENTS.items()}


def register_live_sync_subscribers() -> None:
    from app.core.events import event_bus

    for name, handler in _HANDLERS.items():
        event_bus.subscribe_once(name, handler)
