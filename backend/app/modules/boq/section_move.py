# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Drag a section or position to a new place in the tree, with its whole subtree.

``move_in_order`` is pure: it takes the bill in document order as
``(id, parent_id)`` pairs and returns the new document order for a move to
``index`` among the children of ``new_parent_id``. ``move_position`` applies it:
validates the new parent (no cycles, depth cap, same bill, locked bill), writes
``parent_id`` and renumbers ``sort_order``. Ordinals are left alone; the
renumber action does that on request.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.modules.boq.models import Position


def _subtree(ordered: Sequence[tuple[uuid.UUID, uuid.UUID | None]], root: uuid.UUID) -> list[uuid.UUID]:
    children: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for pid, parent in ordered:
        children.setdefault(parent, []).append(pid)
    out: list[uuid.UUID] = []
    stack = [root]
    seen: set[uuid.UUID] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        out.append(current)
        stack.extend(reversed(children.get(current, [])))
    return out


def move_in_order(
    ordered: Sequence[tuple[uuid.UUID, uuid.UUID | None]],
    moving_id: uuid.UUID,
    new_parent_id: uuid.UUID | None,
    index: int,
) -> list[uuid.UUID]:
    """New document order after moving ``moving_id`` (with its subtree) under ``new_parent_id`` at ``index``.

    ``index`` counts the new parent's other children; values past the end append.

    Raises:
        ValueError: the id is unknown, or the new parent is the row itself or inside its subtree.
    """
    ids = [pid for pid, _ in ordered]
    if moving_id not in ids:
        raise ValueError("unknown_position")
    block = _subtree(ordered, moving_id)
    if new_parent_id is not None and (new_parent_id in block or new_parent_id not in ids):
        raise ValueError("invalid_parent")
    block_set = set(block)
    rest = [(pid, parent) for pid, parent in ordered if pid not in block_set]
    siblings = [pid for pid, parent in rest if parent == new_parent_id]
    rest_ids = [pid for pid, _ in rest]
    index = max(0, min(index, len(siblings)))
    if index < len(siblings):
        at = rest_ids.index(siblings[index])
    elif siblings:
        at = rest_ids.index(siblings[-1]) + len(_subtree(rest, siblings[-1]))
    elif new_parent_id is None:
        at = len(rest_ids)
    else:
        at = rest_ids.index(new_parent_id) + 1
    return [*rest_ids[:at], *block, *rest_ids[at:]]


async def move_position(
    session: AsyncSession,
    boq_id: uuid.UUID,
    position_id: uuid.UUID,
    new_parent_id: uuid.UUID | None,
    index: int,
) -> list[uuid.UUID]:
    """Move one row with its subtree and persist parent and order. Returns the new order."""
    from app.modules.boq.service import BOQService

    service = BOQService(session)
    await service._ensure_boq_writable(boq_id)  # noqa: SLF001 - the BOQ lock guard
    rows = (
        await session.execute(
            select(Position.id, Position.parent_id)
            .where(Position.boq_id == boq_id)
            .order_by(Position.sort_order, Position.ordinal)
        )
    ).all()
    ordered = [(r[0], r[1]) for r in rows]
    if position_id not in {pid for pid, _ in ordered}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api_errors.position_not_found"))
    if new_parent_id is not None and new_parent_id not in {pid for pid, _ in ordered}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_parent")
    old_parent = dict(ordered)[position_id]
    if new_parent_id != old_parent:
        await service._validate_parent_id(  # noqa: SLF001 - cycle and bill checks
            boq_id=boq_id, position_id=position_id, new_parent_id=new_parent_id
        )
        await service._validate_nesting_depth(  # noqa: SLF001 - depth cap of the whole subtree
            new_parent_id=new_parent_id, moving_subtree_root=position_id
        )
    try:
        order = move_in_order(ordered, position_id, new_parent_id, index)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if new_parent_id != old_parent:
        await service.position_repo.update_fields(position_id, parent_id=new_parent_id)
    await service.position_repo.reorder(order, boq_id)
    return order
