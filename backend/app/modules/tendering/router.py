# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Tendering API routes.

Endpoints:
    POST   /packages/                       - Create a tender package
    GET    /packages/?project_id=xxx        - List packages
    GET    /packages/{package_id}           - Get package with bids
    PATCH  /packages/{package_id}           - Update package
    POST   /packages/{package_id}/bids      - Add a bid
    GET    /packages/{package_id}/bids      - List bids
    PATCH  /bids/{bid_id}                   - Update a bid
    GET    /packages/{package_id}/comparison - Compare all bids side-by-side
    GET    /packages/{package_id}/export/pdf - Export tender package as PDF
"""

import io
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from app.core.content_disposition import attachment_disposition
from app.core.demo_mail import refuse_demo_mail
from app.core.i18n import get_locale
from app.core.regional_format import format_date, format_timestamp, parse_sheet_date
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.bid_management.legacy_adapter import LegacyTenderingRoute
from app.modules.letter_templates.schemas import LetterTextIn
from app.modules.tendering import award_flow
from app.modules.tendering import parties as tender_parties
from app.modules.tendering.award_exchange import AwardExchangeService
from app.modules.tendering.bid_portal import BidPortalService, enforce_rate_limit
from app.modules.tendering.bidder_exchange import MAX_BIDDER_FILE_BYTES, BidderExchangeService
from app.modules.tendering.models import TenderBidInvitation
from app.modules.tendering.recipient_import import MAX_IMPORT_BYTES
from app.modules.tendering.schemas import (
    AddendumAcknowledgeRequest,
    AddendumCreate,
    AddendumResponse,
    AwardFilingResponse,
    AwardRecordNoteCreate,
    AwardRecordResponse,
    BidAnalysisResponse,
    BidComparisonResponse,
    BidCreate,
    BidFileListResponse,
    BidIntegrityResponse,
    BidInvitationCreated,
    BidInvitationListResponse,
    BidInvitationResponse,
    BidPortalDeclineRequest,
    BidPortalPricesRequest,
    BidPortalView,
    BidResponse,
    BidUpdate,
    BillSourceState,
    BuyerPricesRequest,
    CreatePackageFromBOQData,
    DistributeRequest,
    DistributeResponse,
    LevelBidsResponse,
    LevelingMatrixResponse,
    PackageCancel,
    PackageCreate,
    PackageDocumentListResponse,
    PackageDocumentResponse,
    PackageDocumentsAttach,
    PackageHeaderResponse,
    PackageHeaderUpdate,
    PackagePreviewResponse,
    PackageResponse,
    PackageScopeResponse,
    PackageUpdate,
    PackageWithBidsResponse,
    PartyLink,
    PartyLinkResponse,
    RecipientCreate,
    RecipientImportPreview,
    RecipientImportResult,
    RecipientResponse,
    RejectionsPreview,
    RejectionsSendRequest,
    RejectionsSendResponse,
    ScopeChangeRequest,
    ScopeChangeResponse,
    SealedInfo,
    SealedStatusResponse,
    SplitBoqData,
    SubmissionModeUpdate,
    X84ImportPreview,
)
from app.modules.tendering.sealed import SealedTenderService, is_closed, redacted_bid_fields, sealed_deadline, state_of
from app.modules.tendering.service import TenderingService
from app.modules.tendering.x84_import import MAX_X84_BYTES, X84BidImportService

router = APIRouter(tags=["tendering"], route_class=LegacyTenderingRoute)
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> TenderingService:
    return TenderingService(session)


async def _verify_tender_project_owner(
    session: SessionDep,
    project_id: uuid.UUID,
    user_id: str,
    payload: dict | None = None,  # noqa: ARG001 - kept for call-site symmetry
) -> None:
    """Verify the caller may access the project.

    Routes through the shared ``verify_project_access`` helper so the
    tendering surface grants the SAME population (owner + admins + project
    team members) as every other module - previously this was owner-only,
    which silently locked team members out of the package/bid endpoints
    even though they could already reach ``GET /bid-analysis/`` (which uses
    ``verify_project_access``). ``verify_project_access`` raises 404 on both
    "missing" and "denied" (IDOR defence).
    """
    await verify_project_access(project_id, user_id, session)


async def _verify_package_owner(
    service: TenderingService,
    session: SessionDep,
    package_id: uuid.UUID,
    user_id: str,
    payload: dict | None = None,  # noqa: ARG001 - kept for call-site symmetry
) -> object:
    """Load a package, then verify project access (owner + admin + team)."""
    package = await service.get_package(package_id)
    await verify_project_access(package.project_id, user_id, session)
    return package


async def _caller_scope_project_ids(
    session: SessionDep,
    user_id: str,
) -> list[uuid.UUID] | None:
    """Project IDs the caller may reach, for scoping addendum lookups.

    Returns ``None`` for admins (no filter - cross-tenant by design) and the
    union of owned + team-member project IDs for everyone else. This is *only*
    used to keep ``find_addendum_package`` from scanning every package in the
    database; the authoritative access check stays ``verify_project_access`` on
    the resolved package's project (owner + admin + team), so this scope can
    never grant more than that check allows.
    """
    from sqlalchemy import select

    from app.modules.projects.models import Project
    from app.modules.teams.access import member_project_ids_subquery
    from app.modules.users.repository import UserRepository

    try:
        uid = uuid.UUID(str(user_id))
    except (ValueError, TypeError):
        return []

    try:
        user = await UserRepository(session).get_by_id(uid)
        if user is not None and getattr(user, "role", "") == "admin":
            return None
    except Exception:
        logger.exception("Admin-role lookup failed during addendum scope resolution")

    stmt = select(Project.id).where((Project.owner_id == uid) | (Project.id.in_(member_project_ids_subquery(uid))))
    rows = await session.execute(stmt)
    return list(rows.scalars().all())


async def _verify_bid_access(
    service: TenderingService,
    session: SessionDep,
    bid_id: uuid.UUID,
    user_id: str,
    payload: dict | None = None,
) -> object:
    """Load a bid → derive package → derive project → verify ownership.

    Closes the IDOR hole on ``PATCH /bids/{bid_id}`` where the update
    endpoint previously accepted any bid_id from any tenant.
    """
    try:
        bid = await service.get_bid(bid_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Failed to load bid %s: %s", bid_id, exc)
        raise HTTPException(status_code=404, detail="Bid not found")

    if bid is None:
        raise HTTPException(status_code=404, detail="Bid not found")

    # Delegate ownership check via the parent package
    await _verify_package_owner(service, session, bid.package_id, user_id, payload)
    return bid


def _sealed_info(package: object, sealing: object | None) -> dict:
    """``submission_mode`` and ``sealed`` fields of a package response."""
    if sealing is None:
        return {"submission_mode": "informal", "sealed": None}
    return {
        "submission_mode": "sealed",
        "sealed": SealedInfo(
            state=state_of(sealing) or "sealed",  # type: ignore[arg-type]
            dual_opening=bool(sealing.dual_opening),  # type: ignore[attr-defined]
            deadline_utc=sealed_deadline(package.deadline),  # type: ignore[attr-defined]
            first_approver_id=sealing.first_approver_id,  # type: ignore[attr-defined]
            first_approved_at=sealing.first_approved_at,  # type: ignore[attr-defined]
            opened_at=sealing.opened_at,  # type: ignore[attr-defined]
            opened_by=sealing.opened_by,  # type: ignore[attr-defined]
        ),
    }


def _package_to_response(package: object, sealing: object | None = None) -> PackageResponse:
    """Build a PackageResponse from a TenderPackage ORM object."""
    try:
        bids = list(package.bids)  # type: ignore[attr-defined]
    except Exception:
        bids = []
    return PackageResponse(
        id=package.id,  # type: ignore[attr-defined]
        project_id=package.project_id,  # type: ignore[attr-defined]
        boq_id=getattr(package, "boq_id", None),  # type: ignore[attr-defined]
        name=package.name,  # type: ignore[attr-defined]
        description=package.description,  # type: ignore[attr-defined]
        status=package.status,  # type: ignore[attr-defined]
        deadline=package.deadline,  # type: ignore[attr-defined]
        metadata=getattr(package, "metadata_", {}),  # type: ignore[attr-defined]
        created_at=package.created_at,  # type: ignore[attr-defined]
        updated_at=package.updated_at,  # type: ignore[attr-defined]
        bid_count=len(bids),
        legal_entity_id=getattr(package, "legal_entity_id", None),
        trade=getattr(package, "trade", None),
        **_sealed_info(package, sealing),
    )


def _bid_to_response(bid: object, sealed: bool = False) -> BidResponse:
    """Build a BidResponse from a TenderBid ORM object; ``sealed`` withholds its content."""
    if sealed:
        hidden = redacted_bid_fields()
        return BidResponse(
            id=bid.id,  # type: ignore[attr-defined]
            package_id=bid.package_id,  # type: ignore[attr-defined]
            company_name=bid.company_name,  # type: ignore[attr-defined]
            contact_email=bid.contact_email,  # type: ignore[attr-defined]
            currency=bid.currency,  # type: ignore[attr-defined]
            submitted_at=bid.submitted_at,  # type: ignore[attr-defined]
            status=bid.status,  # type: ignore[attr-defined]
            created_at=bid.created_at,  # type: ignore[attr-defined]
            updated_at=bid.updated_at,  # type: ignore[attr-defined]
            sealed=True,
            **hidden,
        )
    return BidResponse(
        id=bid.id,  # type: ignore[attr-defined]
        package_id=bid.package_id,  # type: ignore[attr-defined]
        company_name=bid.company_name,  # type: ignore[attr-defined]
        contact_email=bid.contact_email,  # type: ignore[attr-defined]
        total_amount=bid.total_amount,  # type: ignore[attr-defined]
        currency=bid.currency,  # type: ignore[attr-defined]
        submitted_at=bid.submitted_at,  # type: ignore[attr-defined]
        status=bid.status,  # type: ignore[attr-defined]
        notes=bid.notes,  # type: ignore[attr-defined]
        line_items=bid.line_items,  # type: ignore[attr-defined]
        metadata=bid.metadata_,  # type: ignore[attr-defined]
        contact_id=getattr(bid, "contact_id", None),
        contact_match_method=getattr(bid, "contact_match_method", None),
        contact_match_confidence=getattr(bid, "contact_match_confidence", None),
        created_at=bid.created_at,  # type: ignore[attr-defined]
        updated_at=bid.updated_at,  # type: ignore[attr-defined]
    )


def _package_with_bids(package: object, sealing: object | None = None) -> PackageWithBidsResponse:
    """Build a PackageWithBidsResponse from a TenderPackage ORM object."""
    bids = getattr(package, "bids", []) or []
    hide = is_closed(sealing)  # type: ignore[arg-type]
    return PackageWithBidsResponse(
        id=package.id,  # type: ignore[attr-defined]
        project_id=package.project_id,  # type: ignore[attr-defined]
        boq_id=package.boq_id,  # type: ignore[attr-defined]
        name=package.name,  # type: ignore[attr-defined]
        description=package.description,  # type: ignore[attr-defined]
        status=package.status,  # type: ignore[attr-defined]
        deadline=package.deadline,  # type: ignore[attr-defined]
        metadata=package.metadata_,  # type: ignore[attr-defined]
        created_at=package.created_at,  # type: ignore[attr-defined]
        updated_at=package.updated_at,  # type: ignore[attr-defined]
        bid_count=len(bids),
        legal_entity_id=getattr(package, "legal_entity_id", None),
        trade=getattr(package, "trade", None),
        bids=[_bid_to_response(b, hide) for b in bids],
        **_sealed_info(package, sealing),
    )


# ── Root listing (BUG-TENDER01) ─────────────────────────────────────────────


@router.get("/", response_model=list[PackageResponse])
async def list_tenders_root(
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
    project_id: uuid.UUID | None = Query(
        default=None,
        description="Optional project filter. When omitted returns an empty list "
        "(cross-tenant enumeration is forbidden).",
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[PackageResponse]:
    """List tender packages.

    Convenience root alias of ``GET /packages/`` so clients can probe
    ``/api/v1/tendering/`` without having to know the inner ``packages``
    sub-prefix. ``project_id`` is still required to return data - when omitted
    we return ``[]`` rather than 422 to keep the route discoverable for
    smoke probes.
    """
    if project_id is None:
        return []
    await _verify_tender_project_owner(session, project_id, user_id, payload)
    packages, _ = await service.list_packages(project_id=project_id, offset=offset, limit=limit)
    sealings = await SealedTenderService(session).by_package(p.id for p in packages)
    return [_package_to_response(p, sealings.get(p.id)) for p in packages]


# ── Package Endpoints ────────────────────────────────────────────────────────


@router.post("/packages/", response_model=PackageResponse, status_code=201)
async def create_package(
    data: PackageCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.create")),
) -> PackageResponse:
    """Create a new tender package from a BOQ."""
    await _verify_tender_project_owner(session, data.project_id, user_id, payload)
    try:
        package = await service.create_package(data)
        return _package_to_response(package)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to create tender package")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create tender package",
        )


@router.post("/packages/from-boq/", response_model=PackageResponse, status_code=201)
async def create_package_from_boq(
    data: CreatePackageFromBOQData,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.create")),
) -> PackageResponse:
    """Create a tender package seeded from selected BOQ sections.

    Loads the specified BOQ, collects every position under the requested
    top-level sections (or all sections when ``section_ids`` is empty), and
    creates a draft package whose metadata contains a compact line-item
    template ready for pre-seeding incoming bids.
    """
    await _verify_tender_project_owner(session, data.project_id, user_id, payload)
    try:
        package = await service.create_package_from_boq(data, actor_id=user_id)
        return _package_to_response(package)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to create tender package from BOQ")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create tender package from BOQ",
        )


@router.post("/packages/split-boq/", response_model=list[PackageResponse], status_code=201)
async def split_boq_into_packages(
    data: SplitBoqData,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.create")),
) -> list[PackageResponse]:
    """Raise one draft package per trade of the bill that no live package covers yet."""
    await _verify_tender_project_owner(session, data.project_id, user_id, payload)
    created = await service.split_boq_into_packages(
        data.project_id, data.boq_id, section_ids=data.section_ids, actor_id=user_id
    )
    return [_package_to_response(p) for p in created]


@router.get("/boq/{boq_id}/procurement-plan/")
async def get_procurement_plan(
    boq_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict:
    """Per trade of the bill: budget, packages, state; per package: award against budget."""
    await _verify_tender_project_owner(session, project_id, user_id, payload)
    return await service.procurement_plan(project_id, boq_id)


@router.get("/boq/{boq_id}/procurement-plan/validation/")
async def validate_procurement_plan(
    boq_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict:
    """Run the ``tendering_plan`` rule set over the bill's procurement plan."""
    from app.core.validation.engine import ValidationContext, rule_registry  # noqa: PLC0415
    from app.modules.tendering.validators import PLAN_RULE_SET  # noqa: PLC0415

    await _verify_tender_project_owner(session, project_id, user_id, payload)
    plan = await service.procurement_plan(project_id, boq_id)
    context = ValidationContext(data=plan, project_id=str(project_id), metadata={"locale": get_locale()})
    results = [
        {
            "rule_id": r.rule_id,
            "severity": str(r.severity),
            "passed": r.passed,
            "message": r.message,
            "element_ref": r.element_ref,
            "suggestion": r.suggestion,
        }
        for rule in rule_registry.get_rules_for_sets([PLAN_RULE_SET])
        for r in await rule.validate(context)
    ]
    return {"boq_id": str(boq_id), "passed": all(r["passed"] for r in results), "results": results}


