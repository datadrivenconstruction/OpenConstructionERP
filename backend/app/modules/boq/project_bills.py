# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which bills make up a project's estimate.

The one answer for every screen that shows a project total:

* a chain of formal revisions (R0, R1, ...) is one estimate: its latest approved
  revision counts, or its latest live revision while none is approved;
* bills that are not revisions of each other are separate scopes and all count;
* an archived bill, an estimate branch, a what-if scenario and a bill raised for
  a variation request are not part of the project's estimate;
* a bill typed ``budget`` restates the other bills: once approved it stands in
  for them, until one of them is approved itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ
from app.modules.boq.revisions import is_alternative, stored_number, stored_root

#: ``estimate_type`` of a bill that restates the scope of the project's other bills.
BUDGET_ESTIMATE_TYPE = "budget"

_COLUMNS = (
    BOQ.id,
    BOQ.project_id,
    BOQ.status,
    BOQ.approved_at,
    BOQ.created_at,
    BOQ.estimate_type,
    BOQ.parent_estimate_id,
    BOQ.branch_of_id,
    BOQ.variation_request_id,
    BOQ.metadata_,
)


def _lineage_root(row: Any, by_id: dict[uuid.UUID, Any]) -> uuid.UUID | None:
    """The first bill of the row's revision chain; None when the chain starts from an alternative."""
    node = row
    seen: set[uuid.UUID] = set()
    while node.id not in seen:
        if is_alternative(node.branch_of_id, node.metadata_):
            return None
        seen.add(node.id)
        parent = by_id.get(node.parent_estimate_id)
        if parent is None:
            # The bill this one was raised from is gone; the stored root still ties the chain together.
            return stored_root(node.metadata_) or node.id
        node = parent
    return min(seen)


def _issue_order(row: Any) -> tuple[str, int]:
    number = stored_number(row.metadata_)
    return str(row.created_at or ""), -1 if number is None else number


def select_governing_bills(rows: Iterable[Any]) -> list[uuid.UUID]:
    """Ids of the bills that make up each project's estimate, from rows carrying ``_COLUMNS``."""
    by_project: dict[uuid.UUID, dict[uuid.UUID, Any]] = {}
    for row in rows:
        by_project.setdefault(row.project_id, {})[row.id] = row

    chosen: list[uuid.UUID] = []
    for by_id in by_project.values():
        lineages: dict[uuid.UUID, list[Any]] = {}
        for row in by_id.values():
            if row.status == "archived" or row.variation_request_id is not None:
                continue
            root = _lineage_root(row, by_id)
            if root is not None:
                lineages.setdefault(root, []).append(row)

        current: list[Any] = []
        for members in lineages.values():
            approved = [r for r in members if r.status == "final"]
            if approved:
                current.append(max(approved, key=lambda r: (str(r.approved_at or ""), *_issue_order(r))))
            else:
                current.append(max(members, key=_issue_order))

        budgets = [r for r in current if r.estimate_type == BUDGET_ESTIMATE_TYPE]
        scopes = [r for r in current if r.estimate_type != BUDGET_ESTIMATE_TYPE]
        if budgets and scopes:
            budget_stands_in = any(r.status == "final" for r in budgets) and all(r.status != "final" for r in scopes)
            current = [r for r in budgets if r.status == "final"] if budget_stands_in else scopes
        chosen.extend(r.id for r in current)
    return chosen


async def governing_boq_ids(session: AsyncSession, project_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Ids of the bills whose totals add up to the estimates of ``project_ids``."""
    if not project_ids:
        return []
    rows = (await session.execute(select(*_COLUMNS).where(BOQ.project_id.in_(project_ids)))).all()
    return select_governing_bills(rows)
