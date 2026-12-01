# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Event subscribers: the document controller reviews what reaches the CDE.

Thin wrappers only: each opens its own session after the publisher committed,
calls :func:`document_controller.review_container`, commits and never raises.
The kill switch, the agent's enabled flag and de-duplication live in that
function, so a disabled agent costs one settings read and nothing else.

Consumed:
    cde.container.promoted   - a container moved to shared or published.
    cde.revision.published   - a new revision landed on a published container.
    PACKAGE_COMPLETENESS_EVENTS - a sheet set or package changed completeness
                               (published by design management; the name is
                               a constant so integration can align it).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)

PACKAGE_COMPLETENESS_EVENTS = (
    "design_management.sheet_set.completeness_changed",
    "design_management.package.completeness_changed",
)

_TRIGGERS = {
    "cde.container.promoted": "event:cde_promoted",
    "cde.revision.published": "event:cde_revision",
    **dict.fromkeys(PACKAGE_COMPLETENESS_EVENTS, "event:package_completeness"),
}


def _uuid(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except (TypeError, ValueError):
        return None


async def handle(event_name: str, data: dict[str, Any], session_factory: Any = None) -> int:
    """Run the document controller for one event; return the number of drafts created."""
    from app.modules.project_skills.document_controller import review_container

    project_id = _uuid(data.get("project_id"))
    if project_id is None:
        return 0
    if event_name == "cde.container.promoted" and data.get("to_state") not in ("shared", "published"):
        return 0
    if session_factory is None:
        from app.database import async_session_factory as session_factory
    async with session_factory() as session:
        _, drafts = await review_container(
            session,
            project_id=project_id,
            container_id=_uuid(data.get("container_id")),
            revision_id=str(data["revision_id"]) if data.get("revision_id") else None,
            package_id=str(data["package_id"]) if data.get("package_id") else None,
            user_id=_uuid(data.get("user_id") or data.get("promoted_by")),
            trigger=_TRIGGERS.get(event_name, "event"),
        )
        await session.commit()
    return len(drafts)


def _make_handler(event_name: str) -> Any:
    async def _handler(event: Event) -> None:
        try:
            await handle(event_name, event.data or {})
        except Exception:  # noqa: BLE001 - a bus handler never raises out
            logger.exception("Document controller failed on %s", event_name)

    _handler.__qualname__ = f"project_skills.on_{event_name.replace('.', '_')}"
    return _handler


for _name in _TRIGGERS:
    event_bus.subscribe_once(_name, _make_handler(_name))
