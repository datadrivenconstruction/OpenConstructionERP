# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rate cards: draft, review, version by date, and apply to a bill.

Applying copies the tiers onto the markup line and notes the card they came
from. A bill therefore never changes when a card does, and always says which
version priced it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, NoReturn

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.i18n import t as i18n_t
from app.modules.boq.final_price import (
    MINIMUM_KEY,
    RATE_CARD_KEY,
    ROUNDING_STEP_KEY,
    Charge,
    positive_or_none,
    premium_change,
    pricing_metadata,
    round_to_step,
)
from app.modules.boq.models import BOQMarkup
from app.modules.boq.rate_card_models import CARD_DRAFT, CARD_REVIEWED, CARD_WITHDRAWN, BOQRateCard
from app.modules.boq.rate_card_schemas import RateCardApply, RateCardBody, RateCardVersionCreate, plain
from app.modules.boq.schemas import MarkupCreate, MarkupUpdate
from app.modules.boq.service import BOQService


def _refuse(code: int, key: str, **params: object) -> NoReturn:
    raise HTTPException(status_code=code, detail=i18n_t(f"boq.{key}", locale=get_locale(), **params))


def in_force(cards: Iterable[BOQRateCard], on: date) -> dict[uuid.UUID, uuid.UUID]:
    """``{family_id: card id}`` of the reviewed version to use on a day.

    The latest version that has started counts, and it alone: once it has
    ended, an older open-ended version does not come back to life.
    """
    latest: dict[uuid.UUID, BOQRateCard] = {}
    for card in cards:
        if card.status != CARD_REVIEWED or card.valid_from > on:
            continue
        held = latest.get(card.family_id)
        if held is None or (card.valid_from, card.version) > (held.valid_from, held.version):
            latest[card.family_id] = card
    return {f: c.id for f, c in latest.items() if c.valid_to is None or c.valid_to >= on}


def _values(body: RateCardBody) -> dict[str, Any]:
    return {
        **body.model_dump(exclude={"bands", "rounding_step", "minimum_amount"}),
        "bands": [{"up_to": plain(b.up_to) or None, "percentage": plain(b.percentage)} for b in body.bands],
        "rounding_step": plain(body.rounding_step),
        "minimum_amount": plain(body.minimum_amount),
    }


def provenance_of(card: BOQRateCard, on: date) -> dict[str, Any]:
    """What a bill line keeps about the card that priced it."""
    return {
        "card_id": str(card.id),
        "family_id": str(card.family_id),
        "version": card.version,
        "name": card.name,
        "issuer": card.issuer,
        "source": card.source,
        "valid_from": card.valid_from.isoformat(),
        "valid_to": card.valid_to.isoformat() if card.valid_to else None,
        "reviewed_at": card.reviewed_at.isoformat() if card.reviewed_at else None,
        "applied_for": on.isoformat(),
    }


def charge_from(card: BOQRateCard) -> Charge:
    """A card's tiers, minimum and rounding as the pricing functions read them."""
    return Charge(
        bands=tuple(
            (Decimal(str(b["up_to"])) if b.get("up_to") else None, Decimal(str(b["percentage"]))) for b in card.bands
        ),
        minimum=positive_or_none(card.minimum_amount) or Decimal("0"),
        step=positive_or_none(card.rounding_step),
    )


async def checked_pricing(session: AsyncSession, metadata: object, currency: str | None) -> dict[str, Any]:
    """Pricing metadata from a template, naming a rate card only when its rates are that card's.

    A person can edit a template, so a card named there is a claim. It is kept
    when the card exists in the bill's currency and still says the same rates.
    """
    pricing = pricing_metadata(metadata)
    stamp = pricing.pop(RATE_CARD_KEY, None)
    if not isinstance(stamp, dict):
        return pricing
    try:
        card = await session.get(BOQRateCard, uuid.UUID(str(stamp.get("card_id"))))
        applied_for = date.fromisoformat(str(stamp.get("applied_for")))
    except ValueError:
        return pricing
    if (
        card is not None
        and card.status != CARD_DRAFT
        and card.currency == (currency or "").upper()
        and pricing.get("bands") == card.bands
        and str(pricing.get(ROUNDING_STEP_KEY) or "") == card.rounding_step
        and str(pricing.get(MINIMUM_KEY) or "") == card.minimum_amount
    ):
        pricing[RATE_CARD_KEY] = provenance_of(card, applied_for)
    return pricing


