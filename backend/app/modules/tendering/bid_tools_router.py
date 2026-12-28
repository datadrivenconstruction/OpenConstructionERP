# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tendering routes for the subcontractor price round: file return, drawing excerpts,
deadline reminders and awards by section.

Included by ``router.py``. Same guards as the neighbouring package routes: declared
permission plus project access; a sealed package keeps bid figures closed until
it is opened. Awarding is an award decision and needs ``tendering.award``.

    POST /packages/{id}/bids/import-xlsx/preview/  - check a returned bidder workbook, store nothing
    POST /packages/{id}/bids/import-xlsx/          - take its priced lines as a bid
    GET  /packages/{id}/excerpts/                  - drawing excerpts sent with the package
    PUT  /packages/{id}/excerpts/                  - replace them
    GET  /packages/{id}/reminders/                 - what a reminder run would do now
    POST /packages/{id}/reminders/send/            - send the due reminder (or a nudge with force)
    GET  /packages/{id}/section-awards/            - sections awarded and still open
    POST /packages/{id}/section-awards/            - award sections to bids, prices go to the bill with source
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.demo_mail import refuse_demo_mail
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.bid_management.legacy_adapter import LegacyTenderingRoute
from app.modules.tendering.reminders import ReminderService
from app.modules.tendering.schemas import BidResponse, PackageExcerptsSet, XlsxImportPreview
from app.modules.tendering.scope_excerpts import ExcerptService, read_excerpts
from app.modules.tendering.sealed import SealedTenderService
from app.modules.tendering.section_award import SectionAwardService
from app.modules.tendering.service import TenderingService
from app.modules.tendering.xlsx_import import MAX_XLSX_BYTES, XlsxBidImportService

router = APIRouter(route_class=LegacyTenderingRoute)


class SectionAwardPair(BaseModel):
    """One section and the bid that wins it."""

    section_id: uuid.UUID
    bid_id: uuid.UUID


class SectionAwardRequest(BaseModel):
    """Body of ``POST /packages/{id}/section-awards/``."""

    awards: list[SectionAwardPair] = Field(..., min_length=1, max_length=500)


async def _package(session: SessionDep, package_id: uuid.UUID, user_id: str) -> Any:
    package = await TenderingService(session).get_package(package_id)
    await verify_project_access(package.project_id, user_id, session)
    return package


@router.post("/packages/{package_id}/bids/import-xlsx/preview/", response_model=XlsxImportPreview)
async def preview_xlsx_bid(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    file: UploadFile = File(...),
    company_name: str = Form(default="", max_length=255),
    _perm: None = Depends(RequirePermission("tendering.bid.create")),
) -> XlsxImportPreview:
    """Match a returned bidder workbook to the package by its hidden ids. Nothing is stored."""
    await _package(session, package_id, user_id)
    content = await file.read(MAX_XLSX_BYTES + 1)
    preview, _, _ = await XlsxBidImportService(session).check(
        package_id, file.filename or "", content, company_name=company_name.strip()
    )
    return preview


@router.post("/packages/{package_id}/bids/import-xlsx/", response_model=BidResponse, status_code=201)
async def import_xlsx_bid(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    file: UploadFile = File(...),
    company_name: str = Form(..., min_length=1, max_length=255),
    contact_email: str = Form(default="", max_length=255),
    _perm: None = Depends(RequirePermission("tendering.bid.create")),
) -> BidResponse:
    """Add the priced lines of a workbook as a bid; rows that do not match are reported, not taken."""
    from app.modules.tendering.router import _bid_to_response

    await _package(session, package_id, user_id)
    content = await file.read(MAX_XLSX_BYTES + 1)
    bid = await XlsxBidImportService(session).import_bid(
        package_id,
        file.filename or "",
        content,
        company_name=company_name.strip(),
        contact_email=contact_email.strip(),
    )
    return _bid_to_response(bid)


@router.get("/packages/{package_id}/excerpts/")
async def list_excerpts(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict[str, Any]:
    """Drawing excerpts sent with the package."""
    package = await _package(session, package_id, user_id)
    items = read_excerpts(package.metadata_)
    return {"items": items, "total": len(items)}


@router.put("/packages/{package_id}/excerpts/")
async def set_excerpts(
    package_id: uuid.UUID,
    body: PackageExcerptsSet,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> dict[str, Any]:
    """Replace the excerpts; each document is attached to the package as well."""
    package = await _package(session, package_id, user_id)
    items = await ExcerptService(session).set_excerpts(package, body.items, user_id)
    await session.commit()
    return {"items": items, "total": len(items)}


@router.get("/packages/{package_id}/reminders/")
async def reminder_plan(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict[str, Any]:
    """Which stage is due and which firms have not yet answered."""
    await _package(session, package_id, user_id)
    return await ReminderService(session).plan(package_id)


@router.post("/packages/{package_id}/reminders/send/", dependencies=[Depends(refuse_demo_mail)])
async def send_reminders(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    force: bool = Query(default=False, description="Send now even when no stage is due"),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> dict[str, Any]:
    """Send the due reminder to the firms that have not answered; each stage goes once."""
    await _package(session, package_id, user_id)
    result = await ReminderService(session).send(package_id, actor_id=user_id, force=force)
    await session.commit()
    return result


@router.get("/packages/{package_id}/section-awards/")
async def section_award_status(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict[str, Any]:
    """Each top-level section with its winner, if any, and the sections still open."""
    await _package(session, package_id, user_id)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="section_awards")
    return await SectionAwardService(session).status(package_id)


@router.post("/packages/{package_id}/section-awards/")
async def award_sections(
    package_id: uuid.UUID,
    body: SectionAwardRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("tendering.award")),
) -> dict[str, Any]:
    """Award sections to bids and write each winner's unit rates to the bill, with their source."""
    await _package(session, package_id, user_id)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="section_awards")
    result = await SectionAwardService(session).award(
        package_id, [(a.section_id, a.bid_id) for a in body.awards], awarded_by=user_id
    )
    await session.commit()
    return result
