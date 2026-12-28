# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a change order adds to, or takes off, the bond premium.

The estimate reads the company's reviewed rate card on the bonded sum before and
after the change and keeps the difference. It is a proposal: no bond, no register
entry and no bill changes. What the surety charged is a second figure, typed by a
person and never derived from the first.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import HTTPException, status
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.currency_registry import money_quantum
from app.core.decimal_types import Decimal18_4
from app.core.i18n import get_locale
from app.core.i18n import t as i18n_t
from app.core.tenant_currency import project_currency
from app.modules.boq.rate_card_service import RateCardService, in_force
from app.modules.changeorders.models import ChangeOrder

Money = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json")]


class BondPremiumRequest(BaseModel):
    """The rate card and the bonded sum before the change."""

    card_id: uuid.UUID
    original_sum: Decimal18_4 = Field(ge=0)
    guarantee_id: uuid.UUID | None = None
    on_date: date | None = None


class BondPremiumActual(BaseModel):
    """What the surety charged for the change, a credit being negative; null when not known yet."""

    amount: Decimal18_4 | None


class BondPremiumEstimate(BaseModel):
    """The premium difference and everything it was worked out from."""

    currency: str
    original_sum: Money
    change: Money
    revised_sum: Money
    original_premium: Money
    revised_premium: Money
    premium_change: Money
    guarantee_id: str | None = None
    guarantee_reference: str | None = None
    rate_card: dict[str, Any]
    saved_at: datetime | None = None


class BondedInstrument(BaseModel):
    guarantee_id: uuid.UUID
    reference: str
    guarantee_type: str
    amount: Money


class BondCard(BaseModel):
    id: uuid.UUID
    name: str
    issuer: str
    version: int


class BondPremiumView(BaseModel):
    """What a preview can start from, and what has been recorded."""

    currency: str
    change: Money
    instruments: list[BondedInstrument]
    cards: list[BondCard]
    estimate: BondPremiumEstimate | None = None
    #: The change amount is no longer the one the recorded estimate was made for.
    estimate_outdated: bool = False
    actual: Money | None = None


def change_amount(order: ChangeOrder) -> Decimal:
    """The amount approved, or the one proposed while nothing is approved."""
    return order.cost_impact if order.approved_amount is None else order.approved_amount


async def _currency(session: AsyncSession, order: ChangeOrder) -> str:
    return (order.currency or "").strip().upper() or await project_currency(session, order.project_id) or ""


async def _instruments(session: AsyncSession, order: ChangeOrder, currency: str) -> list[BondedInstrument]:
    """Payment and performance bonds the company gave on this project, still in play."""
    try:
        from app.modules.guarantees.logic import CLOSED_STATUSES, PREMIUM_TYPES  # noqa: PLC0415
        from app.modules.guarantees.models import Guarantee  # noqa: PLC0415
    except ImportError:  # pragma: no cover - guarantees module absent
        return []
    stmt = (
        select(Guarantee)
        .where(
            Guarantee.project_id == order.project_id,
            Guarantee.direction == "given",
            Guarantee.currency == currency,
            Guarantee.guarantee_type.in_(PREMIUM_TYPES),
            Guarantee.status.not_in(CLOSED_STATUSES),
        )
        .order_by(Guarantee.reference)
    )
    return [
        BondedInstrument(
            guarantee_id=g.id, reference=g.reference, guarantee_type=g.guarantee_type, amount=g.original_amount
        )
        for g in (await session.execute(stmt)).scalars()
    ]


async def view(session: AsyncSession, order: ChangeOrder) -> BondPremiumView:
    """The cards in force today, the bonds of the project and the recorded figures."""
    currency = await _currency(session, order)
    cards = await RateCardService(session).list_cards()
    current = set(in_force(cards, datetime.now(UTC).date()).values())
    change = change_amount(order)
    estimate = BondPremiumEstimate(**order.bond_premium_estimate) if order.bond_premium_estimate else None
    return BondPremiumView(
        currency=currency,
        change=change,
        instruments=await _instruments(session, order, currency),
        cards=[
            BondCard(id=c.id, name=c.name, issuer=c.issuer, version=c.version)
            for c in cards
            if c.id in current and c.category == "bond" and c.currency == currency
        ],
        estimate=estimate,
        estimate_outdated=estimate is not None and (estimate.change != change or estimate.currency != currency),
        actual=order.bond_premium_actual,
    )


async def preview(session: AsyncSession, order: ChangeOrder, body: BondPremiumRequest) -> BondPremiumEstimate:
    """The premium difference for the change; writes nothing."""
    currency = await _currency(session, order)
    instrument = None
    if body.guarantee_id is not None:
        found = [i for i in await _instruments(session, order, currency) if i.guarantee_id == body.guarantee_id]
        if not found:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail=i18n_t("boq.premium_bond_not_found", locale=get_locale())
            )
        instrument = found[0]
    change = change_amount(order)
    figures = await RateCardService(session).premium_change(
        body.card_id, body.original_sum, body.original_sum + change, currency, money_quantum(currency), body.on_date
    )
    return BondPremiumEstimate(
        currency=currency,
        original_sum=body.original_sum,
        change=change,
        revised_sum=body.original_sum + change,
        guarantee_id=str(instrument.guarantee_id) if instrument else None,
        guarantee_reference=instrument.reference if instrument else None,
        **figures,
    )


async def save_estimate(session: AsyncSession, order: ChangeOrder, body: BondPremiumRequest) -> BondPremiumView:
    """Keep the estimate on the order, worked out again here rather than taken from the caller."""
    estimate = await preview(session, order, body)
    estimate.saved_at = datetime.now(UTC)
    order.bond_premium_estimate = estimate.model_dump(mode="json")
    await session.flush()
    return await view(session, order)


async def clear_estimate(session: AsyncSession, order: ChangeOrder) -> BondPremiumView:
    order.bond_premium_estimate = None
    await session.flush()
    return await view(session, order)


async def save_actual(session: AsyncSession, order: ChangeOrder, body: BondPremiumActual) -> BondPremiumView:
    """Record what the surety charged; the estimate stays as it was."""
    amount = body.amount
    if amount is not None:
        amount = amount.quantize(money_quantum(await _currency(session, order)), rounding="ROUND_HALF_UP")
    order.bond_premium_actual = amount
    await session.flush()
    return await view(session, order)
