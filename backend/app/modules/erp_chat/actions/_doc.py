# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Shared by the document-chat specs that turn a measured or counted quantity into BOQ positions."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from app.modules.erp_chat.actions._boq import (
    AI_SOURCE,
    LineRow,
    bill_lines,
    get_bill,
    get_line,
    next_ordinal,
    position_state,
    position_url,
)
from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    coerce_uuid,
    same_value,
)

POSITION_TRACKED: tuple[str, ...] = ("ordinal", "description", "unit", "quantity")


def ai_metadata(ctx: ActionContext, action_id: Any, requested_by: Any, **extra: Any) -> dict[str, Any]:
    """The provenance block every position written through the chat carries."""
    return {
        "via": "ai_assistant",
        "ai_action_id": str(action_id),
        "requested_by": str(requested_by),
        "approved_by": str(ctx.user_id),
        **extra,
    }


async def default_section(ctx: ActionContext, boq_id: uuid.UUID) -> tuple[LineRow | None, list[LineRow]]:
    """The bill's last top-level section (where the editor's "Add position" puts a line) and all its lines."""
    lines = await bill_lines(ctx, boq_id)
    sections = [line for line in lines if line.is_section]
    top = [s for s in sections if s.parent_id is None] or sections
    return (max(top, key=lambda s: (s.sort_order, s.ordinal)) if top else None), lines


def assign_ordinals(section: LineRow | None, lines: list[LineRow], count: int, reserved: set[str]) -> list[str]:
    """``count`` consecutive free position numbers in ``section``."""
    taken = {line.ordinal for line in lines} | reserved
    out: list[str] = []
    for _ in range(count):
        ordinal = next_ordinal(section, taken)
        taken.add(ordinal)
        out.append(ordinal)
    return out


async def add_position(
    ctx: ActionContext,
    *,
    boq_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    ordinal: str,
    description: str,
    unit: str,
    quantity: str,
    confidence: float | None,
    metadata: dict[str, Any],
) -> Any:
    """One priced-later position through ``BOQService.add_position``, marked as an assistant line."""
    from app.modules.boq.schemas import PositionCreate
    from app.modules.boq.service import BOQService

    data = PositionCreate(
        boq_id=boq_id,
        parent_id=parent_id,
        ordinal=ordinal,
        description=description,
        unit=unit,
        quantity=float(Decimal(quantity)),
        unit_rate=Decimal("0"),
        source=AI_SOURCE,
        confidence=confidence,
        metadata=metadata,
    )
    return await BOQService(ctx.session).add_position(data)


def position_ref(position: Any, boq_id: uuid.UUID) -> dict[str, Any]:
    """The state of one written position, kept for the undo comparison."""
    state = position_state(position)
    state["id"] = str(position.id)
    state["boq_id"] = str(boq_id)
    return state


async def check_positions_unchanged(ctx: ActionContext, refs: list[dict[str, Any]]) -> list[LineRow]:
    """The positions of ``refs`` as they are now; refuses (409) when one is gone, edited or in a locked bill."""
    found: list[LineRow] = []
    for ref in refs:
        line = await get_line(ctx, coerce_uuid(ref.get("id")) or uuid.UUID(int=0))
        if line is None:
            raise ActionConflictError(code="target_missing")
        current = line.state()
        if any(not same_value(current[key], ref.get(key)) for key in POSITION_TRACKED):
            raise ActionConflictError(code="changed_since_apply")
        found.append(line)
    for boq_id in {line.boq_id for line in found}:
        bill = await get_bill(ctx, boq_id)
        if bill is not None and bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
    return found


async def delete_positions(ctx: ActionContext, lines: list[LineRow]) -> None:
    """Delete positions already checked with :func:`check_positions_unchanged`."""
    from app.modules.boq.service import BOQService

    service = BOQService(ctx.session)
    for line in lines:
        await service.delete_position(line.id, cascade=False)


async def delete_positions_if_unchanged(ctx: ActionContext, refs: list[dict[str, Any]]) -> None:
    """Undo of an add: delete every position that still holds what was applied, else refuse all.

    Nothing is deleted unless every line is intact, so an undo never leaves half of a counted set.
    """
    await delete_positions(ctx, await check_positions_unchanged(ctx, refs))


__all__ = [
    "POSITION_TRACKED",
    "add_position",
    "ai_metadata",
    "assign_ordinals",
    "check_positions_unchanged",
    "default_section",
    "delete_positions",
    "delete_positions_if_unchanged",
    "position_ref",
    "position_url",
]
