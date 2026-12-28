# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Routes for company rate cards, included into the BOQ router (``/api/v1/boq``).

GET    /rate-cards/                          - every card, with the version in force on a day
POST   /rate-cards/                          - new card (draft)
PUT    /rate-cards/{card_id}                 - change a draft
DELETE /rate-cards/{card_id}                 - delete a draft
POST   /rate-cards/{card_id}/versions/       - new version as a draft
POST   /rate-cards/{card_id}/review/         - release a draft for use
POST   /rate-cards/{card_id}/withdraw/       - take a version out of use
POST   /boqs/{boq_id}/markups/from-rate-card/ - price a bill line from a card
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Query, status

from app.core.permissions import permission_registry
from app.dependencies import CurrentUserId, CurrentUserPayload, RequirePermission, SessionDep
from app.modules.boq.rate_card_models import BOQRateCard
from app.modules.boq.rate_card_schemas import (
    RateCardApply,
    RateCardBody,
    RateCardList,
    RateCardResponse,
    RateCardVersionCreate,
)
from app.modules.boq.rate_card_service import RateCardService, in_force
from app.modules.boq.schemas import MarkupResponse

rate_card_router = APIRouter(tags=["boq"])

EDIT_PERMISSION = "boq.rate_card_edit"
REVIEW_PERMISSION = "boq.rate_card_review"


def _may(payload: dict, permission: str) -> bool:
    return permission in (payload.get("permissions") or []) or permission_registry.role_has_permission(
        payload.get("role", ""), permission
    )


def _out(card: BOQRateCard, current: bool = False) -> RateCardResponse:
    return RateCardResponse.model_validate(card).model_copy(update={"in_force": current})


@rate_card_router.get(
    "/rate-cards/",
    response_model=RateCardList,
    summary="List rate cards",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_rate_cards(
    payload: CurrentUserPayload, session: SessionDep, on_date: date | None = Query(default=None)
) -> RateCardList:
    """Every version of every card; ``in_force`` marks the one to use on ``on_date``."""
    cards = await RateCardService(session).list_cards()
    current = set(in_force(cards, on_date or datetime.now(UTC).date()).values())
    return RateCardList(
        items=[_out(card, card.id in current) for card in cards],
        can_edit=_may(payload, EDIT_PERMISSION),
        can_review=_may(payload, REVIEW_PERMISSION),
    )


@rate_card_router.post(
    "/rate-cards/",
    response_model=RateCardResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a rate card",
    dependencies=[Depends(RequirePermission(EDIT_PERMISSION))],
)
async def create_rate_card(body: RateCardBody, user_id: CurrentUserId, session: SessionDep) -> RateCardResponse:
    """A new card starts as a draft and cannot price a bill until it is reviewed."""
    return _out(await RateCardService(session).create(body, user_id))


@rate_card_router.put(
    "/rate-cards/{card_id}",
    response_model=RateCardResponse,
    summary="Change a draft rate card",
    dependencies=[Depends(RequirePermission(EDIT_PERMISSION))],
)
async def update_rate_card(card_id: uuid.UUID, body: RateCardBody, session: SessionDep) -> RateCardResponse:
    """Only a draft can change; a reviewed version gets a successor instead."""
    return _out(await RateCardService(session).replace_draft(card_id, body))


@rate_card_router.delete(
    "/rate-cards/{card_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a draft rate card",
    dependencies=[Depends(RequirePermission(EDIT_PERMISSION))],
)
async def delete_rate_card(card_id: uuid.UUID, session: SessionDep) -> None:
    """Only a draft can be deleted."""
    await RateCardService(session).delete_draft(card_id)


@rate_card_router.post(
    "/rate-cards/{card_id}/versions/",
    response_model=RateCardResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a new version of a rate card",
    dependencies=[Depends(RequirePermission(EDIT_PERMISSION))],
)
async def create_rate_card_version(
    card_id: uuid.UUID, body: RateCardVersionCreate, user_id: CurrentUserId, session: SessionDep
) -> RateCardResponse:
    """Copies the rates into a draft with its own validity."""
    return _out(await RateCardService(session).new_version(card_id, body, user_id))


@rate_card_router.post(
    "/rate-cards/{card_id}/review/",
    response_model=RateCardResponse,
    summary="Review a rate card",
    dependencies=[Depends(RequirePermission(REVIEW_PERMISSION))],
)
async def review_rate_card(card_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> RateCardResponse:
    """Release a draft for use on bills."""
    return _out(await RateCardService(session).review(card_id, user_id))


@rate_card_router.post(
    "/rate-cards/{card_id}/withdraw/",
    response_model=RateCardResponse,
    summary="Withdraw a rate card",
    dependencies=[Depends(RequirePermission(REVIEW_PERMISSION))],
)
async def withdraw_rate_card(card_id: uuid.UUID, session: SessionDep) -> RateCardResponse:
    """Take a version out of use; bills priced from it keep their figures."""
    return _out(await RateCardService(session).withdraw(card_id))


@rate_card_router.post(
    "/boqs/{boq_id}/markups/from-rate-card/",
    response_model=MarkupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Price a markup line from a rate card",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_rate_card(
    boq_id: uuid.UUID, body: RateCardApply, user_id: CurrentUserId, payload: CurrentUserPayload, session: SessionDep
) -> MarkupResponse:
    """Copy the tiers of a reviewed card onto the bill, with the card named on the line."""
    from app.modules.boq.router import _markup_to_response, _verify_boq_owner

    await _verify_boq_owner(session, boq_id, user_id, payload)
    return _markup_to_response(await RateCardService(session).apply(boq_id, body))
