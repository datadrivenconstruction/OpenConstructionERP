# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Proposal e-signature, contract value and hand-over routes (mounted under ``/api/v1/offers``)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.offers.lifecycle import LifecycleService
from app.modules.offers.schemas import OfferResponse
from app.modules.offers.service import OfferService

router = APIRouter(tags=["offers"])

_READ = Depends(RequirePermission("boq.read"))
_WRITE = Depends(RequirePermission("boq.update"))


class ScopesIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    scopes: dict[str, str] = Field(default_factory=dict, description="Section ordinal to scope text.")


class SignRequestIn(BaseModel):
    client_user_id: str | None = Field(default=None, max_length=36)


class SignRequestOut(BaseModel):
    session_id: uuid.UUID
    status: str
    link: str


class AcceptSignedIn(BaseModel):
    create_contract: bool = False


class ContractValueOut(BaseModel):
    offer_id: uuid.UUID
    currency: str
    baseline: str
    approved_changes: str
    contract_value: str
    pending_changes: str
    change_orders: list[dict[str, Any]]
    skipped_currency_mismatch: list[str]
    baseline_at: str | None = None


class HandoverOut(BaseModel):
    at: str
    already: bool
    schedule_id: str | None = None
    activities: int
    progress_entries: int
    tasks: int
    bcf_topic_id: str | None = None
    skipped: list[str]


async def _guard_offer(session: SessionDep, user_id: str, offer_id: uuid.UUID) -> LifecycleService:
    offer = await OfferService(session).get(offer_id)
    await verify_project_access(offer.project_id, user_id, session)
    return LifecycleService(session)


@router.put("/{offer_id}/section-scopes", response_model=OfferResponse, dependencies=[_WRITE])
async def set_section_scopes(offer_id: uuid.UUID, data: ScopesIn, session: SessionDep, user_id: CurrentUserId):
    service = await _guard_offer(session, user_id, offer_id)
    offer = await service.set_section_scopes(offer_id, data.scopes)
    return await service.offers.response(offer)


@router.post("/{offer_id}/esign", response_model=SignRequestOut, dependencies=[_WRITE])
async def request_offer_signature(
    offer_id: uuid.UUID, data: SignRequestIn, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    service = await _guard_offer(session, user_id, offer_id)
    return await service.request_offer_signature(offer_id, user_id, data.client_user_id)


@router.post("/{offer_id}/accept-signed", response_model=OfferResponse, dependencies=[_WRITE])
async def accept_signed(offer_id: uuid.UUID, data: AcceptSignedIn, session: SessionDep, user_id: CurrentUserId):
    service = await _guard_offer(session, user_id, offer_id)
    offer, _contract_id, _milestones = await service.accept_signed(offer_id, user_id, data.create_contract)
    return await service.offers.response(offer)


@router.post("/{offer_id}/handover", response_model=HandoverOut, dependencies=[_WRITE])
async def handover(offer_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    service = await _guard_offer(session, user_id, offer_id)
    return await service.handover(offer_id, user_id)


@router.get("/projects/{project_id}/contract-value", response_model=ContractValueOut, dependencies=[_READ])
async def contract_value(project_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return await LifecycleService(session).contract_value(project_id)


@router.post("/change-orders/{order_id}/esign", response_model=SignRequestOut, dependencies=[_WRITE])
async def request_change_order_signature(
    order_id: uuid.UUID, data: SignRequestIn, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    from app.modules.changeorders.service import ChangeOrderService

    order = await ChangeOrderService(session).get_order(order_id)
    await verify_project_access(order.project_id, user_id, session)
    return await LifecycleService(session).request_change_order_signature(order_id, user_id, data.client_user_id)
