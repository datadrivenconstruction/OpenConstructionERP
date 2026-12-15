# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Budget lines written from an awarded package.

Each awarded bid line that names a bill position is mapped to the project cost
line (cost code) of that position and written as a budget line of one cost
type (the awarded work is subcontract by default). The rows carry the package
and position they came from, so running the action again updates them and
never adds a second row. A position that already has a budget line from
another source (the estimate) is left alone and reported, since a second line
would count the same scope twice.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cost_types import SUBCONTRACTOR, normalize_cost_type
from app.core.json_merge import merge_metadata
from app.modules.tendering.service import TenderingService

#: ``BudgetLine.metadata_["source"]`` of the rows this module writes.
BUDGET_SOURCE = "tender_award"


def _uuid(raw: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


async def create_budget_from_award(
    session: AsyncSession, package_id: uuid.UUID, *, cost_type: str = SUBCONTRACTOR
) -> dict[str, Any]:
    """Write or refresh the budget lines of an awarded package; returns what changed."""
    from app.modules.costmodel.models import BudgetLine, ControlAccount, CostLine  # noqa: PLC0415
    from app.modules.tendering.award_terms import AwardTermsService, award_figures  # noqa: PLC0415

    category = normalize_cost_type(cost_type)
    if category is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown cost type: {cost_type!r}.")

    service = TenderingService(session)
    package = await service.get_package(package_id)
    bid_id = _uuid((package.metadata_ or {}).get("awarded_bid_id"))
    if package.status not in ("awarded", "closed") or bid_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The package is not awarded yet, so there is no award to budget.")
    bid = await service.get_bid(bid_id)

    terms_service = AwardTermsService(session)
    row = await terms_service.terms_row(package_id)
    terms = terms_service.terms_in(row) if row is not None and row.bid_id == bid_id else None
    rounds = await terms_service.rounds(package_id, bid_id)
    figures = award_figures(bid, terms, terms_service.offer_round(rounds, terms.round_id if terms else None))

    raw_lines = [line for line in (bid.line_items or []) if isinstance(line, dict)]
    by_position: dict[uuid.UUID, Decimal] = {}
    unmapped: list[str] = []
    for idx, line in enumerate(raw_lines):
        position_id = _uuid(line.get("position_id"))
        if position_id is None:
            unmapped.append(str(line.get("description") or idx + 1))
            continue
        by_position[position_id] = by_position.get(position_id, Decimal("0")) + figures.line_totals[idx]

    cost_lines = {}
    if by_position:
        found = (
            (
                await session.execute(
                    select(CostLine).where(
                        CostLine.project_id == package.project_id, CostLine.boq_position_id.in_(by_position)
                    )
                )
            )
            .scalars()
            .all()
        )
        cost_lines = {c.boq_position_id: c for c in found}
    mapped = {pid: amount for pid, amount in by_position.items() if pid in cost_lines}
    unmapped += [str(pid) for pid in by_position if pid not in cost_lines]
    if not mapped:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "No awarded line maps to a cost code: the bid lines name no bill position that has a project cost line. "
            "Generate the cost lines from the bill first, or link the lines to cost codes.",
        )

    accounts = {
        a.id: a.code
        for a in (
            await session.execute(
                select(ControlAccount).where(
                    ControlAccount.id.in_({c.control_account_id for c in cost_lines.values() if c.control_account_id})
                )
            )
        ).scalars()
    }
    budget_rows = (
        (
            await session.execute(
                select(BudgetLine).where(
                    BudgetLine.project_id == package.project_id, BudgetLine.boq_position_id.in_(list(mapped))
                )
            )
        )
        .scalars()
        .all()
    )
    ours: dict[uuid.UUID, Any] = {}
    foreign: set[uuid.UUID] = set()
    for budget in budget_rows:
        meta = budget.metadata_ if isinstance(budget.metadata_, dict) else {}
        if meta.get("source") == BUDGET_SOURCE and meta.get("package_id") == str(package_id):
            ours[budget.boq_position_id] = budget
        else:
            foreign.add(budget.boq_position_id)

    created = updated = 0
    planned_total = Decimal("0")
    skipped: list[str] = []
    for position_id, amount in mapped.items():
        cost_line = cost_lines[position_id]
        if position_id in foreign and position_id not in ours:
            skipped.append(cost_line.code)
            continue
        planned_total += amount
        meta = {
            "source": BUDGET_SOURCE,
            "package_id": str(package_id),
            "bid_id": str(bid_id),
            "cost_code": cost_line.code,
            "account_code": accounts.get(cost_line.control_account_id, ""),
        }
        existing = ours.get(position_id)
        if existing is not None:
            existing.planned_amount = _money(amount)
            existing.category = category
            existing.metadata_ = merge_metadata(existing.metadata_, meta)
            updated += 1
            continue
        session.add(
            BudgetLine(
                project_id=package.project_id,
                boq_position_id=position_id,
                cost_line_id=cost_line.id,
                control_account_id=cost_line.control_account_id,
                category=category,
                description=f"{cost_line.code} - {(cost_line.description or '')[:200]}",
                planned_amount=_money(amount),
                committed_amount="0",
                actual_amount="0",
                forecast_amount=_money(amount),
                currency=bid.currency or "",
                metadata_=meta,
            )
        )
        created += 1
    await session.flush()
    return {
        "package_id": str(package_id),
        "bid_id": str(bid_id),
        "cost_type": category,
        "created": created,
        "updated": updated,
        "skipped_existing_budget": skipped,
        "unmapped_lines": unmapped,
        "planned_total": _money(planned_total),
    }