@router.get("/packages/", response_model=list[PackageResponse])
async def list_packages(
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
    project_id: uuid.UUID = Query(
        ...,
        description="Required: project ID to scope the listing (prevents cross-tenant enumeration)",
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[PackageResponse]:
    """List tender packages for a project.

    ``project_id`` is REQUIRED to prevent cross-tenant enumeration - the
    previous optional parameter let any authenticated user dump packages
    for every tenant when omitted.
    """
    await _verify_tender_project_owner(session, project_id, user_id, payload)
    packages, _ = await service.list_packages(project_id=project_id, offset=offset, limit=limit)
    sealings = await SealedTenderService(session).by_package(p.id for p in packages)
    return [_package_to_response(p, sealings.get(p.id)) for p in packages]


@router.get("/packages/{package_id}", response_model=PackageWithBidsResponse)
async def get_package(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> PackageWithBidsResponse:
    """Get a tender package with all bids."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    sealed = SealedTenderService(session)
    sealing = await sealed.get(package_id)
    await sealed.record_read(package_id, user_id, "package")
    return _package_with_bids(package, sealing)


@router.get("/packages/{package_id}/scope", response_model=PackageScopeResponse)
async def get_package_scope(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> PackageScopeResponse:
    """Report which sections of the bill this package was raised over.

    The comparison and levelling screens already narrow to that scope, so this
    is the fact they compute made readable rather than a new one.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.package_scope(package_id)


@router.patch("/packages/{package_id}", response_model=PackageResponse)
async def update_package(
    package_id: uuid.UUID,
    data: PackageUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> PackageResponse:
    """Update a tender package status or fields."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    package = await service.update_package(package_id, data)
    return _package_to_response(package, await SealedTenderService(session).get(package_id))


@router.get("/packages/{package_id}/preview/", response_model=PackagePreviewResponse)
async def get_package_preview(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> PackagePreviewResponse:
    """The whole content of a package before it goes out.

    Lines as the bidder link shows them with the budget beside each, the
    package budget (computed, entered, in force), the documents, the firms on
    the distribution list, and the ``tendering_contents`` rule results.
    """
    from app.core.validation.engine import ValidationContext, rule_registry  # noqa: PLC0415
    from app.modules.tendering.validators import CONTENTS_RULE_SET, package_contents_payload  # noqa: PLC0415

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    preview = await service.package_preview(package_id)
    context = ValidationContext(
        data=package_contents_payload(preview),
        project_id=str(package.project_id),  # type: ignore[attr-defined]
        metadata={"locale": get_locale()},
    )
    for rule in rule_registry.get_rules_for_sets([CONTENTS_RULE_SET]):
        for result in await rule.validate(context):
            if result.passed:
                continue
            preview.validation.append(
                {
                    "rule_id": result.rule_id,
                    "severity": str(result.severity),
                    "message": result.message,
                    "element_ref": result.element_ref,
                    "suggestion": result.suggestion,
                }
            )
    return preview


@router.delete("/packages/{package_id}", status_code=204)
async def delete_package(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.delete")),
) -> Response:
    """Delete a draft package that never reached a firm.

    A package with bids, links or a sent invitation answers 409
    ``package_in_use``; it is cancelled instead (``POST .../cancel/``).
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await service.delete_package(package_id, actor_id=user_id)
    return Response(status_code=204)


@router.post("/packages/{package_id}/cancel/", response_model=PackageResponse)
async def cancel_package(
    package_id: uuid.UUID,
    data: PackageCancel,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.delete")),
) -> PackageResponse:
    """Cancel a tender that went out: it is closed with the reason, and kept."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    package = await service.cancel_package(package_id, data.reason, actor_id=user_id)
    return _package_to_response(package, await SealedTenderService(session).get(package_id))


# ── Bid Endpoints ────────────────────────────────────────────────────────────


@router.post("/packages/{package_id}/bids/", response_model=BidResponse, status_code=201)
async def create_bid(
    package_id: uuid.UUID,
    data: BidCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.create")),
) -> BidResponse:
    """Add a bid to a tender package."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    try:
        bid = await service.create_bid(package_id, data)
        return _bid_to_response(bid)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to create bid for package %s", package_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create bid",
        )


@router.post("/packages/{package_id}/bids/import-x84/preview/", response_model=X84ImportPreview)
async def preview_x84_bid(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.create")),
) -> X84ImportPreview:
    """Check a priced GAEB X84 bid return against the package's bill. Nothing is stored."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    content = await file.read(MAX_X84_BYTES + 1)
    preview, _, _ = await X84BidImportService(session).check(package_id, file.filename or "", content)
    return preview


@router.post("/packages/{package_id}/bids/import-x84/", response_model=BidResponse, status_code=201)
async def import_x84_bid(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),
    company_name: str = Form(..., min_length=1, max_length=255),
    contact_email: str = Form(default="", max_length=255),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.create")),
) -> BidResponse:
    """Add a priced GAEB X84 file as a bid; refused while the check reports a blocking issue."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    content = await file.read(MAX_X84_BYTES + 1)
    bid = await X84BidImportService(session).import_bid(
        package_id,
        file.filename or "",
        content,
        company_name=company_name.strip(),
        contact_email=contact_email.strip(),
    )
    return _bid_to_response(bid)


@router.get("/packages/{package_id}/bids/", response_model=list[BidResponse])
async def list_bids(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> list[BidResponse]:
    """List all bids for a tender package."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    bids = await service.list_bids(package_id)
    sealed = SealedTenderService(session)
    hide = await sealed.is_closed(package_id)
    await sealed.record_read(package_id, user_id, "bids")
    return [_bid_to_response(b, hide) for b in bids]


@router.patch("/bids/{bid_id}", response_model=BidResponse)
async def update_bid(
    bid_id: uuid.UUID,
    data: BidUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.update")),
) -> BidResponse:
    """Update a bid.

    Verifies the caller owns the parent package's project before
    accepting the mutation - otherwise a cross-tenant tamper attack
    could silently rewrite competing bids.
    """
    await _verify_bid_access(service, session, bid_id, user_id, payload)

    # Accepting or rejecting a bid is an award decision and must require
    # tendering.award (the same gate apply-winner uses). The generic
    # tendering.bid.update permission must not let an editor flip a bid to
    # accepted/rejected and bypass that gate. Mirrors RequirePermission: admin
    # bypass, explicit token permission, then live role-registry fallback.
    if (data.status or "").lower() in {"accepted", "rejected"}:
        from app.core.permissions import permission_registry as _reg

        role = payload.get("role", "")
        perms = payload.get("permissions", []) or []
        if role != "admin" and "tendering.award" not in perms and not _reg.role_has_permission(role, "tendering.award"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Accepting or rejecting a bid requires the tendering.award permission.",
            )

    try:
        bid = await service.update_bid(bid_id, data)
        return _bid_to_response(bid)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to update bid %s", bid_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update bid",
        )


@router.put("/bids/{bid_id}/prices/", response_model=BidResponse)
async def put_buyer_prices(
    bid_id: uuid.UUID,
    data: BuyerPricesRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.update")),
) -> BidResponse:
    """Enter a bid's unit prices line by line, from a quote received outside the link.

    Quantities and texts come from the package; the total is the sum of the lines.
    """
    await _verify_bid_access(service, session, bid_id, user_id, payload)
    bid = await _get_bid_portal(session).buyer_prices(bid_id, data.unit_prices, data.notes)
    return _bid_to_response(bid)


def _public_origin(request: Request) -> str:
    """Where the staff member reached the app, for links they hand to bidders."""
    from app.config import get_settings
    from app.modules.tendering.bid_portal import public_origin

    return public_origin(request.headers, get_settings().resolved_frontend_url)


@router.post("/bids/{bid_id}/bid-link/", response_model=BidInvitationCreated, status_code=201)
async def create_link_for_bid(
    bid_id: uuid.UUID,
    request: Request,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
    reopen: bool = Query(default=False, description="Let a firm that already submitted revise its bid"),
) -> BidInvitationCreated:
    """A price-entry link for a bid entered by hand; the firm's submission updates this bid."""
    await _verify_bid_access(service, session, bid_id, user_id, payload)
    return await _get_bid_portal(session).link_for_bid(
        bid_id, actor_id=user_id, reopen=reopen, origin=_public_origin(request)
    )


# ── Comparison Endpoint ──────────────────────────────────────────────────────


@router.get(
    "/packages/{package_id}/comparison/",
    response_model=BidComparisonResponse,
)
async def compare_bids(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.comparison.read")),
) -> BidComparisonResponse:
    """Compare all bids for a package side-by-side."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="comparison")
    return await service.compare_bids(package_id)


@router.get("/packages/{package_id}/price-mirror/")
async def get_price_mirror(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.comparison.read")),
    validate: bool = Query(default=False, description="Also run the tendering_price_mirror rule set"),
) -> dict:
    """The Preisspiegel: bidders against positions with min, median, outliers and missing prices."""
    from app.modules.tendering.price_mirror import build_price_mirror  # noqa: PLC0415

    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="comparison")
    comparison = await service.compare_bids(package_id)
    mirror = build_price_mirror(comparison.model_dump(mode="json"))
    if validate:
        from app.core.validation.engine import ValidationContext, rule_registry  # noqa: PLC0415
        from app.modules.tendering.validators import MIRROR_RULE_SET  # noqa: PLC0415

        context = ValidationContext(data=mirror, project_id="", metadata={"locale": get_locale()})
        mirror["validation"] = [
            {
                "rule_id": r.rule_id,
                "severity": str(r.severity),
                "passed": r.passed,
                "message": r.message,
                "element_ref": r.element_ref,
                "suggestion": r.suggestion,
            }
            for rule in rule_registry.get_rules_for_sets([MIRROR_RULE_SET])
            for r in await rule.validate(context)
        ]
    return mirror


_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _project_name_and_currency(session: SessionDep, project_id: uuid.UUID) -> tuple[str, str]:
    from app.modules.projects.repository import ProjectRepository

    project = await ProjectRepository(session).get_by_id(project_id)
    if project is None:
        return "", ""
    return str(getattr(project, "name", "") or ""), (getattr(project, "currency", "") or "").strip().upper()


async def _project_country(session: SessionDep, project_id: uuid.UUID) -> str | None:
    from app.modules.projects.repository import ProjectRepository

    project = await ProjectRepository(session).get_by_id(project_id)
    return (getattr(project, "country_code", None) or None) if project else None


@router.get("/packages/{package_id}/comparison/export/")
async def export_bid_comparison_xlsx(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.comparison.read")),
    locale: str | None = Query(default=None, max_length=10, description="Sheet language, overrides Accept-Language"),
    accept_language: str | None = Header(default=None, alias="accept-language"),
) -> StreamingResponse:
    """Download the price comparison as an Excel workbook.

    The sheet is the comparison endpoint's answer laid out per bill line, with
    the lowest unit price, missing prices and outliers marked, and each
    bidder's submitted total. ``Content-Language`` names the language the
    sheet's own text is written in.
    """
    import asyncio

    from app.modules.tendering.workbooks import render_comparison_xlsx
    from app.modules.tendering.xlsx_translations import resolve_xlsx_locale, xt

    package = await _verify_package_owner(service, session, package_id, user_id, payload)

    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="comparison_export")
    comparison = await service.compare_bids(package_id)
    project_name, project_currency = await _project_name_and_currency(session, package.project_id)  # type: ignore[attr-defined]
    if not project_currency:
        # No project currency: rank in the currency most bids are quoted in,
        # the same fallback the comparison uses for its deviations.
        counts: dict[str, int] = {}
        for bt in comparison.bid_totals:
            code = str(bt.get("currency") or "").strip().upper()
            if code:
                counts[code] = counts.get(code, 0) + 1
        project_currency = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0] if counts else ""
    sheet_locale = resolve_xlsx_locale(locale, accept_language)
    data = await asyncio.to_thread(
        render_comparison_xlsx,
        comparison,
        project_name=project_name,
        reporting_currency=project_currency,
        locale=sheet_locale,
    )
    filename = f"{comparison.package_name} - {xt(sheet_locale, 'comparison_title')}.xlsx"
    return StreamingResponse(
        iter([data]),
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": attachment_disposition(filename), "Content-Language": sheet_locale},
    )


@router.get("/packages/{package_id}/export/bidder-xlsx/")
async def export_bill_for_bidders_xlsx(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
    locale: str | None = Query(default=None, max_length=10, description="Sheet language, overrides Accept-Language"),
    accept_language: str | None = Header(default=None, alias="accept-language"),
) -> StreamingResponse:
    """Download the package's lines as an Excel sheet for bidders to price.

    Only the lines the package was raised over, with quantities and texts and
    none of the contractor's own rates, totals or markups. Each line has an
    open unit price cell and a line total formula.
    """
    import asyncio

    from app.modules.boq.service import BOQService, exportable_positions
    from app.modules.tendering.service import _positions_in_scope
    from app.modules.tendering.workbooks import bidder_lines, render_bidder_xlsx
    from app.modules.tendering.xlsx_translations import resolve_xlsx_locale, xt

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    boq_id = getattr(package, "boq_id", None)
    if boq_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Package has no linked BOQ to send out")
    boq_data = await BOQService(session).get_boq_with_positions(boq_id)
    positions = exportable_positions(boq_data.positions)
    lines = bidder_lines(positions, _positions_in_scope(positions, getattr(package, "metadata_", None)))
    project_name, project_currency = await _project_name_and_currency(session, package.project_id)  # type: ignore[attr-defined]
    project_country = await _project_country(session, package.project_id)  # type: ignore[attr-defined]
    deadline = getattr(package, "deadline", None)
    sheet_locale = resolve_xlsx_locale(locale, accept_language)
    data = await asyncio.to_thread(
        render_bidder_xlsx,
        lines,
        project_name=project_name,
        package_name=str(getattr(package, "name", "") or ""),
        currency=project_currency,
        deadline=str(deadline)[:10] if deadline else "",
        locale=sheet_locale,
        country_code=project_country,
    )
    filename = f"{getattr(package, 'name', '') or 'tender'} - {xt(sheet_locale, 'bidder_title')}.xlsx"
    return StreamingResponse(
        iter([data]),
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": attachment_disposition(filename), "Content-Language": sheet_locale},
    )


@router.get("/packages/{package_id}/export/gaeb-x83/")
async def export_package_gaeb_x83(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> StreamingResponse:
    """Download the package's lines as a GAEB DA XML 3.3 call for bids (X83).

    The same positions as the Excel bill for bidders, written by the BOQ
    module's GAEB writer: unpriced, as DP 83 is, and without the lines of the
    bill the package was not raised over.
    """
    import asyncio

    from app.modules.boq.router import build_gaeb_xml
    from app.modules.boq.service import BOQService, exportable_positions
    from app.modules.tendering.gaeb_package import package_bill, package_line_ids

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    boq_id = getattr(package, "boq_id", None)
    if boq_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Package has no linked BOQ to send out")
    boq_service = BOQService(session)
    positions = exportable_positions((await boq_service.get_boq_with_positions(boq_id)).positions)
    line_ids = package_line_ids(positions, getattr(package, "metadata_", None))
    bill = package_bill(await boq_service.get_boq_structured_for_export(boq_id), line_ids)
    if not bill.sections and not bill.positions:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Package has no lines to send out")
    project_name, project_currency = await _project_name_and_currency(session, package.project_id)  # type: ignore[attr-defined]
    xml_content = await asyncio.to_thread(
        build_gaeb_xml,
        bill,
        project_name=project_name,
        project_currency=project_currency[:3],
        gaeb_format="x83",
    )
    filename = f"{getattr(package, 'name', '') or 'tender'}.X83"
    return StreamingResponse(
        iter([xml_content]),
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(filename)},
    )


@router.post("/packages/{package_id}/apply-winner/")
async def apply_tender_winner(
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.award")),
) -> dict:
    """Award the package to *bid_id* and copy its unit rates into the BOQ.

    Closes the loop between tendering and estimation: once a winner is
    chosen, the BOQ positions are updated with the winning unit_rates so
    the project budget reflects the actual contracted price.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="apply_winner")
    return await service.apply_winner(package_id, bid_id, awarded_by=user_id)


# ── Distribution Endpoints ────────────────────────────────────────────────────


@router.get("/packages/{package_id}/recipients/", response_model=list[RecipientResponse])
async def list_package_recipients(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> list[RecipientResponse]:
    """List the subcontractors on a package's distribution list."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.list_recipients(package_id)


@router.post(
    "/packages/{package_id}/recipients/",
    response_model=RecipientResponse,
    status_code=201,
)
async def add_package_recipient(
    package_id: uuid.UUID,
    data: RecipientCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> RecipientResponse:
    """Add a subcontractor to a package's distribution list."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.add_recipient(package_id, data, tenant_id=str(user_id))


@router.post(
    "/packages/{package_id}/recipients/import/preview/",
    response_model=RecipientImportPreview,
)
async def preview_recipient_import(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> RecipientImportPreview:
    """Check a CSV/XLSX recipient file row by row. Nothing is stored."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    content = await file.read(MAX_IMPORT_BYTES + 1)
    return await service.preview_recipient_import(package_id, file.filename or "", content)


@router.post(
    "/packages/{package_id}/recipients/import/",
    response_model=RecipientImportResult,
    status_code=201,
)
async def import_package_recipients(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(...),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> RecipientImportResult:
    """Add the valid rows of a CSV/XLSX file to the distribution list."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    content = await file.read(MAX_IMPORT_BYTES + 1)
    return await service.import_recipients(package_id, file.filename or "", content, tenant_id=str(user_id))


@router.delete(
    "/packages/{package_id}/recipients/{recipient_id}",
    status_code=204,
)
async def remove_package_recipient(
    package_id: uuid.UUID,
    recipient_id: str,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> None:
    """Remove a subcontractor from a package's distribution list."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await service.remove_recipient(package_id, recipient_id)


@router.post(
    "/packages/{package_id}/distribute/",
    response_model=DistributeResponse,
    dependencies=[Depends(refuse_demo_mail)],
)
async def distribute_package(
    package_id: uuid.UUID,
    data: DistributeRequest,
    request: Request,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> DistributeResponse:
    """Email the tender package to its recipients.

    Sends each recipient an invitation-to-tender email (with the package
    details and a link), records the per-recipient send state/timestamp, and
    degrades gracefully when SMTP is not configured: the platform email sender
    falls back to the console backend and never raises, so the response reports
    the resolved backend and ``smtp_configured`` instead of crashing.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.distribute_package(package_id, data, actor_id=user_id, origin=_public_origin(request))


# ── Bidder price-entry links ──────────────────────────────────────────────────
# Staff routes make, list and revoke a recipient's personal link; they are
# guarded like every package route (permission + ``_verify_package_owner``).
# The public routes below take no login: the token in the path is the
# credential, see ``bid_portal.py`` for what that implies and what the public
# payload is allowed to carry.


def _get_bid_portal(session: SessionDep) -> BidPortalService:
    return BidPortalService(session)


@router.get("/packages/{package_id}/bid-invitations/", response_model=BidInvitationListResponse)
async def list_bid_invitations(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> BidInvitationListResponse:
    """Every bidder link of a package with its status, newest first. Never the token."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    items = await _get_bid_portal(session).list_invitations(package_id)
    return BidInvitationListResponse(items=items, total=len(items))


@router.post(
    "/packages/{package_id}/recipients/{recipient_id}/bid-link/",
    response_model=BidInvitationCreated,
    status_code=201,
)
async def create_bid_link(
    package_id: uuid.UUID,
    recipient_id: str,
    request: Request,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
    reopen: bool = Query(default=False, description="Let a firm that already submitted revise its bid"),
) -> BidInvitationCreated:
    """Make a new price-entry link for a recipient and return its URL once.

    Any older link of the same recipient stops working; its draft, bid and
    submitted state carry over to the new one, so a firm that submitted gets a
    read-only receipt unless ``reopen`` is set.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _get_bid_portal(session).create_link(
        package_id, recipient_id, actor_id=user_id, reopen=reopen, origin=_public_origin(request)
    )


@router.post(
    "/packages/{package_id}/bid-invitations/{invitation_id}/revoke/",
    response_model=BidInvitationResponse,
)
async def revoke_bid_invitation(
    package_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> BidInvitationResponse:
    """Revoke one link. A submitted bid stays; only the link stops working."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _get_bid_portal(session).revoke(package_id, invitation_id)


async def _invitation_of(session: SessionDep, package_id: uuid.UUID, invitation_id: uuid.UUID) -> TenderBidInvitation:
    invitation = await session.get(TenderBidInvitation, invitation_id)
    if invitation is None or invitation.package_id != package_id:
        raise HTTPException(status_code=404, detail="Invitation not found")
    return invitation


@router.put(
    "/packages/{package_id}/bid-invitations/{invitation_id}/party/",
    response_model=PartyLinkResponse,
)
async def link_invitation_party(
    package_id: uuid.UUID,
    invitation_id: uuid.UUID,
    data: PartyLink,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> PartyLinkResponse:
    """Link an invited firm to a directory contact (confidence 1, method manual)."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    invitation = await _invitation_of(session, package_id, invitation_id)
    return await tender_parties.link(session, invitation, data.contact_id, str(user_id))


@router.delete(
    "/packages/{package_id}/bid-invitations/{invitation_id}/party/",
    response_model=PartyLinkResponse,
)
async def unlink_invitation_party(
    package_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> PartyLinkResponse:
    """Remove the party link of an invited firm. The contact stays untouched."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    invitation = await _invitation_of(session, package_id, invitation_id)
    return await tender_parties.unlink(session, invitation)


@router.put("/bids/{bid_id}/party/", response_model=PartyLinkResponse)
async def link_bid_party(
    bid_id: uuid.UUID,
    data: PartyLink,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.update")),
) -> PartyLinkResponse:
    """Link a bid to a directory contact (confidence 1, method manual)."""
    bid = await _verify_bid_access(service, session, bid_id, user_id, payload)
    return await tender_parties.link(session, bid, data.contact_id, str(user_id))  # type: ignore[arg-type]


@router.delete("/bids/{bid_id}/party/", response_model=PartyLinkResponse)
async def unlink_bid_party(
    bid_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.bid.update")),
) -> PartyLinkResponse:
    """Remove the party link of a bid. The contact stays untouched."""
    bid = await _verify_bid_access(service, session, bid_id, user_id, payload)
    return await tender_parties.unlink(session, bid)  # type: ignore[arg-type]


@router.get("/packages/{package_id}/parties/validation/")
async def validate_package_parties(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict:
    """Run the ``tendering_parties`` rule set: bidders without a party are warned about."""
    from app.core.validation.engine import ValidationContext, rule_registry  # noqa: PLC0415
    from app.modules.tendering.validators import PARTIES_RULE_SET  # noqa: PLC0415

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    data = await tender_parties.validation_payload(session, package_id)
    context = ValidationContext(data=data, project_id=str(package.project_id), metadata={"locale": get_locale()})  # type: ignore[attr-defined]
    results = []
    for rule in rule_registry.get_rules_for_sets([PARTIES_RULE_SET]):
        for result in await rule.validate(context):
            results.append(
                {
                    "rule_id": result.rule_id,
                    "severity": str(result.severity),
                    "passed": result.passed,
                    "message": result.message,
                    "element_ref": result.element_ref,
                    "suggestion": result.suggestion,
                }
            )
    return {"package_id": str(package_id), "passed": all(r["passed"] for r in results), "results": results}


def _public_headers(response: Response) -> None:
    # The URL carries the credential: keep answers out of caches and indexes.
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"


@router.get("/bid-portal/{token}/", response_model=BidPortalView)
async def bid_portal_view(
    token: str,
    request: Request,
    response: Response,
    session: SessionDep,
) -> BidPortalView:
    """Public: the bill to price, the package facts and the bidder's own draft.

    No login. Unknown token 404, revoked or expired 410, each with a bare code.
    """
    enforce_rate_limit(request, write=False)
    _public_headers(response)
    return await _get_bid_portal(session).public_view(token)


@router.get("/bid-portal/{token}/logo/")
async def bid_portal_logo(token: str, request: Request, session: SessionDep) -> Response:
    """Public: the issuing company's document logo, 404 when it has none."""
    enforce_rate_limit(request, write=False)
    found = await _get_bid_portal(session).logo(token)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no_logo")
    content, media_type = found
    response = Response(content=content, media_type=media_type)
    _public_headers(response)
    # An SVG opened on its own must not run anything.
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.put("/bid-portal/{token}/draft/", response_model=BidPortalView)
async def bid_portal_save_draft(
    token: str,
    body: BidPortalPricesRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> BidPortalView:
    """Public: save the bidder's unit prices without submitting."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    return await _get_bid_portal(session).save_draft(token, body)


@router.post("/bid-portal/{token}/submit/", response_model=BidPortalView)
async def bid_portal_submit(
    token: str,
    body: BidPortalPricesRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> BidPortalView:
    """Public: submit the bid. The link is read-only afterwards."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    return await _get_bid_portal(session).submit(token, body)


# ── Exchange: bill unchanged, award file, offer files, request documents ────


def _award_exchange(session: SessionDep) -> AwardExchangeService:
    return AwardExchangeService(session)


@router.get("/packages/{package_id}/bill-source/", response_model=BillSourceState)
async def get_package_bill_source(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> BillSourceState:
    """The file the package's bill was imported from, and whether the bill still matches it."""
    package = await _verify_package_owner(service, session, package_id, user_id)
    return await _award_exchange(session).bill_source_state(package)  # type: ignore[arg-type]


@router.get("/packages/{package_id}/export/gaeb-x86/")
async def export_package_gaeb_x86(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    bid_id: uuid.UUID | None = Query(default=None),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> StreamingResponse:
    """Download the award file (GAEB X86): the bill as imported with the awarded unit prices.

    409 ``bill_changed_since_import`` lists what differs from the imported file;
    422 ``x86_unpriced_lines`` lists lines the bid left unpriced. The file is
    also filed with the project's documents.
    """
    package = await _verify_package_owner(service, session, package_id, user_id)
    xml, filename, _ = await _award_exchange(session).build_x86(package, bid_id, actor_id=user_id)  # type: ignore[arg-type]
    return StreamingResponse(
        iter([xml]),
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": attachment_disposition(filename)},
    )


@router.get("/packages/{package_id}/bid-files/", response_model=BidFileListResponse)
async def list_package_bid_files(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> BidFileListResponse:
    """Files the bidders uploaded through their links, newest first."""
    await _verify_package_owner(service, session, package_id, user_id)
    rows = await _award_exchange(session).list_files(package_id)
    return BidFileListResponse(items=rows, total=len(rows), limit=max(len(rows), 1))


@router.get("/packages/{package_id}/bid-files/{file_id}/download/")
async def download_package_bid_file(
    package_id: uuid.UUID,
    file_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> Response:
    """One file a bidder uploaded, as an attachment."""
    import asyncio
    from pathlib import Path

    from app.core.storage import is_within_safe_root, module_uploads_dir

    await _verify_package_owner(service, session, package_id, user_id)
    row = await _award_exchange(session).bid_file(package_id, file_id)
    root = module_uploads_dir("tendering").resolve()
    path = Path(row.file_path).resolve()
    if not is_within_safe_root(path, extra_roots=[root]) or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid file not found")
    content = await asyncio.to_thread(path.read_bytes)
    response = Response(content=content, media_type=row.mime_type or "application/octet-stream")
    response.headers["Content-Disposition"] = attachment_disposition(row.file_name)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.get("/packages/{package_id}/documents/", response_model=PackageDocumentListResponse)
async def list_package_documents(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> PackageDocumentListResponse:
    """Project documents sent out with the package (drawings, specifications, conditions)."""
    package = await _verify_package_owner(service, session, package_id, user_id)
    rows = await _award_exchange(session).list_package_documents(package)  # type: ignore[arg-type]
    return PackageDocumentListResponse(items=rows, total=len(rows), limit=max(len(rows), 1))


@router.post("/packages/{package_id}/documents/", response_model=list[PackageDocumentResponse])
async def attach_package_documents(
    package_id: uuid.UUID,
    body: PackageDocumentsAttach,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> list[PackageDocumentResponse]:
    """Attach documents of the package's project; bidders download them through their links."""
    package = await _verify_package_owner(service, session, package_id, user_id)
    return await _award_exchange(session).attach_documents(package, body.document_ids, user_id)  # type: ignore[arg-type]


@router.delete("/packages/{package_id}/documents/{link_id}/", status_code=status.HTTP_204_NO_CONTENT)
async def detach_package_document(
    package_id: uuid.UUID,
    link_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> Response:
    """Stop sending a document with the package; the document itself stays."""
    package = await _verify_package_owner(service, session, package_id, user_id)
    await _award_exchange(session).detach_document(package, link_id)  # type: ignore[arg-type]
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/bid-portal/{token}/x84/check/", response_model=X84ImportPreview)
async def bid_portal_x84_check(
    token: str,
    request: Request,
    response: Response,
    session: SessionDep,
    file: UploadFile = File(...),
) -> X84ImportPreview:
    """Public: match a priced GAEB X84 against the bill of this link; nothing is stored."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    content = await file.read(MAX_X84_BYTES + 1)
    return await BidderExchangeService(session).check_x84(token, file.filename or "", content)


@router.post("/bid-portal/{token}/x84/", response_model=BidPortalView)
async def bid_portal_x84_submit(
    token: str,
    request: Request,
    response: Response,
    session: SessionDep,
    file: UploadFile = File(...),
    notes: str = Form(default=""),
) -> BidPortalView:
    """Public: submit the bid from a priced X84; 422 with every mismatch when a line does not fit the bill."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    content = await file.read(MAX_X84_BYTES + 1)
    return await BidderExchangeService(session).submit_x84(token, file.filename or "", content, notes)


@router.post("/bid-portal/{token}/files/", response_model=BidPortalView)
async def bid_portal_upload_file(
    token: str,
    request: Request,
    response: Response,
    session: SessionDep,
    file: UploadFile = File(...),
    kind: str = Form(default="attachment"),
    valid_until: str = Form(default="", max_length=32),
) -> BidPortalView:
    """Public: upload the offer PDF, an insurance certificate or an attachment, filed with the project documents.

    ``valid_until`` (ISO date) is read for an insurance certificate only.
    """
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    content = await file.read(MAX_BIDDER_FILE_BYTES + 1)
    return await BidderExchangeService(session).upload(token, kind, file.filename or "", content, valid_until)


@router.delete("/bid-portal/{token}/files/{file_id}/", response_model=BidPortalView)
async def bid_portal_remove_file(
    token: str, file_id: uuid.UUID, request: Request, response: Response, session: SessionDep
) -> BidPortalView:
    """Public: take out a file this link's firm uploaded, until it submits; 404 for any other file."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    return await BidderExchangeService(session).remove_file(token, file_id)


@router.post("/bid-portal/{token}/decline/", response_model=BidPortalView)
async def bid_portal_decline(
    token: str,
    body: BidPortalDeclineRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> BidPortalView:
    """Public: the firm will not bid, with its reason."""
    enforce_rate_limit(request, write=True)
    _public_headers(response)
    return await BidderExchangeService(session).decline(token, body.reason)


@router.get("/bid-portal/{token}/documents/{link_id}/")
async def bid_portal_document(token: str, link_id: uuid.UUID, request: Request, session: SessionDep) -> Response:
    """Public: one request document of this link's package, as an attachment; 404 for any other."""
    import asyncio

    enforce_rate_limit(request, write=False)
    path, name, media_type = await BidderExchangeService(session).document_file(token, link_id)
    content = await asyncio.to_thread(path.read_bytes)
    response = Response(content=content, media_type=media_type)
    _public_headers(response)
    response.headers["Content-Disposition"] = attachment_disposition(name)
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ── Addenda Endpoints ────────────────────────────────────────────────────────


@router.get("/packages/{package_id}/addenda/", response_model=list[AddendumResponse])
async def list_package_addenda(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.addendum.read")),
) -> list[AddendumResponse]:
    """List a package's addenda (mid-tender clarifications), oldest first."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.list_addenda(package_id)


@router.post(
    "/packages/{package_id}/addenda/",
    response_model=AddendumResponse,
    status_code=201,
)
async def create_package_addendum(
    package_id: uuid.UUID,
    data: AddendumCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.addendum.create")),
) -> AddendumResponse:
    """Create a new draft addendum on a package."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await service.create_addendum(package_id, data)


@router.post("/packages/{package_id}/scope/", response_model=ScopeChangeResponse)
async def change_package_scope(
    package_id: uuid.UUID,
    data: ScopeChangeRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> ScopeChangeResponse:
    """Add bill lines or resources to a package, or take them out.

    A draft package changes at once. For an issued one the change is written
    down as a draft addendum and takes effect when that is published.
    """
    from app.modules.tendering.scope_edit import ISSUED_STATES, ScopeEditor

    await _verify_package_owner(service, session, package_id, user_id, payload)
    if (await service.get_package(package_id)).status in ISSUED_STATES:
        await RequirePermission("tendering.addendum.create")(payload)

    def picks(lines: list) -> dict[str, frozenset[str] | None]:
        return {str(x.position_id): frozenset(x.component_keys) if x.component_keys else None for x in lines}

    done = await ScopeEditor(session).change(package_id, picks(data.add), picks(data.remove), user_id=user_id)
    return ScopeChangeResponse(
        package_id=package_id,
        added=done.added,
        removed=done.removed,
        addendum_id=done.addendum_id,
        revision_no=done.revision_no,
    )


@router.delete("/addenda/{addendum_id}/", status_code=204)
async def discard_package_addendum(
    addendum_id: str,
    user_id: CurrentUserId,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.addendum.create")),
) -> None:
    """Drop a draft addendum. A published one stays (409)."""
    scope = await _caller_scope_project_ids(session, user_id)
    package, _entry, _idx = await service.find_addendum_package(addendum_id, scope)
    await verify_project_access(package.project_id, user_id, session)
    await service.discard_addendum(package, addendum_id, user_id)


@router.post("/addenda/{addendum_id}/publish/", response_model=AddendumResponse)
async def publish_package_addendum(
    addendum_id: str,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.addendum.publish")),
) -> AddendumResponse:
    """Publish a draft addendum so bidders can acknowledge it."""
    scope = await _caller_scope_project_ids(session, user_id)
    package, _entry, _idx = await service.find_addendum_package(addendum_id, scope)
    await verify_project_access(package.project_id, user_id, session)
    return await service.publish_addendum(package, addendum_id, user_id)


@router.post("/addenda/{addendum_id}/acknowledge/", response_model=AddendumResponse)
async def acknowledge_package_addendum(
    addendum_id: str,
    data: AddendumAcknowledgeRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.addendum.acknowledge")),
) -> AddendumResponse:
    """Record a bidder's acknowledgement of a published addendum."""
    scope = await _caller_scope_project_ids(session, user_id)
    package, _entry, _idx = await service.find_addendum_package(addendum_id, scope)
    await verify_project_access(package.project_id, user_id, session)
    return await service.acknowledge_addendum(package, addendum_id, data.bidder_id, user_id)


# ── Bid Leveling Endpoints ─────────────────────────────────────────────────────


@router.get(
    "/packages/{package_id}/leveling-matrix/",
    response_model=LevelingMatrixResponse,
)
async def get_leveling_matrix(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.leveling.read")),
) -> LevelingMatrixResponse:
    """Return the bid-leveling matrix (reference BOQ lines × bids)."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="leveling")
    return await service.get_leveling_matrix(package_id)


@router.post(
    "/packages/{package_id}/level-bids/",
    response_model=LevelBidsResponse,
)
async def level_package_bids(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.leveling.run")),
) -> LevelBidsResponse:
    """Run bid leveling across a package's bids and return the rollup."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="leveling_run")
    return await service.level_bids(package_id)


# ── Award record (Vergabevermerk) ─────────────────────────────────────────────
# Guarded exactly like the neighbouring package routes: the declared permission
# plus ``_verify_package_owner``, which loads the package and then runs
# ``verify_project_access`` (owner + admin + team, 404 on both missing and
# denied). Reading the record is a read of the package, and writing a statement
# into it is an update of the package, so the existing ``tendering.read`` and
# ``tendering.update`` permissions are the right ones; the record is not a
# separate object with a separate right.


@router.get("/packages/{package_id}/award-record/", response_model=AwardRecordResponse)
async def get_award_record(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> AwardRecordResponse:
    """The written record of the award procedure, at whatever stage it stands.

    Assembled from the procedure itself rather than from anything retyped, and
    readable from the first day: the sections the procedure already owes and
    that nothing has answered are returned as gaps rather than left blank.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="award_record")
    return await service.award_record(package_id)


@router.post("/packages/{package_id}/award-record/notes/", response_model=AwardRecordResponse, status_code=201)
async def record_award_record_note(
    package_id: uuid.UUID,
    data: AwardRecordNoteCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> AwardRecordResponse:
    """Write one statement into the record and return the record as it now reads.

    Only the statements a person has to make are accepted here: which procedure
    type was chosen and why, the award criteria, the ground for excluding a bid,
    and why the winning bid won. Everything else the record states comes from
    the procedure. Statements are append-only, so writing a section again
    supersedes the earlier statement instead of erasing it.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="award_record_note")
    return await service.record_award_note(package_id, data, actor_id=user_id)


@router.get("/packages/{package_id}/award-record/pdf/")
async def export_award_record_pdf(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> StreamingResponse:
    """Download the award record as a PDF for filing.

    Reuses the module's PDF stack (reportlab, via ``pdf_documents.py``) so the
    record matches the award and rejection letters. Available at every stage,
    with the still-open points printed, because a record that could only be
    exported once the award was made would be the reconstruction after the fact
    that the rule exists to prevent.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="award_record_pdf")
    try:
        pdf_bytes, filename = await service.build_award_record_pdf(package_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to generate award record for package %s", package_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate award record",
        )
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": attachment_disposition(filename),
            # Every tendering document on this router is written in English:
            # pdf_documents.py holds its labels as English literals and takes no
            # locale from anywhere. Saying so is not a limitation we are adding,
            # it is the one we already have. Without this line the
            # Accept-Language middleware labels these bytes with whatever the
            # reader asked for, so a bidder who set the interface to French
            # receives an English document declared French, and neither the
            # browser nor an archive can tell that it is a fallback.
            "Content-Language": "en",
        },
    )


# ── Export Endpoints ──────────────────────────────────────────────────────────


@router.get("/packages/{package_id}/export/pdf/")
async def export_tender_pdf(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> StreamingResponse:
    """Export tender package with bid comparison as a PDF report.

    Generates a simple text-based PDF using only the Python standard library
    so that no extra dependencies (reportlab, etc.) are required.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    await SealedTenderService(session).ensure_open(package_id, user_id=user_id, what="tender_pdf")
    package = await service.get_package(package_id)
    comparison = await service.compare_bids(package_id)

    # ── Build a minimal valid PDF in memory ──────────────────────────────
    buf = io.BytesIO()

    def _w(s: str) -> None:
        buf.write(s.encode("latin-1", errors="replace"))

    offsets: list[int] = []

    def _obj() -> int:
        idx = len(offsets) + 1
        offsets.append(buf.tell())
        _w(f"{idx} 0 obj\n")
        return idx

    # Build page content lines
    lines: list[str] = []
    lines.append(f"Tender Package: {package.name}")
    lines.append(f"Status: {package.status}")
    country = await _project_country(session, package.project_id)
    deadline_day = parse_sheet_date(package.deadline, country) if package.deadline else None
    deadline = format_date(deadline_day, country) if deadline_day else (package.deadline or "N/A")
    lines.append(f"Deadline: {deadline}")
    lines.append(f"Generated: {format_timestamp(datetime.now(UTC), country)}")
    lines.append("")
    lines.append(f"Budget Total: {comparison.budget_total:,.2f}")
    lines.append(f"Number of Bids: {comparison.bid_count}")
    lines.append("")

    if comparison.bid_totals:
        lines.append("--- Bid Summary ---")
        for bt in comparison.bid_totals:
            company = bt.get("company_name", "Unknown")
            total = bt.get("total", 0)
            currency = bt.get("currency", "")
            dev = bt.get("deviation_pct", 0)
            sign = "+" if dev >= 0 else ""
            tail = f"{currency} " if currency else ""
            lines.append(f"  {company}: {total:,.2f} {tail}({sign}{dev}%)")
        lines.append("")

    if comparison.rows:
        lines.append("--- Position Comparison ---")
        for row in comparison.rows[:50]:  # Limit to first 50 rows for PDF size
            lines.append(
                f"  {row.description[:60]:<60s}  "
                f"{row.budget_quantity:>10.2f} {row.unit:<5s}  "
                f"Budget: {row.budget_total:>12,.2f}"
            )

    # Encode content stream
    y = 750
    stream_lines: list[str] = []
    stream_lines.append("BT")
    stream_lines.append("/F1 10 Tf")
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_lines.append(f"1 0 0 1 50 {y} Tm")
        stream_lines.append(f"({safe}) Tj")
        y -= 14
        if y < 50:
            break
    stream_lines.append("ET")
    stream_content = "\n".join(stream_lines)

    # Header
    _w("%PDF-1.4\n")

    # Object layout: 1=Catalog, 2=Pages, 3=Page, 4=Stream, 5=Font
    # Catalog (obj 1)
    _obj()
    _w("<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")

    # Pages (obj 2)
    _obj()
    _w("<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")

    # Page (obj 3) - references stream (4) and font (5)
    _obj()
    _w(
        "<< /Type /Page /Parent 2 0 R "
        "/MediaBox [0 0 612 792] "
        "/Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> "
        ">>\nendobj\n"
    )

    # Stream (obj 4)
    _obj()
    _w(f"<< /Length {len(stream_content)} >>\nstream\n{stream_content}\nendstream\nendobj\n")

    # Font (obj 5)
    _obj()
    _w("<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>\nendobj\n")

    # Cross-reference table
    xref_offset = buf.tell()
    _w("xref\n")
    _w(f"0 {len(offsets) + 1}\n")
    _w("0000000000 65535 f \n")
    for off in offsets:
        _w(f"{off:010d} 00000 n \n")

    _w("trailer\n")
    _w(f"<< /Size {len(offsets) + 1} /Root 1 0 R >>\n")
    _w("startxref\n")
    _w(f"{xref_offset}\n")
    _w("%%EOF\n")

    buf.seek(0)
    filename = f"tender_{package.name.replace(' ', '_')}_{package_id.hex[:8]}.pdf"

    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={
            # RFC 6266 - a package name with non-Latin-1 chars would otherwise 500
            # while the ASGI server encodes this header.
            "Content-Disposition": attachment_disposition(filename),
            # English, and this page can hold nothing else: the stream above is
            # a single Courier byte stream written through latin-1, so the
            # document could not carry another script even if the labels were
            # translated. The declaration is therefore about the page as it is
            # built rather than a placeholder for a locale that might arrive.
            "Content-Language": "en",
        },
    )


async def _letter_response(
    kind: str,
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    user_id: str,
    payload: dict,
    session: Any,
    service: TenderingService,
    text: Any = None,
) -> StreamingResponse:
    """Build an award letter or rejection notice, optionally from one-off wording."""
    from app.modules.tendering.letter_texts import AWARD_KEY as AWARD_LETTER_KEY
    from app.modules.tendering.letter_texts import REJECTION_KEY as REJECTION_LETTER_KEY

    award = kind == "award"
    await SealedTenderService(session).ensure_open(
        package_id, user_id=user_id, what="award_letter" if award else "rejection_letter"
    )
    if text is not None:
        from app.core.letter_templates import check_text
        from app.modules.letter_templates.service import require_template

        template = require_template(AWARD_LETTER_KEY if award else REJECTION_LETTER_KEY)
        errors = [i.__dict__ for i in check_text(template, text) if i.severity == "error"]
        if errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"message": "Letter text has errors", "issues": errors},
            )
    build = service.build_award_letter_pdf if award else service.build_rejection_letter_pdf
    try:
        pdf_bytes, filename = await build(package_id, bid_id, text)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to generate %s letter for package %s bid %s", kind, package_id, bid_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate award letter" if award else "Failed to generate rejection notice",
        )
    package = await service.get_package(package_id)
    from app.modules.doc_templates.service import log_letter_issue

    await log_letter_issue(
        session,
        AWARD_LETTER_KEY if award else REJECTION_LETTER_KEY,
        str(bid_id),
        package.project_id,
        service.last_letter_language,
        user_id,
        wording=service.last_letter_wording,
    )
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": attachment_disposition(filename),
            # The letter is written in the project's language, and this names it.
            "Content-Language": service.last_letter_language,
        },
    )


@router.get("/packages/{package_id}/bids/{bid_id}/award-letter/pdf/")
async def export_award_letter_pdf(
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> StreamingResponse:
    """Download a PDF letter of award, worded by the resolved letter template.

    Money is rendered Decimal-correct. Tenant-scoped via project access on the package.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _letter_response("award", package_id, bid_id, user_id, payload, session, service)


@router.post("/packages/{package_id}/bids/{bid_id}/award-letter/pdf/")
async def export_award_letter_pdf_with_text(
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    body: LetterTextIn,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> StreamingResponse:
    """The award letter with one-off wording for this letter only; the template is unchanged."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _letter_response("award", package_id, bid_id, user_id, payload, session, service, body.to_text())


@router.get("/packages/{package_id}/bids/{bid_id}/rejection-letter/pdf/")
async def export_rejection_letter_pdf(
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> StreamingResponse:
    """Download a PDF rejection notice, worded by the resolved letter template.

    The awarded sum is shown only when the package opted in and it shares the
    rejected bid's currency. Tenant-scoped via project access on the package.
    """
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _letter_response("rejection", package_id, bid_id, user_id, payload, session, service)


@router.post("/packages/{package_id}/bids/{bid_id}/rejection-letter/pdf/")
async def export_rejection_letter_pdf_with_text(
    package_id: uuid.UUID,
    bid_id: uuid.UUID,
    body: LetterTextIn,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> StreamingResponse:
    """The rejection notice with one-off wording for this letter only."""
    await _verify_package_owner(service, session, package_id, user_id, payload)
    return await _letter_response("rejection", package_id, bid_id, user_id, payload, session, service, body.to_text())


# ── Project Intelligence (RFC 25) ───────────────────────────────────────────


@router.get(
    "/bid-analysis/",
    response_model=BidAnalysisResponse,
    summary="Bid vendor concentration + outlier + spread (RFC 25)",
)
async def get_bid_analysis(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project scope"),
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> BidAnalysisResponse:
    """Cross-package bid analysis for the Estimation Dashboard."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_bid_analysis(project_id)


# ── Sealed submission mode ───────────────────────────────────────────────────


@router.put("/packages/{package_id}/submission-mode/", response_model=PackageResponse)
async def set_submission_mode(
    package_id: uuid.UUID,
    data: SubmissionModeUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.sealed.manage")),
) -> PackageResponse:
    """Switch a package between informal and sealed submissions (before any bid arrives)."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    sealing = await SealedTenderService(session).set_mode(
        package,  # type: ignore[arg-type]
        data.mode,
        dual_opening=data.dual_opening,
        user_id=user_id,
    )
    return _package_to_response(await service.get_package(package_id), sealing)


@router.get("/packages/{package_id}/sealed/", response_model=SealedStatusResponse)
async def get_sealed_status(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> SealedStatusResponse:
    """Sealed state on the server clock, with who submitted and when (never what)."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    return SealedStatusResponse(**await SealedTenderService(session).status_view(package))  # type: ignore[arg-type]


@router.post("/packages/{package_id}/sealed/open/", response_model=SealedStatusResponse)
async def open_sealed_bids(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.sealed.open")),
) -> SealedStatusResponse:
    """One opening step after the deadline; a two-person opening needs a second, different user."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    sealed = SealedTenderService(session)
    sealing = await sealed.open(package, str(user_id))  # type: ignore[arg-type]
    if sealing.opened_at is not None:
        from app.modules.tendering.service import _safe_publish

        await _safe_publish("tendering.sealed.opened", {"package_id": str(package_id)}, source_module="oe_tendering")
    return SealedStatusResponse(**await sealed.status_view(package))  # type: ignore[arg-type]


@router.get("/packages/{package_id}/sealed/validation/")
async def validate_sealed_package(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict:
    """Run the ``tendering_sealed`` rule set over the package."""
    from app.core.validation.engine import ValidationContext, rule_registry
    from app.modules.tendering.validators import SEALED_RULE_SET

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    data = await SealedTenderService(session).validation_payload(package)  # type: ignore[arg-type]
    context = ValidationContext(data=data, project_id=str(package.project_id), metadata={"locale": get_locale()})  # type: ignore[attr-defined]
    results = []
    for rule in rule_registry.get_rules_for_sets([SEALED_RULE_SET]):
        for result in await rule.validate(context):
            results.append(
                {
                    "rule_id": result.rule_id,
                    "severity": str(result.severity),
                    "passed": result.passed,
                    "message": result.message,
                    "element_ref": result.element_ref,
                    "suggestion": result.suggestion,
                }
            )
    return {"package_id": str(package_id), "passed": all(r["passed"] for r in results), "results": results}


@router.get("/bids/{bid_id}/integrity/", response_model=BidIntegrityResponse)
async def check_bid_integrity(
    bid_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> BidIntegrityResponse:
    """Recompute the SHA-256 of a bid's stored content and compare it with its receipt."""
    bid = await _verify_bid_access(service, session, bid_id, user_id, payload)
    return BidIntegrityResponse(**await SealedTenderService(session).verify(bid, user_id))  # type: ignore[arg-type]


# ── Package header, rejections in bulk, filing the award ────────────────────


@router.get("/packages/{package_id}/header/", response_model=PackageHeaderResponse)
async def get_package_header(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> PackageHeaderResponse:
    """Company, trade, cost line, dates and roles of the package, with the company letters are issued in."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    return await award_flow.read_header(session, package)  # type: ignore[arg-type]


@router.put("/packages/{package_id}/header/", response_model=PackageHeaderResponse)
async def put_package_header(
    package_id: uuid.UUID,
    body: PackageHeaderUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.update")),
) -> PackageHeaderResponse:
    """Set the header fields sent; company and cost line are fixed once the package is awarded."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    await award_flow.write_header(session, package, body)  # type: ignore[arg-type]
    return await award_flow.read_header(session, package)  # type: ignore[arg-type]


@router.get("/packages/{package_id}/rejections/", response_model=RejectionsPreview)
async def preview_rejections(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> RejectionsPreview:
    """Who gets a rejection letter, and who was already told."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    return await award_flow.rejection_preview(session, package)  # type: ignore[arg-type]


@router.post(
    "/packages/{package_id}/rejections/send/",
    response_model=RejectionsSendResponse,
    dependencies=[Depends(refuse_demo_mail)],
)
async def send_rejections(
    package_id: uuid.UUID,
    body: RejectionsSendRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> RejectionsSendResponse:
    """Email every pending rejected bidder its letter and file each letter in project documents."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    return await award_flow.send_rejections(service, package, body.bid_ids, actor_id=user_id)  # type: ignore[arg-type]


@router.post("/packages/{package_id}/award-documents/file/", response_model=AwardFilingResponse)
async def file_award_documents(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.distribute")),
) -> AwardFilingResponse:
    """File the contract draft, award record and award letter as project documents, each once."""
    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    return await award_flow.file_award_documents(service, package, actor_id=user_id)  # type: ignore[arg-type]


@router.get("/packages/{package_id}/award/validation/")
async def validate_package_award(
    package_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: TenderingService = Depends(_get_service),
    _perm: None = Depends(RequirePermission("tendering.read")),
) -> dict:
    """Run the ``tendering_award`` rule set: issuing company named, losers told."""
    from app.core.validation.engine import ValidationContext, rule_registry  # noqa: PLC0415
    from app.modules.tendering.validators import ENTITY_AWARD_RULE_SET  # noqa: PLC0415

    package = await _verify_package_owner(service, session, package_id, user_id, payload)
    data = await award_flow.award_validation_payload(session, package)  # type: ignore[arg-type]
    context = ValidationContext(data=data, project_id=str(package.project_id), metadata={"locale": get_locale()})  # type: ignore[attr-defined]
    results = [
        {
            "rule_id": r.rule_id,
            "severity": str(r.severity),
            "passed": r.passed,
            "message": r.message,
            "element_ref": r.element_ref,
            "suggestion": r.suggestion,
        }
        for rule in rule_registry.get_rules_for_sets([ENTITY_AWARD_RULE_SET])
        for r in await rule.validate(context)
    ]
    return {"package_id": str(package_id), "passed": all(r["passed"] for r in results), "results": results}


# Clarifications, timeline, addenda validation and the bidder-side addenda routes.
from app.modules.tendering.addenda_router import router as _addenda_router  # noqa: E402

router.include_router(_addenda_router)

# Award terms, negotiation rounds and the bidder gate.
from app.modules.tendering.award_router import router as _award_router  # noqa: E402

router.include_router(_award_router)

# Price round tools: workbook return, drawing excerpts, reminders and awards by section.
from app.modules.tendering.bid_tools_router import router as _bid_tools_router  # noqa: E402

router.include_router(_bid_tools_router)