class RateCardService:
    """Rate cards of the company."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_cards(self) -> list[BOQRateCard]:
        """Every version of every card, newest version of each first."""
        stmt = select(BOQRateCard).order_by(
            func.lower(BOQRateCard.name), BOQRateCard.family_id, BOQRateCard.version.desc()
        )
        return list((await self.session.execute(stmt)).scalars())

    async def get(self, card_id: uuid.UUID) -> BOQRateCard:
        """One version, or 404."""
        card = await self.session.get(BOQRateCard, card_id, populate_existing=True)
        if card is None:
            _refuse(status.HTTP_404_NOT_FOUND, "rate_card_not_found")
        return card

    async def create(self, body: RateCardBody, user_id: str) -> BOQRateCard:
        """A new card, as a draft."""
        card = BOQRateCard(family_id=uuid.uuid4(), version=1, created_by=str(user_id), **_values(body))
        self.session.add(card)
        await self.session.flush()
        return card

    async def replace_draft(self, card_id: uuid.UUID, body: RateCardBody) -> BOQRateCard:
        """Change a draft. A reviewed version is refused: bills were priced from it."""
        await self.get(card_id)
        done = await self.session.execute(
            update(BOQRateCard)
            .where(BOQRateCard.id == card_id, BOQRateCard.status == CARD_DRAFT)
            .values(**_values(body))
            .execution_options(synchronize_session=False)
        )
        if not done.rowcount:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_state")
        return await self.get(card_id)

    async def delete_draft(self, card_id: uuid.UUID) -> None:
        """Delete a draft. Reviewed versions are withdrawn instead."""
        await self.get(card_id)
        done = await self.session.execute(
            delete(BOQRateCard)
            .where(BOQRateCard.id == card_id, BOQRateCard.status == CARD_DRAFT)
            .execution_options(synchronize_session=False)
        )
        if not done.rowcount:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_state")

    async def new_version(self, card_id: uuid.UUID, body: RateCardVersionCreate, user_id: str) -> BOQRateCard:
        """Copy a version into a draft with its own validity."""
        card = await self.get(card_id)
        await self._lock_family(card.family_id)
        latest = await self.session.scalar(
            select(func.max(BOQRateCard.version)).where(BOQRateCard.family_id == card.family_id)
        )
        copied = (
            "family_id",
            "name",
            "issuer",
            "source",
            "category",
            "currency",
            "rounding_step",
            "minimum_amount",
            "notes",
        )
        draft = BOQRateCard(
            **{name: getattr(card, name) for name in copied},
            bands=[dict(band) for band in card.bands],
            version=(latest or 0) + 1,
            valid_from=body.valid_from,
            valid_to=body.valid_to,
            created_by=str(user_id),
        )
        self.session.add(draft)
        await self.session.flush()
        return draft

    async def review(self, card_id: uuid.UUID, user_id: str) -> BOQRateCard:
        """Release a draft for use. The source must be named, or nobody can check it."""
        card = await self.get(card_id)
        await self._lock_family(card.family_id)
        card = await self.get(card_id)
        if card.status != CARD_DRAFT:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_state")
        if not card.source.strip():
            _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "rate_card_source_needed")
        same_day = await self.session.scalar(
            select(BOQRateCard.version).where(
                BOQRateCard.family_id == card.family_id,
                BOQRateCard.status == CARD_REVIEWED,
                BOQRateCard.valid_from == card.valid_from,
            )
        )
        if same_day is not None:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_same_day", version=same_day)
        card.status = CARD_REVIEWED
        card.reviewed_by = str(user_id)
        card.reviewed_at = datetime.now(UTC)
        await self.session.flush()
        return card

    async def withdraw(self, card_id: uuid.UUID) -> BOQRateCard:
        """Take a reviewed version out of use. Bills priced from it keep their figures."""
        card = await self.get(card_id)
        if card.status != CARD_REVIEWED:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_state")
        card.status = CARD_WITHDRAWN
        await self.session.flush()
        return card

    async def apply(self, boq_id: uuid.UUID, body: RateCardApply) -> BOQMarkup:
        """Price a bill line from a card, keeping the card's name, version and source on it.

        Raises:
            HTTPException 409: When the card is not the version in force on the
                day, or is quoted in another currency than the bill.
        """
        card, on = await self._in_force(body.card_id, body.on_date)
        service = BOQService(self.session)
        currency, _fx = await service._resolve_project_fx(boq_id)  # noqa: SLF001 - the bill's own currency read
        # Tier limits are amounts of money, so a card is never read in another currency.
        if (currency or "").upper() != card.currency:
            _refuse(
                status.HTTP_409_CONFLICT, "rate_card_currency", card=card.currency, bill=(currency or "").upper() or "?"
            )
        metadata: dict[str, Any] = {
            "bands": [dict(band) for band in card.bands],
            ROUNDING_STEP_KEY: card.rounding_step or None,
            MINIMUM_KEY: card.minimum_amount or None,
        }
        stamp = provenance_of(card, on)
        if body.markup_id is None:
            return await service.add_markup(
                boq_id,
                MarkupCreate(
                    name=card.name,
                    markup_type="banded",
                    category=card.category,
                    apply_to=body.apply_to,
                    metadata={k: v for k, v in metadata.items() if v is not None},
                ),
                rate_card=stamp,
            )
        line = await service.markup_repo.get_by_id(body.markup_id)
        if line is None or line.boq_id != boq_id:
            _refuse(status.HTTP_404_NOT_FOUND, "rate_card_not_found")
        return await service.update_markup(
            body.markup_id,
            MarkupUpdate(markup_type="banded", apply_to=body.apply_to, metadata=metadata),
            rate_card=stamp,
        )

    async def _in_force(self, card_id: uuid.UUID, on_date: date | None) -> tuple[BOQRateCard, date]:
        """The card and the day it is read for; 409 unless it is the reviewed version of that day."""
        card = await self.get(card_id)
        on = on_date or datetime.now(UTC).date()
        family = (
            await self.session.execute(select(BOQRateCard).where(BOQRateCard.family_id == card.family_id))
        ).scalars()
        if in_force(family, on).get(card.family_id) != card.id:
            _refuse(status.HTTP_409_CONFLICT, "rate_card_not_in_force", date=on.isoformat())
        return card, on

    async def premium_change(
        self,
        card_id: uuid.UUID,
        original: Decimal,
        revised: Decimal,
        currency: str,
        money_step: Decimal,
        on_date: date | None = None,
    ) -> dict[str, Any]:
        """Premium on the bonded sum before and after a change, and the rounded difference.

        Raises:
            HTTPException 409: When the card is not in force on the day or is in another currency.
            HTTPException 422: When the change takes the bonded sum below zero.
        """
        card, on = await self._in_force(card_id, on_date)
        if card.currency != currency:
            _refuse(status.HTTP_409_CONFLICT, "premium_card_currency", card=card.currency, order=currency or "?")
        if revised < 0:
            _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "premium_sum_negative")
        before, after, change = premium_change(charge_from(card), original, revised, money_step)
        return {
            "original_premium": round_to_step(before, money_step),
            "revised_premium": round_to_step(after, money_step),
            "premium_change": change,
            "rate_card": {
                **provenance_of(card, on),
                "rounding_step": card.rounding_step or None,
                "minimum_amount": card.minimum_amount or None,
            },
        }

    async def _lock_family(self, family_id: uuid.UUID) -> None:
        """Versions of one card are numbered and released one at a time."""
        await self.session.execute(
            select(BOQRateCard.id).where(BOQRateCard.family_id == family_id).order_by(BOQRateCard.id).with_for_update()
        )
