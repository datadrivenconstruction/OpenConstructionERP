# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What other modules may read from a bill of quantities (issue #601).

A deliberately small read interface: commercial positions with their identity,
description, unit, quantity and the reference of their image, and the image
bytes. No price, cost or total leaves through here. Every function takes the
caller's JWT payload and enforces ``boq.read`` plus the project access the BOQ
router itself applies, so a consuming module adds no access of its own.

A consuming module declares ``oe_boq`` as a manifest dependency and calls these
from its own routes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq import position_images as images
from app.modules.boq.models import BOQ, Position

__all__ = ["ImageBlob", "PositionView", "list_commercial_positions", "position_image", "resolve_positions"]

ImageBlob = images.ImageBlob
MAX_BATCH = 500


@dataclass(frozen=True)
class PositionView:
    """One commercial position, without any money field.

    Attributes:
        id: Position id.
        boq_id: The BOQ (or revision) the row belongs to.
        ordinal: The row's code / ordinal.
        description: Short text.
        unit: Unit of measure.
        quantity: Quantity as the stored decimal string.
        image_document_id: Image reference of this very row; ``None`` when it has none.
    """

    id: uuid.UUID
    boq_id: uuid.UUID
    ordinal: str
    description: str
    unit: str
    quantity: str
    image_document_id: uuid.UUID | None


def _view(p: Position) -> PositionView:
    return PositionView(
        id=p.id,
        boq_id=p.boq_id,
        ordinal=p.ordinal,
        description=p.description,
        unit=p.unit,
        quantity=p.quantity,
        image_document_id=p.image_document_id,
    )


async def _authorize(session: AsyncSession, boq_id: uuid.UUID, user_id: str, payload: dict[str, Any]) -> uuid.UUID:
    """Project id of the BOQ once the caller may read it; 403/404 otherwise."""
    from app.core.permissions import permission_registry
    from app.modules.boq.router import _verify_boq_owner

    role = str(payload.get("role", ""))
    if role != "admin" and "boq.read" not in payload.get("permissions", []):
        if not permission_registry.role_has_permission(role, "boq.read"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing permission: boq.read")
    await _verify_boq_owner(session, boq_id, user_id, payload)
    project_id = (await session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
    if project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")
    return project_id


def _is_commercial(p: Position) -> bool:
    from app.modules.boq.service import _is_section

    return not _is_section(p)


async def list_commercial_positions(
    session: AsyncSession,
    boq_id: uuid.UUID,
    user_id: str,
    payload: dict[str, Any],
    *,
    limit: int = 200,
    offset: int = 0,
) -> tuple[PositionView, ...]:
    """The BOQ's commercial positions (sections left out) in bill order."""
    await _authorize(session, boq_id, user_id, payload)
    rows = (
        (
            await session.execute(
                select(Position).where(Position.boq_id == boq_id).order_by(Position.sort_order, Position.id)
            )
        )
        .scalars()
        .all()
    )
    commercial = [p for p in rows if _is_commercial(p)]
    limit = max(1, min(int(limit), MAX_BATCH))
    return tuple(_view(p) for p in commercial[max(0, offset) : max(0, offset) + limit])


async def resolve_positions(
    session: AsyncSession,
    boq_id: uuid.UUID,
    position_ids: list[uuid.UUID],
    user_id: str,
    payload: dict[str, Any],
) -> tuple[PositionView, ...]:
    """The named positions of ``boq_id`` in the order asked; ids of other BOQs or sections are left out."""
    await _authorize(session, boq_id, user_id, payload)
    ids = list(dict.fromkeys(position_ids))[:MAX_BATCH]
    if not ids:
        return ()
    rows = (
        (await session.execute(select(Position).where(Position.boq_id == boq_id, Position.id.in_(ids)))).scalars().all()
    )
    by_id = {p.id: p for p in rows if _is_commercial(p)}
    return tuple(_view(by_id[i]) for i in ids if i in by_id)


async def position_image(
    session: AsyncSession,
    boq_id: uuid.UUID,
    position_id: uuid.UUID,
    user_id: str,
    payload: dict[str, Any],
    *,
    size: Literal["thumbnail", "original"] = "thumbnail",
) -> ImageBlob | None:
    """Image of one position of ``boq_id``; ``None`` when it has none or the file is gone."""
    project_id = await _authorize(session, boq_id, user_id, payload)
    pos = (
        await session.execute(select(Position).where(Position.id == position_id, Position.boq_id == boq_id))
    ).scalar_one_or_none()
    if pos is None or pos.image_document_id is None:
        return None
    doc = await images.get_project_image_or_none(session, project_id, pos.image_document_id)
    if doc is None or not await images.may_use_image(session, doc, user_id):
        return None
    return images.read_blob(doc, thumb=size == "thumbnail")
