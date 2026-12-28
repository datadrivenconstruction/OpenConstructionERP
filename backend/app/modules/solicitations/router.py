# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations API, mounted at /api/v1/solicitations.

Company-level: solicitations, surety programs and bid bonds exist before any project, so access is by
permission. Once a solicitation is filed under a project, it and its bonds, offers and estimates are open
only to people who can open that project.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile

from app.core.content_disposition import attachment_disposition
from app.core.upload_limits import read_upload_limited
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.solicitations import logic
from app.modules.solicitations.schemas import (
    AwardOut,
    AwardSet,
    BidDecisionSet,
    BondCreate,
    BondOut,
    BondPremiumLine,
    BondUpdate,
    ChecklistPage,
    ConfirmRelease,
    DocumentCreate,
    DocumentKind,
    DocumentOut,
    EstimateCreate,
    EstimateLineCreate,
    EstimateLineOut,
    EstimateLineUpdate,
    EstimateOut,
    EstimateUpdate,
    EventOut,
    ExtendBond,
    LinkAward,
    OfferCreate,
    OfferLineCreate,
    OfferLineOut,
    OfferLineUpdate,
    OfferOut,
    OfferUpdate,
    OurResultSet,
    OutcomeLinkSet,
    Page,
    PriceKind,
    PriceSheetOut,
    ProgramCreate,
    ProgramOut,
    ProgramUpdate,
    PromoteRequest,
    RequirementCreate,
    RequirementOut,
    RequirementUpdate,
    SolicitationCreate,
    SolicitationOut,
    SolicitationUpdate,
    paginate,
)
from app.modules.solicitations.service import SolicitationsService, _problem


async def _filed_project_access(request: Request, session: SessionDep, user_id: CurrentUserId) -> None:
    await SolicitationsService(session).check_access(dict(request.path_params), user_id)


# On the router, so a route added later is covered as well.
router = APIRouter(tags=["solicitations"], dependencies=[Depends(_filed_project_access)])

_READ = Depends(RequirePermission("solicitations.read"))
_CREATE = Depends(RequirePermission("solicitations.create"))
_UPDATE = Depends(RequirePermission("solicitations.update"))
_DELETE = Depends(RequirePermission("solicitations.delete"))
_AWARD = Depends(RequirePermission("solicitations.award"))
_APPROVE = Depends(RequirePermission("solicitations.estimate.approve"))
_LEDGER = Depends(RequirePermission("win_loss.update"))
_RELEASE = Depends(RequirePermission("solicitations.bond.release"))


def _svc(session: SessionDep) -> SolicitationsService:
    return SolicitationsService(session)


Svc = Depends(_svc)


@router.get("/capacity/", dependencies=[_READ])
async def capacity(
    user_id: CurrentUserId,
    as_of: date | None = None,
    stale_after_days: int = Query(default=90, ge=1, le=3650),
    svc: SolicitationsService = Svc,
) -> dict[str, Any]:
    return await svc.capacity(as_of, stale_after_days, await svc.hidden_from(user_id))


@router.get("/surety-programs/", response_model=Page[ProgramOut], dependencies=[_READ])
async def list_programs(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_programs(), offset, limit)


@router.post("/surety-programs/", response_model=ProgramOut, status_code=201, dependencies=[_CREATE])
async def create_program(data: ProgramCreate, svc: SolicitationsService = Svc):
    return await svc.create_program(data)


@router.patch("/surety-programs/{program_id}/", response_model=ProgramOut, dependencies=[_UPDATE])
async def update_program(program_id: uuid.UUID, data: ProgramUpdate, svc: SolicitationsService = Svc):
    return await svc.update_program(program_id, data)


