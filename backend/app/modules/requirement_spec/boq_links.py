# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""BOQ items linked to the requirements of an article (#603).

The links are the rows of the ``requirements`` module (``RequirementPositionLink`` and the older single
column ``linked_position_id``); nothing is copied here. Only item code, wording, unit and bill name are
read, never rates, quantities or totals: a specification is handed to people who must not see prices.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.requirements.models import Requirement, RequirementPositionLink

MAX_ITEMS = 50
_SECTION_UNITS = ("", "section")
_ITEM_COLUMNS = (Position.id, Position.ordinal, Position.description, Position.unit, BOQ.name)


def _item(row: Any) -> dict[str, Any]:
    position_id, ordinal, description, unit, boq_name = row
    return {
        "position_id": str(position_id),
        "ordinal": ordinal or "",
        "description": " ".join(str(description or "").split()),
        "unit": unit or "",
        "boq_name": boq_name or "",
    }


async def linked_items(
    session: AsyncSession, project_id: uuid.UUID, requirement_ids: Iterable[uuid.UUID]
) -> dict[str, list[dict[str, Any]]]:
    """The BOQ items of this project linked to each requirement, in bill order.

    ``confirmed`` is false only for a link AI proposed that nobody confirmed; such a link is shown for
    review and never printed. A requirement without links has no entry.
    """
    ids = set(requirement_ids)
    if not ids:
        return {}
    links = await session.execute(
        select(
            RequirementPositionLink.requirement_id,
            RequirementPositionLink.link_source,
            RequirementPositionLink.confirmed_by,
            *_ITEM_COLUMNS,
        )
        .join(Position, Position.id == RequirementPositionLink.position_id)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, RequirementPositionLink.requirement_id.in_(ids))
        .order_by(BOQ.name, Position.sort_order, Position.ordinal)
    )
    out: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    for requirement_id, source, confirmed_by, *row in links.all():
        item = {**_item(row), "link_source": source, "confirmed": source != "ai" or bool(confirmed_by)}
        out.setdefault(str(requirement_id), []).append(item)
        seen.add((str(requirement_id), item["position_id"]))
    # A requirement linked before the link table existed holds its item in the old column only.
    legacy = await session.execute(
        select(Requirement.id, *_ITEM_COLUMNS)
        .join(Position, Position.id == Requirement.linked_position_id)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, Requirement.id.in_(ids))
    )
    for requirement_id, *row in legacy.all():
        item = {**_item(row), "link_source": "manual", "confirmed": True}
        if (str(requirement_id), item["position_id"]) not in seen:
            out.setdefault(str(requirement_id), []).append(item)
    return out


async def item_in_project(session: AsyncSession, project_id: uuid.UUID, position_id: uuid.UUID) -> bool:
    """Whether the BOQ item exists in this project; a foreign item and a missing one answer alike."""
    stmt = (
        select(Position.id)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, Position.id == position_id)
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def search_items(session: AsyncSession, project_id: uuid.UUID, query: str) -> dict[str, Any]:
    """Items of the project's bills whose code or wording contains ``query``; section headers are left out."""
    stmt = (
        select(*_ITEM_COLUMNS)
        .join(BOQ, BOQ.id == Position.boq_id)
        .where(BOQ.project_id == project_id, func.lower(func.coalesce(Position.unit, "")).not_in(_SECTION_UNITS))
        .order_by(BOQ.name, Position.sort_order, Position.ordinal)
        .limit(MAX_ITEMS + 1)
    )
    text = query.strip()
    if text:
        stmt = stmt.where(
            or_(
                Position.ordinal.icontains(text, autoescape=True), Position.description.icontains(text, autoescape=True)
            )
        )
    rows = (await session.execute(stmt)).all()
    return {"items": [_item(r) for r in rows[:MAX_ITEMS]], "truncated": len(rows) > MAX_ITEMS}
