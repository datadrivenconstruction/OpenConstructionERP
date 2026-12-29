# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Builders for the small hand-checked bills the total tests share."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.projects.models import Project


async def make_project(session: AsyncSession, currency: str = "EUR", **rates: str) -> uuid.UUID:
    """A project in ``currency`` with an FX table given as ``USD="0.90"``."""
    project = Project(
        name=f"Totals {uuid.uuid4().hex[:6]}",
        currency=currency,
        owner_id=uuid.uuid4(),
        fx_rates=[{"code": code, "rate": rate} for code, rate in rates.items()],
    )
    session.add(project)
    await session.flush()
    return project.id


async def make_boq(session: AsyncSession, project_id: uuid.UUID, name: str = "Bill", **fields: Any) -> uuid.UUID:
    boq = BOQ(project_id=project_id, name=name, status="draft", metadata_={}, **fields)
    session.add(boq)
    await session.flush()
    return boq.id


async def add_line(
    session: AsyncSession,
    boq_id: uuid.UUID,
    ordinal: str,
    quantity: str = "0",
    unit_rate: str = "0",
    *,
    unit: str = "m3",
    currency: str = "",
    total: str | None = None,
    **fields: Any,
) -> uuid.UUID:
    """One stored row; ``total`` defaults to quantity x rate."""
    metadata = dict(fields.pop("metadata", {}) or {})
    if currency:
        metadata["currency"] = currency
    if total is None:
        total = str(Decimal(quantity) * Decimal(unit_rate))
    row = Position(
        boq_id=boq_id,
        ordinal=ordinal,
        description=fields.pop("description", f"Line {ordinal}"),
        unit=unit,
        quantity=quantity,
        unit_rate=unit_rate,
        total=total,
        metadata_=metadata,
        sort_order=fields.pop("sort_order", int(ordinal.replace(".", "") or 0)),
        **fields,
    )
    session.add(row)
    await session.flush()
    return row.id


async def add_markup(session: AsyncSession, boq_id: uuid.UUID, name: str, percentage: str = "0", **fields: Any) -> Any:
    markup = BOQMarkup(
        boq_id=boq_id,
        name=name,
        markup_type=fields.pop("markup_type", "percentage"),
        category=fields.pop("category", "overhead"),
        percentage=percentage,
        apply_to=fields.pop("apply_to", "direct_cost"),
        sort_order=fields.pop("sort_order", 0),
        is_active=fields.pop("is_active", True),
        metadata_=fields.pop("metadata", {}),
        **fields,
    )
    session.add(markup)
    await session.flush()
    return markup


async def mixed_bill(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    """``(project, bill)`` in EUR with USD at 0.90, a section markup and a line without total.

    Direct cost 1,000 + 1,000 USD x 0.90 + 2 x 50 USD x 0.90 = 1,990.00.
    Overhead 10 % of 1,990 = 199.00, section surcharge 5 % of 1,000 = 50.00.
    Grand total 2,239.00.
    """
    project_id = await make_project(session, USD="0.90")
    boq_id = await make_boq(session, project_id, "Main")
    section = await add_line(session, boq_id, "1", unit="section", description="Structure")
    await add_line(session, boq_id, "1.1", "10", "100", parent_id=section)
    await add_line(session, boq_id, "2", "10", "100", currency="USD", sort_order=20)
    await add_line(
        session,
        boq_id,
        "3",
        "2",
        "45",
        sort_order=30,
        metadata={
            "resources": [{"name": "Pump", "type": "machinery", "quantity": 1, "unit_rate": 50, "currency": "USD"}]
        },
    )
    await add_line(session, boq_id, "4", "1", "5000", sort_order=40, metadata={"gaeb_provis": "WithoutTotal"})
    await add_markup(session, boq_id, "Overhead", "10", sort_order=1)
    await add_markup(session, boq_id, "Structure surcharge", "5", sort_order=2, scope_position_id=section)
    return project_id, boq_id