@router.get("/bonds/", response_model=Page[BondOut], dependencies=[_READ])
async def list_bonds(
    user_id: CurrentUserId,
    solicitation_id: uuid.UUID | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    hidden = await svc.hidden_from(user_id)
    rows = [await svc.bond_out(b) for b in await svc.list_bonds(solicitation_id) if b.solicitation_id not in hidden]
    return paginate(rows, offset, limit)


@router.post("/bonds/", response_model=BondOut, status_code=201, dependencies=[_CREATE])
async def create_bond(data: BondCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    await svc.check_access({"solicitation_id": data.solicitation_id}, user_id)
    return await svc.bond_out(await svc.create_bond(data, user_id))


@router.get("/bonds/{bond_id}/", response_model=BondOut, dependencies=[_READ])
async def get_bond(bond_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.get_bond(bond_id))


@router.patch("/bonds/{bond_id}/", response_model=BondOut, dependencies=[_UPDATE])
async def update_bond(bond_id: uuid.UUID, data: BondUpdate, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.update_bond(bond_id, data))


@router.post("/bonds/{bond_id}/extend/", response_model=BondOut, dependencies=[_UPDATE])
async def extend_bond(bond_id: uuid.UUID, data: ExtendBond, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.extend_bond(bond_id, data, user_id))


@router.post("/bonds/{bond_id}/request-release/", response_model=BondOut, dependencies=[_UPDATE])
async def request_release(bond_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.request_release(bond_id))


@router.post("/bonds/{bond_id}/confirm-release/", response_model=BondOut, dependencies=[_RELEASE])
async def confirm_release(bond_id: uuid.UUID, data: ConfirmRelease, svc: SolicitationsService = Svc):
    return await svc.bond_out(await svc.confirm_release(bond_id, data.on))


@router.post("/bonds/{bond_id}/link-award/", response_model=BondOut, dependencies=[_UPDATE])
async def link_award(
    bond_id: uuid.UUID, data: LinkAward, session: SessionDep, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    # The award guarantees belong to projects, and linking one files the solicitation under it.
    for project_id in await svc.guarantee_projects(data.guarantee_ids):
        await verify_project_access(project_id, user_id, session)
    return await svc.bond_out(await svc.link_award(bond_id, data.guarantee_ids))


@router.get("/bonds/{bond_id}/estimating-cost/", dependencies=[_READ])
async def estimating_cost(bond_id: uuid.UUID, svc: SolicitationsService = Svc) -> dict[str, Any]:
    return await svc.estimating_cost(bond_id)


@router.get("/rate-benchmarks/", dependencies=[_READ])
async def rate_benchmarks(
    user_id: CurrentUserId,
    description: str = Query(min_length=1, max_length=500),
    unit: str = Query(min_length=1, max_length=20),
    currency: str = Query(min_length=3, max_length=3),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
) -> dict[str, Any]:
    """Verified, comparable prices from earlier offers, with their source; benchmarks, not quotes."""
    hidden = await svc.hidden_from(user_id)
    return paginate(await svc.rate_benchmarks(description, unit, currency, hidden), offset, limit)


@router.patch("/offers/{offer_id}/", response_model=OfferOut, dependencies=[_UPDATE])
async def update_offer(offer_id: uuid.UUID, data: OfferUpdate, svc: SolicitationsService = Svc):
    return await svc.update_offer(offer_id, data)


@router.get("/offers/{offer_id}/lines/", response_model=Page[OfferLineOut], dependencies=[_READ])
async def list_lines(
    offer_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=5000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_lines(offer_id), offset, limit)


@router.post("/offers/{offer_id}/lines/", response_model=list[OfferLineOut], status_code=201, dependencies=[_CREATE])
async def add_lines(offer_id: uuid.UUID, data: list[OfferLineCreate], svc: SolicitationsService = Svc):
    return await svc.add_lines(offer_id, data)


@router.post("/offers/{offer_id}/lines/import/", response_model=PriceSheetOut, dependencies=[_CREATE])
async def import_lines(
    offer_id: uuid.UUID,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    price_kind: PriceKind = Form(default="submitted"),
    apply: bool = Form(default=False),
    svc: SolicitationsService = Svc,
):
    """Read an offer's priced spreadsheet. Nothing is stored until ``apply`` is sent."""
    content = await read_upload_limited(file, "estimate")
    return await svc.import_lines(
        offer_id, file.filename or "", content, price_kind=price_kind, apply=apply, user_id=user_id
    )


@router.patch("/offer-lines/{offer_line_id}/", response_model=OfferLineOut, dependencies=[_UPDATE])
async def update_line(offer_line_id: uuid.UUID, data: OfferLineUpdate, svc: SolicitationsService = Svc):
    return await svc.update_line(offer_line_id, data)


@router.delete("/offer-lines/{offer_line_id}/", status_code=204, dependencies=[_DELETE])
async def delete_line(offer_line_id: uuid.UUID, svc: SolicitationsService = Svc) -> None:
    await svc.delete_line(offer_line_id)


@router.get("/documents/{document_id}/file/", dependencies=[_READ])
async def download_document(document_id: uuid.UUID, svc: SolicitationsService = Svc) -> Response:
    row, content = await svc.read_document(document_id)
    return Response(
        content,
        media_type=row.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": attachment_disposition(row.file_name),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/documents/{document_id}/", status_code=204, dependencies=[_DELETE])
async def delete_document(document_id: uuid.UUID, svc: SolicitationsService = Svc) -> None:
    await svc.delete_document(document_id)


async def _estimate_out(svc: SolicitationsService, estimate) -> EstimateOut:
    out = EstimateOut.model_validate(estimate)
    out.totals = (await svc.estimate_view(estimate))["totals"]
    return out


@router.get("/estimates/{estimate_id}/", dependencies=[_READ])
async def get_estimate(estimate_id: uuid.UUID, svc: SolicitationsService = Svc) -> dict[str, Any]:
    view = await svc.estimate_view(await svc._estimate(estimate_id))
    lines = []
    for line in view["lines"]:
        item = EstimateLineOut.model_validate(line)
        item.computed_amount = logic.line_amount(line.quantity, line.unit_cost, line.amount, view["estimate"].currency)
        lines.append(item)
    return {"estimate": EstimateOut.model_validate(view["estimate"]), "lines": lines, "totals": view["totals"]}


@router.patch("/estimates/{estimate_id}/", response_model=EstimateOut, dependencies=[_UPDATE])
async def update_estimate(estimate_id: uuid.UUID, data: EstimateUpdate, svc: SolicitationsService = Svc):
    return await _estimate_out(svc, await svc.update_estimate(estimate_id, data))


@router.post("/estimates/{estimate_id}/approve/", response_model=EstimateOut, dependencies=[_APPROVE])
async def approve_estimate(estimate_id: uuid.UUID, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await _estimate_out(svc, await svc.approve_estimate(estimate_id, user_id))


@router.post(
    "/estimates/{estimate_id}/lines/", response_model=list[EstimateLineOut], status_code=201, dependencies=[_CREATE]
)
async def add_estimate_lines(estimate_id: uuid.UUID, data: list[EstimateLineCreate], svc: SolicitationsService = Svc):
    return await svc.add_estimate_lines(estimate_id, data)


@router.post(
    "/estimates/{estimate_id}/bond-premium/", response_model=EstimateLineOut, status_code=201, dependencies=[_CREATE]
)
async def add_bond_premium(estimate_id: uuid.UUID, data: BondPremiumLine, svc: SolicitationsService = Svc):
    """Price the quoted premium of a bid bond as its own line. Asked for by a person, and only once."""
    return await svc.add_bond_premium(estimate_id, data.bond_id)


@router.patch("/estimate-lines/{line_id}/", response_model=EstimateLineOut, dependencies=[_UPDATE])
async def update_estimate_line(line_id: uuid.UUID, data: EstimateLineUpdate, svc: SolicitationsService = Svc):
    return await svc.update_estimate_line(line_id, data)


@router.delete(
    "/estimate-lines/{line_id}/", status_code=204, dependencies=[Depends(RequirePermission("solicitations.delete"))]
)
async def delete_estimate_line(line_id: uuid.UUID, svc: SolicitationsService = Svc) -> None:
    await svc.delete_estimate_line(line_id)


@router.post("/estimates/{estimate_id}/promote/", response_model=EstimateOut, dependencies=[_UPDATE])
async def promote_estimate(
    estimate_id: uuid.UUID,
    data: PromoteRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    svc: SolicitationsService = Svc,
):
    await verify_project_access(data.project_id, user_id, session)
    current = await svc.current_project(estimate_id)
    if current not in (None, data.project_id):
        try:
            await verify_project_access(current, user_id, session)
        except HTTPException as exc:
            raise _problem(409, "filed_under_other_project") from exc
    return await _estimate_out(svc, await svc.promote_estimate(estimate_id, data.project_id, data.confirm_unpriced))


@router.get("/", response_model=Page[SolicitationOut], dependencies=[_READ])
async def list_solicitations(
    user_id: CurrentUserId,
    status: str | None = Query(default=None, max_length=20),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    hidden = await svc.hidden_from(user_id)
    return paginate([s for s in await svc.list_solicitations(status) if s.id not in hidden], offset, limit)


@router.post("/", response_model=SolicitationOut, status_code=201, dependencies=[_CREATE])
async def create_solicitation(data: SolicitationCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await svc.create_solicitation(data, user_id)


@router.get("/{solicitation_id}/", response_model=SolicitationOut, dependencies=[_READ])
async def get_solicitation(solicitation_id: uuid.UUID, svc: SolicitationsService = Svc):
    return await svc.get_solicitation(solicitation_id)


@router.patch("/{solicitation_id}/", response_model=SolicitationOut, dependencies=[_UPDATE])
async def update_solicitation(
    solicitation_id: uuid.UUID, data: SolicitationUpdate, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await svc.update_solicitation(solicitation_id, data, user_id)


@router.put("/{solicitation_id}/our-result/", response_model=SolicitationOut, dependencies=[_UPDATE])
async def set_our_result(
    solicitation_id: uuid.UUID, data: OurResultSet, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await svc.set_our_result(solicitation_id, data, user_id)


@router.get("/{solicitation_id}/outcome/", dependencies=[_READ])
async def get_outcome(
    solicitation_id: uuid.UUID, user_id: CurrentUserId, svc: SolicitationsService = Svc
) -> dict[str, Any]:
    """The entry of the bid outcome ledger that carries our result, or why there is none."""
    return await svc.outcome_view(solicitation_id, user_id)


@router.put("/{solicitation_id}/outcome/", dependencies=[_UPDATE, _LEDGER])
async def link_outcome(
    solicitation_id: uuid.UUID, data: OutcomeLinkSet, user_id: CurrentUserId, svc: SolicitationsService = Svc
) -> dict[str, Any]:
    await svc.link_outcome(solicitation_id, data.outcome_id, user_id)
    return await svc.outcome_view(solicitation_id, user_id)


@router.delete("/{solicitation_id}/outcome/", status_code=204, dependencies=[_UPDATE, _LEDGER])
async def unlink_outcome(solicitation_id: uuid.UUID, user_id: CurrentUserId, svc: SolicitationsService = Svc) -> None:
    """Remove the link only; the ledger entry stays as it is."""
    await svc.unlink_outcome(solicitation_id, user_id)


@router.get("/{solicitation_id}/requirements/", response_model=ChecklistPage, dependencies=[_READ])
async def list_requirements(
    solicitation_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    svc: SolicitationsService = Svc,
):
    """The submission checklist; ``summary`` covers every item, whatever the page."""
    view = await svc.checklist(solicitation_id)
    return {**paginate(view["items"], offset, limit), "summary": view["summary"]}


@router.post("/{solicitation_id}/requirements/", response_model=RequirementOut, status_code=201, dependencies=[_CREATE])
async def add_requirement(
    solicitation_id: uuid.UUID, data: RequirementCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await svc.requirement_out(await svc.add_requirement(solicitation_id, data, user_id))


@router.patch("/requirements/{requirement_id}/", response_model=RequirementOut, dependencies=[_UPDATE])
async def update_requirement(
    requirement_id: uuid.UUID, data: RequirementUpdate, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await svc.requirement_out(await svc.update_requirement(requirement_id, data, user_id))


@router.delete(
    "/requirements/{requirement_id}/",
    status_code=204,
    dependencies=[Depends(RequirePermission("solicitations.delete"))],
)
async def delete_requirement(
    requirement_id: uuid.UUID, user_id: CurrentUserId, svc: SolicitationsService = Svc
) -> None:
    await svc.delete_requirement(requirement_id, user_id)


@router.get("/{solicitation_id}/history/", response_model=Page[EventOut], dependencies=[_READ])
async def history(
    solicitation_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    svc: SolicitationsService = Svc,
):
    """Decisions, approvals and checklist changes, oldest first. Read only: no route changes an entry."""
    return paginate(await svc.history(solicitation_id), offset, limit)


@router.get("/{solicitation_id}/offers/", response_model=Page[OfferOut], dependencies=[_READ])
async def list_offers(
    solicitation_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_offers(solicitation_id), offset, limit)


@router.post("/{solicitation_id}/offers/", response_model=OfferOut, status_code=201, dependencies=[_CREATE])
async def add_offer(solicitation_id: uuid.UUID, data: OfferCreate, svc: SolicitationsService = Svc):
    return await svc.add_offer(solicitation_id, data)


@router.get("/{solicitation_id}/documents/", response_model=Page[DocumentOut], dependencies=[_READ])
async def list_documents(
    solicitation_id: uuid.UUID,
    offer_id: uuid.UUID | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_documents(solicitation_id, offer_id), offset, limit)


@router.post("/{solicitation_id}/documents/", response_model=DocumentOut, status_code=201, dependencies=[_CREATE])
async def add_document(solicitation_id: uuid.UUID, data: DocumentCreate, svc: SolicitationsService = Svc):
    return await svc.add_document(solicitation_id, data)


@router.post("/{solicitation_id}/files/", response_model=DocumentOut, status_code=201, dependencies=[_CREATE])
async def upload_document(
    solicitation_id: uuid.UUID,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    kind: DocumentKind = Form(...),
    offer_id: uuid.UUID | None = Form(default=None),
    title: str = Form(default="", max_length=255),
    published_on: date | None = Form(default=None),
    svc: SolicitationsService = Svc,
):
    """Upload a file to the solicitation, or to one bidder's offer when ``offer_id`` is sent."""
    data = DocumentCreate(offer_id=offer_id, kind=kind, title=title, published_on=published_on)
    content = await read_upload_limited(file, "document")
    return await svc.upload_document(solicitation_id, data, file.filename or "", content, user_id)


@router.get("/{solicitation_id}/awards/", response_model=Page[AwardOut], dependencies=[_READ])
async def list_awards(
    solicitation_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    svc: SolicitationsService = Svc,
):
    return paginate(await svc.list_awards(solicitation_id), offset, limit)


@router.put("/{solicitation_id}/awards/", response_model=AwardOut, dependencies=[_AWARD])
async def set_award(solicitation_id: uuid.UUID, data: AwardSet, svc: SolicitationsService = Svc):
    return await svc.set_award(solicitation_id, data)


@router.delete("/{solicitation_id}/awards/{award_id}/", status_code=204, dependencies=[_AWARD])
async def delete_award(solicitation_id: uuid.UUID, award_id: uuid.UUID, svc: SolicitationsService = Svc) -> None:
    await svc.delete_award(solicitation_id, award_id)


@router.get("/{solicitation_id}/results/", dependencies=[_READ])
async def results(solicitation_id: uuid.UUID, svc: SolicitationsService = Svc) -> dict[str, Any]:
    return await svc.results(solicitation_id)


@router.get("/{solicitation_id}/validation/", dependencies=[_READ])
async def validation(solicitation_id: uuid.UUID, svc: SolicitationsService = Svc) -> dict[str, Any]:
    """The ``solicitations`` rule set over one solicitation: failing findings only."""
    return {"solicitation_id": str(solicitation_id), "findings": await svc.findings(solicitation_id)}


@router.post("/{solicitation_id}/approve-estimating/", response_model=SolicitationOut, dependencies=[_UPDATE])
async def approve_estimating(solicitation_id: uuid.UUID, user_id: CurrentUserId, svc: SolicitationsService = Svc):
    return await svc.approve_estimating(solicitation_id, user_id)


@router.put("/{solicitation_id}/bid-decision/", response_model=SolicitationOut, dependencies=[_UPDATE])
async def set_bid_decision(
    solicitation_id: uuid.UUID, data: BidDecisionSet, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await svc.set_bid_decision(solicitation_id, data, user_id)


@router.get("/{solicitation_id}/estimates/", response_model=Page[EstimateOut], dependencies=[_READ])
async def list_estimates(
    solicitation_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    svc: SolicitationsService = Svc,
):
    rows = [await _estimate_out(svc, e) for e in await svc.list_estimates(solicitation_id)]
    return paginate(rows, offset, limit)


@router.post("/{solicitation_id}/estimates/", response_model=EstimateOut, status_code=201, dependencies=[_CREATE])
async def create_estimate(
    solicitation_id: uuid.UUID, data: EstimateCreate, user_id: CurrentUserId, svc: SolicitationsService = Svc
):
    return await _estimate_out(svc, await svc.create_estimate(solicitation_id, data, user_id))
