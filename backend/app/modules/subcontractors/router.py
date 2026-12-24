# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠HTTP API for the subcontractors module.

Mounted at /api/v1/subcontractors/. All endpoints require an authenticated
user and module-level permissions registered in :mod:`permissions`.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from app.core.content_disposition import attachment_disposition
from app.core.file_signature import (
    ALLOWED_DOCUMENT_TYPES,
    SIGNATURE_BYTES_REQUIRED,
    FileSignatureMismatch,
    mime_for_signature,
)
from app.core.file_signature import require as require_signature
from app.core.i18n import t
from app.core.storage import module_uploads_dir
from app.core.valuation_grid import ValuationGridResponse, ValuationNote
from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.contracts.schemas import (
    HakedisLineInput,
    HakedisOptionsInput,
    HakedisResponse,
    HakedisTaxesInput,
)
from app.modules.subcontractors.change_chain import (
    MarkBilled,
    OwnerChangeChainResponse,
    SovChangeLine,
    SovChangeLineListResponse,
    SpawnFromOwnerChange,
    SubcontractChangeCreate,
    SubcontractChangeDecision,
    SubcontractChangeListResponse,
    SubcontractChangeResponse,
    SubcontractChangeService,
    SubcontractChangeUpdate,
)
from app.modules.subcontractors.models import LienWaiver, SubcontractDocument
from app.modules.subcontractors.repository import PrimeContractReader
from app.modules.subcontractors.schemas import (
    AgreementCreate,
    AgreementDocumentListResponse,
    AgreementDocumentResponse,
    AgreementResponse,
    AgreementUpdate,
    AwardEligibility,
    BlockRequest,
    CertificateCreate,
    CertificateResponse,
    CertificateUpdate,
    ClaimSubRollupResponse,
    DismissTwinRequest,
    DocumentPolicy,
    DocumentPolicyResponse,
    ExpiryAlert,
    IncludePaymentApplicationsRequest,
    InsuranceExpiryEntry,
    InsuranceOverrideRequest,
    InsuranceOverrideView,
    LienWaiverFormFields,
    LienWaiverListResponse,
    LienWaiverResponse,
    MonthlyRatingComputeRequest,
    PayAppStatementResponse,
    PaymentApplicationCreate,
    PaymentApplicationFinanceApproval,
    PaymentApplicationLineListResponse,
    PaymentApplicationLineQuantities,
    PaymentApplicationLineResponse,
    PaymentApplicationLineUpdate,
    PaymentApplicationResponse,
    PaymentApplicationUpdate,
    PaymentInsuranceStatus,
    PaymentReleaseCheck,
    PrequalificationCreate,
    PrequalificationResponse,
    PrequalificationUpdate,
    PrequalRequest,
    PrequalView,
    ProgressSuggestionResponse,
    ProjectInsuranceDashboard,
    RatingCreate,
    RatingResponse,
    RequiredDocumentStatus,
    RetentionLedgerEntryResponse,
    RetentionReleasePayload,
    SOVSummaryResponse,
    StatementPreviewRequest,
    SubcontractorContactCreate,
    SubcontractorContactResponse,
    SubcontractorContactUpdate,
    SubcontractorCreate,
    SubcontractorDashboard,
    SubcontractorInsuranceStatus,
    SubcontractorListResponse,
    SubcontractorResponse,
    SubcontractorUpdate,
    SuggestedClaimLinesResponse,
    TaxIdValidationRequest,
    TaxIdValidationResponse,
    UnlinkedTwinListResponse,
    UnlinkedTwinResponse,
    VendorEligibility,
    WorkPackageCreate,
    WorkPackageResponse,
    WorkPackageUpdate,
)
from app.modules.subcontractors.service import (
    SubcontractorService,
    register_payment_application_as_tax_source,
    validate_tax_id,
)

logger = logging.getLogger(__name__)

# Cap upload bytes - 10 MiB is well above any realistic lien waiver scan
# (typical 1-2 pages PDF / phone photo) and below the proxy default.
LIEN_WAIVER_MAX_BYTES: int = 50 * 1024 * 1024

# Per-subcontractor folder under uploads/. Mirrors the per-module
# convention used elsewhere (punchlist/photos, geo_hub/rasters, …).
# Anchored on the platform data dir so waivers land in one place regardless of
# the directory the process was started in.
LIEN_WAIVERS_DIR: Path = module_uploads_dir("subcontractors", "lien_waivers")

router = APIRouter(tags=["subcontractors"])


def _service(session: SessionDep) -> SubcontractorService:
    return SubcontractorService(session)


async def _verify_agreement_project(
    agreement_id: uuid.UUID,
    user_id: str,
    session: SessionDep,
    svc: SubcontractorService,
) -> None:
    """Look up the parent agreement and gate by its (required) project_id."""
    agreement = await svc.agreements.get_by_id(agreement_id)
    if agreement is None or agreement.project_id is None:
        return
    await verify_project_access(agreement.project_id, user_id, session)


async def _verify_work_package_project(
    work_package_id: uuid.UUID,
    user_id: str,
    session: SessionDep,
    svc: SubcontractorService,
) -> None:
    """Look up wp → agreement → project_id and verify."""
    wp = await svc.work_packages.get_by_id(work_package_id)
    if wp is None:
        return
    await _verify_agreement_project(wp.agreement_id, user_id, session, svc)


async def _verify_payment_application_project(
    payment_id: uuid.UUID,
    user_id: str,
    session: SessionDep,
    svc: SubcontractorService,
) -> None:
    """Look up payment → agreement → project_id and verify."""
    pa = await svc.payments.get_by_id(payment_id)
    if pa is None:
        return
    await _verify_agreement_project(pa.agreement_id, user_id, session, svc)


async def _verify_claim_project(
    claim_id: uuid.UUID,
    user_id: str,
    session: SessionDep,
) -> None:
    """Gate a GC-claim rollup route by the project of the claim's contract.

    404 when the claim or its contract is missing: unlike the subcontractor
    lookups above, there is nothing for the route to do without them.
    """
    reader = PrimeContractReader(session)
    claim = await reader.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Progress claim not found")
    contract = await reader.get_contract(claim.contract_id)
    if contract is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contract not found")
    await verify_project_access(contract.project_id, user_id, session)


# ── Subcontractors ──────────────────────────────────────────────────────


@router.get("/subcontractors/", response_model=SubcontractorListResponse)
async def list_subcontractors(
    session: SessionDep,
    _user: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    prequalification_status: str | None = Query(default=None),
    trade_category: str | None = Query(default=None),
    active_only: bool = Query(default=True),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SubcontractorListResponse:
    """List one page of subcontractors with optional status / trade filters.

    The repository has counted the matching set since it was written and the
    count was discarded here, so five surfaces - the register, the contracts
    picker, the timesheet editor, the tender invite list and the bid package
    list - were handed at most `limit` rows with nothing to say whether that was
    the yard or the start of it.
    """
    svc = SubcontractorService(session)
    rows, total = await svc.subs.list_all(
        offset=offset,
        limit=limit,
        prequalification_status=prequalification_status,
        trade_category=trade_category,
        active_only=active_only,
    )
    return SubcontractorListResponse(
        items=[SubcontractorResponse.model_validate(r) for r in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/subcontractors/", response_model=SubcontractorResponse, status_code=201)
async def create_subcontractor(
    data: SubcontractorCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> SubcontractorResponse:
    """Create a new subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.create_subcontractor(data, user_id=user_id)
    return SubcontractorResponse.model_validate(entity)


@router.get("/subcontractors/{sub_id}", response_model=SubcontractorResponse)
async def get_subcontractor(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SubcontractorResponse:
    """Return a single subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.get_subcontractor(sub_id)
    return SubcontractorResponse.model_validate(entity)


@router.patch("/subcontractors/{sub_id}", response_model=SubcontractorResponse)
async def update_subcontractor(
    sub_id: uuid.UUID,
    data: SubcontractorUpdate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractorResponse:
    """Update a subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.update_subcontractor(sub_id, data)
    return SubcontractorResponse.model_validate(entity)


@router.delete("/subcontractors/{sub_id}", status_code=204)
async def delete_subcontractor(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Delete a subcontractor."""
    svc = SubcontractorService(session)
    await svc.delete_subcontractor(sub_id)


@router.get(
    "/subcontractors/{sub_id}/dashboard",
    response_model=SubcontractorDashboard,
)
async def subcontractor_dashboard(
    sub_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SubcontractorDashboard:
    """Return aggregated stats for a single subcontractor.

    A subcontractor is shared across projects, so its agreement figures count
    only the projects the caller can open, as the agreement list does.
    """
    svc = SubcontractorService(session)
    return await svc.dashboard(sub_id, visible_project_ids=await accessible_project_ids(session, user_id))


@router.get(
    "/subcontractors/{sub_id}/award-eligibility",
    response_model=AwardEligibility,
)
async def subcontractor_award_eligibility(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> AwardEligibility:
    """Report whether a subcontractor may be awarded live work (TOP-30 #20).

    Lets the UI show a prequalification banner before anyone tries to activate
    an agreement, instead of only learning about the block on a 409.
    """
    svc = SubcontractorService(session)
    result = await svc.subcontractor_award_eligibility(sub_id)
    return AwardEligibility(
        subcontractor_id=sub_id,
        awardable=not result.blocked,
        reasons=result.reasons,
        details=result.details,
        insurance_status=result.insurance_status,
    )


@router.get(
    "/vendors/by-contact/{contact_id}/eligibility",
    response_model=VendorEligibility,
)
async def vendor_eligibility_by_contact(
    contact_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> VendorEligibility:
    """Resolve a PO vendor's prequalification / block status (TOP-30 #20).

    Procurement POs carry a CRM ``vendor_contact_id``, not a subcontractor
    id. This endpoint maps that contact to the linked subcontractor and
    returns the award-eligibility verdict so the procurement PO-row badge
    and the create/issue gate can warn on non-prequalified vendors and
    hard-block vendors that are flagged ``is_blocked``. When the contact is
    not a registered subcontractor the verdict is ``known=false`` /
    ``awardable=true`` - an ad-hoc supplier is never gated.
    """
    svc = SubcontractorService(session)
    resolved = await svc.award_eligibility_for_contact(contact_id)
    if resolved is None:
        return VendorEligibility(contact_id=contact_id, known=False, awardable=True)
    sub, block = resolved
    return VendorEligibility(
        contact_id=contact_id,
        known=True,
        subcontractor_id=sub.id,
        legal_name=sub.legal_name,
        awardable=not block.blocked,
        prequalification_status=sub.prequalification_status,
        is_blocked=bool(sub.is_blocked),
        rating_score=str(sub.rating_score) if sub.rating_score is not None else None,
        reasons=block.reasons,
        details=block.details,
        insurance_status=block.insurance_status,
    )


@router.get(
    "/subcontractors/{sub_id}/prequal",
    response_model=PrequalView,
)
async def get_subcontractor_prequal(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PrequalView:
    """Return the current prequalification state for a subcontractor (TOP-30 #20).

    Carries the persisted questionnaire + score plus a freshly recomputed
    answer-key score and the list of still-unanswered required questions, so
    the prequalification form and the reviewer approval panel can render from
    a single read.
    """
    svc = SubcontractorService(session)
    view = await svc.prequal_view(sub_id)
    return PrequalView.model_validate(view)


# ── Contacts ───────────────────────────────────────────────────────────


@router.get(
    "/subcontractors/{sub_id}/contacts",
    response_model=list[SubcontractorContactResponse],
)
async def list_subcontractor_contacts(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[SubcontractorContactResponse]:
    """List contacts for a subcontractor."""
    svc = SubcontractorService(session)
    rows = await svc.contacts.list_by_subcontractor(sub_id)
    return [SubcontractorContactResponse.model_validate(r) for r in rows]


@router.post(
    "/contacts/",
    response_model=SubcontractorContactResponse,
    status_code=201,
)
async def create_subcontractor_contact(
    data: SubcontractorContactCreate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractorContactResponse:
    """Add a contact under a subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.create_contact(data, tenant_id=str(_user))
    return SubcontractorContactResponse.model_validate(entity)


@router.patch("/contacts/{contact_id}", response_model=SubcontractorContactResponse)
async def update_subcontractor_contact(
    contact_id: uuid.UUID,
    data: SubcontractorContactUpdate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractorContactResponse:
    """Update a subcontractor contact."""
    svc = SubcontractorService(session)
    entity = await svc.update_contact(contact_id, data, tenant_id=str(_user))
    return SubcontractorContactResponse.model_validate(entity)


@router.delete("/contacts/{contact_id}", status_code=204)
async def delete_subcontractor_contact(
    contact_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> None:
    """Remove a subcontractor contact."""
    svc = SubcontractorService(session)
    await svc.delete_contact(contact_id)


# ── Prequalifications ──────────────────────────────────────────────────


@router.get("/prequalifications/", response_model=list[PrequalificationResponse])
async def list_prequalifications(
    session: SessionDep,
    _user: CurrentUserId,
    subcontractor_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[PrequalificationResponse]:
    """List prequalification applications."""
    svc = SubcontractorService(session)
    if subcontractor_id is not None:
        rows = await svc.prequal.list_for_subcontractor(subcontractor_id)
    elif status_filter is not None:
        rows = await svc.prequal.list_by_status(status_filter)
    else:
        rows = await svc.prequal.list_by_status("submitted")
    return [PrequalificationResponse.model_validate(r) for r in rows]


@router.post(
    "/prequalifications/",
    response_model=PrequalificationResponse,
    status_code=201,
)
async def create_prequalification(
    data: PrequalificationCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> PrequalificationResponse:
    """Create a draft prequalification application."""
    svc = SubcontractorService(session)
    entity = await svc.create_prequalification(data, user_id=user_id)
    return PrequalificationResponse.model_validate(entity)


@router.patch(
    "/prequalifications/{prequal_id}",
    response_model=PrequalificationResponse,
)
async def update_prequalification(
    prequal_id: uuid.UUID,
    data: PrequalificationUpdate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PrequalificationResponse:
    """Update answers / notes on a prequalification application."""
    svc = SubcontractorService(session)
    entity = await svc.update_prequalification(prequal_id, data)
    return PrequalificationResponse.model_validate(entity)


@router.post(
    "/prequalifications/{prequal_id}/submit",
    response_model=PrequalificationResponse,
)
async def submit_prequalification(
    prequal_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PrequalificationResponse:
    """Move a draft prequalification to `submitted`."""
    svc = SubcontractorService(session)
    entity = await svc.submit_prequalification(prequal_id)
    return PrequalificationResponse.model_validate(entity)


@router.post(
    "/prequalifications/{prequal_id}/approve",
    response_model=PrequalificationResponse,
)
async def approve_prequalification(
    prequal_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    notes: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.approve_prequalification")),
) -> PrequalificationResponse:
    """Approve a prequalification application."""
    svc = SubcontractorService(session)
    entity = await svc.approve_prequalification(prequal_id, reviewer_id=user_id, notes=notes)
    return PrequalificationResponse.model_validate(entity)


@router.post(
    "/prequalifications/{prequal_id}/reject",
    response_model=PrequalificationResponse,
)
async def reject_prequalification(
    prequal_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    notes: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.approve_prequalification")),
) -> PrequalificationResponse:
    """Reject a prequalification application."""
    svc = SubcontractorService(session)
    entity = await svc.reject_prequalification(prequal_id, reviewer_id=user_id, notes=notes)
    return PrequalificationResponse.model_validate(entity)


# ── Certificates ───────────────────────────────────────────────────────


@router.get("/certificates/", response_model=list[CertificateResponse])
async def list_certificates(
    session: SessionDep,
    _user: CurrentUserId,
    subcontractor_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[CertificateResponse]:
    """List all certificates held by a subcontractor."""
    svc = SubcontractorService(session)
    rows = await svc.certs.list_by_subcontractor(subcontractor_id)
    return [CertificateResponse.model_validate(r) for r in rows]


@router.get("/certificates/expiring", response_model=list[ExpiryAlert])
async def list_expiring_certificates(
    session: SessionDep,
    _user: CurrentUserId,
    days: int = Query(default=60, ge=1, le=365),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[ExpiryAlert]:
    """List certificates expiring within `days`."""
    svc = SubcontractorService(session)
    return await svc.list_expiring_certificates(days=days)


@router.post("/certificates/", response_model=CertificateResponse, status_code=201)
async def create_certificate(
    data: CertificateCreate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> CertificateResponse:
    """Record a new certificate for a subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.record_certificate(data)
    return CertificateResponse.model_validate(entity)


@router.patch("/certificates/{certificate_id}", response_model=CertificateResponse)
async def update_certificate(
    certificate_id: uuid.UUID,
    data: CertificateUpdate,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> CertificateResponse:
    """Update a certificate."""
    svc = SubcontractorService(session)
    entity = await svc.update_certificate(certificate_id, data)
    return CertificateResponse.model_validate(entity)


@router.delete("/certificates/{certificate_id}", status_code=204)
async def delete_certificate(
    certificate_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Delete a certificate."""
    svc = SubcontractorService(session)
    await svc.delete_certificate(certificate_id)


@router.post("/certificates/{certificate_id}/verify", response_model=CertificateResponse)
async def verify_certificate(
    certificate_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.approve_prequalification")),
) -> CertificateResponse:
    """Mark a certificate as checked. Needs the same permission as approving a qualification."""
    svc = SubcontractorService(session)
    entity = await svc.verify_certificate(certificate_id, str(user_id))
    await session.commit()
    await session.refresh(entity)
    return CertificateResponse.model_validate(entity)


@router.delete("/certificates/{certificate_id}/verify", response_model=CertificateResponse)
async def unverify_certificate(
    certificate_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.approve_prequalification")),
) -> CertificateResponse:
    """Withdraw a verification; the certificate goes back to awaiting review."""
    svc = SubcontractorService(session)
    entity = await svc.unverify_certificate(certificate_id)
    await session.commit()
    await session.refresh(entity)
    return CertificateResponse.model_validate(entity)


async def _download_bid_file_certificate(session: Any, user_id: Any, meta: dict) -> StreamingResponse:
    """The file a bidder sent through its tender link, for a member of the tender's project."""
    from app.core.storage import is_within_safe_root  # noqa: PLC0415
    from app.modules.tendering.models import TenderBidFile, TenderPackage  # noqa: PLC0415

    try:
        file_id = uuid.UUID(str(meta["bid_file_id"]))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No file attached") from None
    row = await session.get(TenderBidFile, file_id)
    package = await session.get(TenderPackage, row.package_id) if row is not None else None
    if row is None or package is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    await verify_project_access(package.project_id, user_id, session)
    path = Path(row.file_path).resolve()
    if not is_within_safe_root(path, extra_roots=[module_uploads_dir("tendering").resolve()]) or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    data = await asyncio.to_thread(path.read_bytes)
    return StreamingResponse(
        io.BytesIO(data),
        media_type=row.mime_type or "application/octet-stream",
        headers={"Content-Disposition": attachment_disposition(row.file_name), "X-Content-Type-Options": "nosniff"},
    )


@router.get("/certificates/{certificate_id}/download")
async def download_certificate(
    certificate_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> StreamingResponse:
    """Open the file behind a certificate attached through an agreement or sent through a bid link."""
    svc = SubcontractorService(session)
    entity = await svc.certs.get_by_id(certificate_id)
    meta = (entity.metadata_ or {}) if entity is not None else {}
    if meta.get("bid_file_id"):
        return await _download_bid_file_certificate(session, user_id, meta)
    try:
        agreement_id = uuid.UUID(str(meta.get("agreement_id")))
        document_id = uuid.UUID(str(meta.get("source_document_id")))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No file attached") from None
    return await download_agreement_document(agreement_id, document_id, session, user_id)


# ── Agreements ─────────────────────────────────────────────────────────


@router.get("/agreements/", response_model=list[AgreementResponse])
async def list_agreements(
    session: SessionDep,
    user_id: CurrentUserId,
    subcontractor_id: uuid.UUID | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[AgreementResponse]:
    """List agreements, filtered by subcontractor and/or project."""
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    svc = SubcontractorService(session)
    if subcontractor_id is not None:
        rows = await svc.agreements.list_for_subcontractor(subcontractor_id, status=status_filter)
        # Cross-tenant guard: a subcontractor's agreements span every project it
        # works on, so scope the result to the projects the caller may access -
        # otherwise a shared subcontractor leaks another tenant's commercial
        # terms. Admins get None (unrestricted) and stay unfiltered.
        allowed = await accessible_project_ids(session, user_id)
        if allowed is not None:
            rows = [r for r in rows if r.project_id in allowed]
    elif project_id is not None:
        rows = await svc.agreements.list_for_project(project_id, status=status_filter)
    else:
        rows = []
    return [await svc.agreement_response(r) for r in rows]


@router.post("/agreements/", response_model=AgreementResponse, status_code=201)
async def create_agreement(
    data: AgreementCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> AgreementResponse:
    """Create a draft subcontract agreement."""
    await verify_project_access(data.project_id, user_id, session)
    svc = SubcontractorService(session)
    entity = await svc.create_agreement(data, user_id=user_id)
    return await svc.agreement_response(entity)


@router.patch("/agreements/{agreement_id}", response_model=AgreementResponse)
async def update_agreement(
    agreement_id: uuid.UUID,
    data: AgreementUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> AgreementResponse:
    """Update / transition a subcontract agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    entity = await svc.update_agreement(agreement_id, data)
    return await svc.agreement_response(entity)


@router.get("/unlinked-twins/", response_model=UnlinkedTwinListResponse)
async def list_unlinked_twins(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> UnlinkedTwinListResponse:
    """Agreements and contracts on the project that look like the same subcontract.

    Unlinked, finance counts such a pair twice. Nothing here merges them: link
    one through ``PATCH /agreements/{id}`` with ``contract_id``, or dismiss it.
    """
    await verify_project_access(project_id, user_id, session)
    pairs = await SubcontractorService(session).find_unlinked_twins(project_id)
    items = [UnlinkedTwinResponse.model_validate(pair) for pair in pairs]
    return UnlinkedTwinListResponse(items=items, total=len(items))


@router.post("/agreements/{agreement_id}/dismiss-twin/", response_model=AgreementResponse)
async def dismiss_unlinked_twin(
    agreement_id: uuid.UUID,
    data: DismissTwinRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> AgreementResponse:
    """Record that this agreement and the contract are different subcontracts."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    entity = await svc.dismiss_unlinked_twin(agreement_id, data.contract_id)
    return await svc.agreement_response(entity)


@router.get("/agreements/{agreement_id}/validate/")
async def validate_agreement(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> dict[str, Any]:
    """Report what is wrong with an agreement before it is activated.

    Read-only: it changes nothing and refuses nothing. Activation runs the same
    checks and records the findings, so this endpoint is the place to look
    first rather than the place the problem is discovered.
    """
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    return await svc.validate_agreement(agreement_id)


@router.delete("/agreements/{agreement_id}", status_code=204)
async def delete_agreement(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Delete a subcontract agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    await svc.delete_agreement(agreement_id)


# ── Work packages ──────────────────────────────────────────────────────


@router.get("/work-packages/", response_model=list[WorkPackageResponse])
async def list_work_packages(
    session: SessionDep,
    user_id: CurrentUserId,
    agreement_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[WorkPackageResponse]:
    """List work packages for an agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    rows = await svc.work_packages.list_for_agreement(agreement_id)
    return [WorkPackageResponse.model_validate(r) for r in rows]


@router.post("/work-packages/", response_model=WorkPackageResponse, status_code=201)
async def create_work_package(
    data: WorkPackageCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> WorkPackageResponse:
    """Create a work package under an agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(data.agreement_id, user_id, session, svc)
    entity = await svc.create_work_package(data)
    return WorkPackageResponse.model_validate(entity)


@router.patch("/work-packages/{wp_id}", response_model=WorkPackageResponse)
async def update_work_package(
    wp_id: uuid.UUID,
    data: WorkPackageUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> WorkPackageResponse:
    """Update a work package."""
    svc = SubcontractorService(session)
    await _verify_work_package_project(wp_id, user_id, session, svc)
    entity = await svc.update_work_package(wp_id, data)
    return WorkPackageResponse.model_validate(entity)


@router.delete("/work-packages/{wp_id}", status_code=204)
async def delete_work_package(
    wp_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Delete a work package."""
    svc = SubcontractorService(session)
    await _verify_work_package_project(wp_id, user_id, session, svc)
    await svc.delete_work_package(wp_id)


# ── Payment applications ───────────────────────────────────────────────


@router.get("/payment-applications/", response_model=list[PaymentApplicationResponse])
async def list_payment_applications(
    session: SessionDep,
    user_id: CurrentUserId,
    agreement_id: uuid.UUID = Query(...),
    status_filter: str | None = Query(default=None, alias="status"),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[PaymentApplicationResponse]:
    """List payment applications for an agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    rows = await svc.payments.list_for_agreement(agreement_id, status=status_filter)
    return [PaymentApplicationResponse.model_validate(r) for r in rows]


@router.post(
    "/payment-applications/",
    response_model=PaymentApplicationResponse,
    status_code=201,
)
async def submit_payment_application(
    data: PaymentApplicationCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.create")),
) -> PaymentApplicationResponse:
    """Submit a new payment application (computes retention)."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(data.agreement_id, user_id, session, svc)
    entity = await svc.submit_payment_application(data, user_id=user_id)
    return PaymentApplicationResponse.model_validate(entity)


@router.patch(
    "/payment-applications/{payment_id}",
    response_model=PaymentApplicationResponse,
)
async def update_payment_application(
    payment_id: uuid.UUID,
    data: PaymentApplicationUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PaymentApplicationResponse:
    """Edit a still-`submitted` payment application."""
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.update_payment_application(payment_id, data)
    return PaymentApplicationResponse.model_validate(entity)


@router.post(
    "/payment-applications/{payment_id}/approve-foreman",
    response_model=PaymentApplicationResponse,
)
async def approve_payment_foreman(
    payment_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.approve_payment_foreman")),
) -> PaymentApplicationResponse:
    """Foreman-level approval of a payment application."""
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.approve_payment_application_foreman(payment_id, user_id=user_id)
    return PaymentApplicationResponse.model_validate(entity)


@router.post(
    "/payment-applications/{payment_id}/approve-finance",
    response_model=PaymentApplicationResponse,
)
async def approve_payment_finance(
    payment_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    data: PaymentApplicationFinanceApproval | None = Body(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.approve_payment_finance")),
) -> PaymentApplicationResponse:
    """Finance-level approval of a payment application, with the amount approved per line.

    No body, ``{}`` and ``{"lines": []}`` all mean the same: every line still
    at zero is approved at its claimed amount. 422 when a named line is not on
    this pay application or its amount is above what was claimed; nothing is
    written then.
    """
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.approve_payment_application_finance(
        payment_id,
        user_id=user_id,
        lines=data.lines if data is not None else None,
    )
    return PaymentApplicationResponse.model_validate(entity)


@router.post(
    "/payment-applications/{payment_id}/mark-paid",
    response_model=PaymentApplicationResponse,
)
async def mark_payment_paid(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.approve_payment_finance")),
) -> PaymentApplicationResponse:
    """Mark a finance-approved payment application as paid."""
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.mark_paid(payment_id, user_id=str(user_id) if user_id else None)
    return PaymentApplicationResponse.model_validate(entity)


@router.get(
    "/payment-applications/{payment_id}/release-check",
    response_model=PaymentReleaseCheck,
)
async def payment_release_check(
    payment_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PaymentReleaseCheck:
    """Report the lien-waiver release gate for a payment application.

    Lets the approval UI show a waiver badge and disable approve/pay before the
    user clicks, instead of only learning about the block on a 409.
    """
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    required, result = await svc.lien_waiver_status(payment_id)
    payment = await svc.payments.get_by_id(payment_id)
    agreement = await svc.agreements.get_by_id(payment.agreement_id)
    return PaymentReleaseCheck(
        payment_application_id=payment_id,
        subcontractor_id=agreement.subcontractor_id if agreement is not None else None,
        waiver_required=required,
        blocked=result.blocked,
        reasons=result.reasons,
    )


@router.get(
    "/payment-applications/{payment_id}/lien-waivers",
    response_model=LienWaiverListResponse,
)
async def list_payment_application_lien_waivers(
    payment_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> LienWaiverListResponse:
    """The lien waivers filed against one pay application, newest first."""
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    rows = await svc.lien_waivers.list_for_payment_app(payment_id)
    return LienWaiverListResponse(items=[_serialize_lien_waiver(w) for w in rows], total=len(rows))


@router.get("/invoices/{invoice_id}/lien-waivers", response_model=LienWaiverListResponse)
async def list_invoice_lien_waivers(
    invoice_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> LienWaiverListResponse:
    """The lien waivers behind a payable raised from a subcontractor pay application."""
    from sqlalchemy import select  # noqa: PLC0415

    from app.modules.finance.models import Invoice  # noqa: PLC0415

    invoice = await session.get(Invoice, invoice_id)
    visible = await accessible_project_ids(session, user_id)
    if invoice is None or (visible is not None and invoice.project_id not in visible):
        raise HTTPException(status_code=404, detail={"code": "invoice_not_found"})
    rows = await session.execute(
        select(LienWaiver).where(LienWaiver.invoice_id == invoice_id).order_by(LienWaiver.created_at.desc())
    )
    found = list(rows.scalars())
    return LienWaiverListResponse(items=[_serialize_lien_waiver(w) for w in found], total=len(found))


@router.post(
    "/payment-applications/{payment_id}/reject",
    response_model=PaymentApplicationResponse,
)
async def reject_payment_application(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    reason: str = Query(..., min_length=1, max_length=255),
    _perm: None = Depends(RequirePermission("subcontractors.approve_payment_foreman")),
) -> PaymentApplicationResponse:
    """Reject a payment application."""
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.reject_payment_application(payment_id, reason=reason)
    return PaymentApplicationResponse.model_validate(entity)


@router.get(
    "/payment-applications/{payment_id}/lines",
    response_model=PaymentApplicationLineListResponse,
)
async def list_payment_application_lines(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PaymentApplicationLineListResponse:
    """One page of a pay application's lines, each with its GC line override.

    The default page holds more than the register's other lists because the
    caller approving a payment confirms an amount on every line, and a page
    that stops short of the pay application would have them approve part of
    it without saying so. ``total`` says how many there are either way.
    """
    svc = SubcontractorService(session)
    if await svc.payments.get_by_id(payment_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment application not found")
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    rows, total = await svc.payment_lines.page_for_application(payment_id, offset=offset, limit=limit)
    return PaymentApplicationLineListResponse(
        items=[PaymentApplicationLineResponse.model_validate(r) for r in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.patch(
    "/payment-application-lines/{line_id}",
    response_model=PaymentApplicationLineResponse,
)
async def update_payment_application_line(
    line_id: uuid.UUID,
    data: PaymentApplicationLineUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PaymentApplicationLineResponse:
    """Map one pay-application line onto a GC schedule-of-values line (or clear it)."""
    svc = SubcontractorService(session)
    line = await svc.payment_lines.get_by_id(line_id)
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment application line not found")
    await _verify_payment_application_project(line.payment_application_id, user_id, session, svc)
    entity = await svc.update_payment_application_line(line_id, data)
    return PaymentApplicationLineResponse.model_validate(entity)


def _valuation_findings_input(rows: list[object]) -> dict[str, object]:
    return {
        "valuation_lines": [
            {
                "id": str(r.id),  # type: ignore[attr-defined]
                "label": str(r.work_package_id),  # type: ignore[attr-defined]
                "submitted": str(r.claimed_qty),  # type: ignore[attr-defined]
                "assessed": str(r.assessed_qty),  # type: ignore[attr-defined]
                "certified": str(r.certified_qty),  # type: ignore[attr-defined]
            }
            for r in rows
        ]
    }


@router.patch(
    "/payment-application-lines/{line_id}/quantities",
    response_model=PaymentApplicationLineResponse,
)
async def update_payment_application_line_quantities(
    line_id: uuid.UUID,
    data: PaymentApplicationLineQuantities,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PaymentApplicationLineResponse:
    """Save the claimed, assessed and certified quantity of one pay-application line."""
    from app.core.validation.rules.commercial_control import evaluate

    svc = SubcontractorService(session)
    line = await svc.payment_lines.get_by_id(line_id)
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment application line not found")
    await _verify_payment_application_project(line.payment_application_id, user_id, session, svc)
    entity = await svc.update_payment_application_line_quantities(line_id, data, actor_id=user_id)
    resp = PaymentApplicationLineResponse.model_validate(entity)
    resp.findings = await evaluate(
        _valuation_findings_input([entity]), target_type="subcontract_payment_line", target_id=str(line_id)
    )
    return resp


async def _load_application_for_grid(
    payment_id: uuid.UUID, user_id: str, session: SessionDep, svc: SubcontractorService
) -> Any:
    pa = await svc.payments.get_by_id(payment_id)
    if pa is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment application not found")
    await _verify_agreement_project(pa.agreement_id, user_id, session, svc)
    return pa


@router.get("/payment-applications/{payment_id}/valuation-grid", response_model=ValuationGridResponse)
async def get_payment_application_valuation_grid(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> ValuationGridResponse:
    """Claimed, assessed and certified quantity and amount per line, each with its source."""
    from app.modules.subcontractors.valuation_grid import build_application_grid

    pa = await _load_application_for_grid(payment_id, user_id, session, SubcontractorService(session))
    return ValuationGridResponse(**await build_application_grid(session, pa))


@router.put("/payment-applications/{payment_id}/valuation-note", response_model=ValuationGridResponse)
async def set_payment_application_valuation_note(
    payment_id: uuid.UUID,
    data: ValuationNote,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> ValuationGridResponse:
    """Record why a running total went down (or any remark on the valuation). Audited."""
    from sqlalchemy.orm.attributes import flag_modified

    from app.core.audit_log import log_activity
    from app.modules.subcontractors.valuation_grid import NOTE_KEY, application_note, build_application_grid

    pa = await _load_application_for_grid(payment_id, user_id, session, SubcontractorService(session))
    before = application_note(pa)
    meta = dict(pa.metadata_ or {})
    meta[NOTE_KEY] = data.note.strip()
    pa.metadata_ = meta
    flag_modified(pa, "metadata_")
    await session.flush()
    await log_activity(
        session,
        actor_id=user_id,
        entity_type="sub_payment_application",
        entity_id=str(payment_id),
        action="valuation_note_updated",
        module="subcontractors",
        metadata={"from": before, "to": meta[NOTE_KEY]},
    )
    return ValuationGridResponse(**await build_application_grid(session, pa))


# ── GC claim rollup ────────────────────────────────────────────────────
#
# Rolls subcontractor pay applications up into the GC's progress claim. Every
# route is gated by the project of the claim's contract. The rollup and the
# suggested lines are read-only; the two write routes only record which pay
# applications a claim includes. Claim lines themselves are written by the
# contracts module's commit route after a person reviewed the suggestion.


@router.get(
    "/progress-claims/{claim_id}/rollup",
    response_model=ClaimSubRollupResponse,
)
async def get_claim_rollup(
    claim_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> ClaimSubRollupResponse:
    """What the subcontractors billed under one GC claim, per GC line."""
    await _verify_claim_project(claim_id, user_id, session)
    svc = SubcontractorService(session)
    return ClaimSubRollupResponse.model_validate(await svc.claim_rollup(claim_id))


@router.post(
    "/progress-claims/{claim_id}/rollup/include",
    response_model=list[PaymentApplicationResponse],
)
async def include_payment_applications_in_claim(
    claim_id: uuid.UUID,
    payload: IncludePaymentApplicationsRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> list[PaymentApplicationResponse]:
    """Roll pay applications into a GC claim (all or nothing).

    409 when the claim is past editing or a pay application is rejected or
    already in another claim; 422 on another project, another prime contract
    or another currency.
    """
    await _verify_claim_project(claim_id, user_id, session)
    svc = SubcontractorService(session)
    rows = await svc.include_payment_applications(claim_id, payload.payment_application_ids, user_id=user_id)
    return [PaymentApplicationResponse.model_validate(r) for r in rows]


@router.post(
    "/payment-applications/{payment_id}/exclude-from-claim",
    response_model=PaymentApplicationResponse,
)
async def exclude_payment_application_from_claim(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> PaymentApplicationResponse:
    """Take a pay application back out of its GC claim (409 once the claim is approved)."""
    svc = SubcontractorService(session)
    pay_app = await svc.payments.get_by_id(payment_id)
    if pay_app is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment application not found")
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    entity = await svc.exclude_payment_application(payment_id, user_id=user_id)
    return PaymentApplicationResponse.model_validate(entity)


# ── Payment certificate (hakediş) of a pay application ─────────────────

# The statutory tax lines refuse a document kind nobody has claimed. The claim
# is made here, where the routes that need it are defined, so the two cannot
# be loaded apart; it is idempotent, and the module's startup hook may make
# it as well.
register_payment_application_as_tax_source()

#: The three languages a certificate prints in; ``tr-en`` is both, Turkish first.
_HAKEDIS_LOCALE = r"^(tr|en|tr-en)$"


@router.get(
    "/payment-applications/{payment_id}/hakedis",
    response_model=HakedisResponse,
    summary="Payment certificate (hakediş) of a subcontractor pay application",
)
async def get_payment_hakedis(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> HakedisResponse:
    """Every line of the certificate with its status, amount, basis and reason.

    404 where the agreement has no certificate layout.
    """
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    return HakedisResponse.model_validate(await svc.hakedis_view(payment_id, locale=locale))


@router.get(
    "/payment-applications/{payment_id}/hakedis/pdf",
    summary="Export the pay application's payment certificate (hakediş) as PDF",
    response_description="application/pdf stream",
)
async def export_payment_hakedis_pdf(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> StreamingResponse:
    from app.modules.contracts import hakedis_document
    from app.modules.contracts.hakedis_pdf import render_hakedis_pdf

    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    document = await svc.build_hakedis(payment_id, language=hakedis_document.first_language(locale))
    # ReportLab layout is CPU-bound and synchronous; in a thread it does not
    # stall every other request on the event loop while the form is drawn.
    pdf_bytes = await asyncio.to_thread(
        render_hakedis_pdf,
        document.cert,
        locale=locale,
        settings=document.settings,
        issue_date=document.issue_date,
    )
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": attachment_disposition(hakedis_document.file_name(document, "pdf", locale)),
            "Content-Language": locale.replace("-", ", "),
        },
    )


@router.get(
    "/payment-applications/{payment_id}/hakedis/xlsx",
    summary="Export the pay application's payment certificate (hakediş) as a spreadsheet",
    response_description="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet stream",
)
async def export_payment_hakedis_xlsx(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> StreamingResponse:
    from app.modules.contracts import hakedis_document
    from app.modules.contracts.hakedis_xlsx import render_hakedis_xlsx

    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    document = await svc.build_hakedis(payment_id, language=hakedis_document.first_language(locale))
    workbook = await asyncio.to_thread(
        render_hakedis_xlsx,
        document.cert,
        locale=locale,
        settings=document.settings,
        issue_date=document.issue_date,
    )
    return StreamingResponse(
        io.BytesIO(workbook),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": attachment_disposition(hakedis_document.file_name(document, "xlsx", locale)),
            "Content-Language": locale.replace("-", ", "),
        },
    )


@router.put(
    "/payment-applications/{payment_id}/hakedis/lines/{line_key}",
    response_model=HakedisResponse,
    summary="Enter, mark not applicable or clear one manual line of the certificate",
)
async def put_payment_hakedis_line(
    payment_id: uuid.UUID,
    line_key: str,
    data: HakedisLineInput,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> HakedisResponse:
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    await svc.save_hakedis_line(payment_id, line_key, data, user_id)
    return HakedisResponse.model_validate(await svc.hakedis_view(payment_id, locale=locale))


@router.put(
    "/payment-applications/{payment_id}/hakedis/options",
    response_model=HakedisResponse,
    summary="State whether this certificate is the final one",
)
async def put_payment_hakedis_options(
    payment_id: uuid.UUID,
    data: HakedisOptionsInput,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> HakedisResponse:
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    await svc.save_hakedis_options(payment_id, data, user_id)
    return HakedisResponse.model_validate(await svc.hakedis_view(payment_id, locale=locale))


@router.put(
    "/payment-applications/{payment_id}/hakedis/taxes",
    response_model=HakedisResponse,
    summary="Choose the tax categories; the taxes are computed on the certificate's own bases",
)
async def put_payment_hakedis_taxes(
    payment_id: uuid.UUID,
    data: HakedisTaxesInput,
    session: SessionDep,
    user_id: CurrentUserId,
    locale: str = Query(default="tr", pattern=_HAKEDIS_LOCALE),
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> HakedisResponse:
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    await svc.save_hakedis_taxes(payment_id, data, user_id)
    return HakedisResponse.model_validate(await svc.hakedis_view(payment_id, locale=locale))


@router.get(
    "/progress-claims/{claim_id}/rollup/suggested-lines",
    response_model=SuggestedClaimLinesResponse,
)
async def get_suggested_claim_lines(
    claim_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SuggestedClaimLinesResponse:
    """Claim lines derived from the subs' approved amounts (preview only).

    Same shape as the contracts populate-from-progress preview; commit it
    through ``PUT /api/v1/contracts/progress-claims/{claim_id}/commit-populated-lines``.
    """
    await _verify_claim_project(claim_id, user_id, session)
    svc = SubcontractorService(session)
    return SuggestedClaimLinesResponse.model_validate(await svc.suggested_claim_lines(claim_id))


# ── Retention ──────────────────────────────────────────────────────────


@router.get("/retention/ledger", response_model=list[RetentionLedgerEntryResponse])
async def retention_ledger(
    session: SessionDep,
    user_id: CurrentUserId,
    agreement_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[RetentionLedgerEntryResponse]:
    """List retention ledger entries for an agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    rows = await svc.retention.list_for_agreement(agreement_id)
    return [RetentionLedgerEntryResponse.model_validate(r) for r in rows]


@router.post(
    "/retention/release",
    response_model=RetentionLedgerEntryResponse,
    status_code=201,
)
async def release_retention(
    payload: RetentionReleasePayload,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.release_retention")),
) -> RetentionLedgerEntryResponse:
    """Release retention for an agreement."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(payload.agreement_id, user_id, session, svc)
    entry = await svc.release_retention(
        agreement_id=payload.agreement_id,
        amount=payload.amount,
        reason=payload.reason,
    )
    warnings = await svc.retention_release_warnings(payload.agreement_id)
    return RetentionLedgerEntryResponse.model_validate(entry).model_copy(update={"warnings": warnings})


# ── Ratings ────────────────────────────────────────────────────────────


@router.get("/ratings/", response_model=list[RatingResponse])
async def list_ratings(
    session: SessionDep,
    _user: CurrentUserId,
    subcontractor_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[RatingResponse]:
    """List monthly rating roll-ups for a subcontractor."""
    svc = SubcontractorService(session)
    rows = await svc.ratings.list_for_subcontractor(subcontractor_id)
    return [RatingResponse.model_validate(r) for r in rows]


@router.post("/ratings/", response_model=RatingResponse, status_code=201)
async def update_rating(
    data: RatingCreate,
    session: SessionDep,
    _user: CurrentUserId,
    events: dict[str, Any] | None = Body(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.rate")),
) -> RatingResponse:
    """Upsert a subcontractor rating for a period.

    R5: this endpoint is gated by the dedicated ``subcontractors.rate``
    permission (MANAGER-only) - previously any EDITOR could write a
    bogus rating and tamper with the subcontractor's roll-up score.
    """
    if events is not None and len(events) > 50:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=422,
            detail="events payload too large (max 50 keys)",
        )
    svc = SubcontractorService(session)
    entity = await svc.update_rating(data, events=events)
    return RatingResponse.model_validate(entity)


@router.post(
    "/subcontractors/{sub_id}/ratings/compute",
    response_model=RatingResponse,
)
async def compute_monthly_rating(
    sub_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    period: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    _perm: None = Depends(RequirePermission("subcontractors.rate")),
) -> RatingResponse:
    """Recompute and persist a subcontractor's monthly rating rollup (TOP-30 #20).

    The authoritative monthly compute behind the cron / admin trigger:
    combines the event-accumulated counters with a direct count of NCR / HSE /
    schedule-slip source rows for the period and upserts the single
    ``(subcontractor_id, period)`` rating row, emitting
    ``subcontractors.rating.updated``. Idempotent: a re-run for the same month
    refreshes the figures rather than creating a duplicate row.

    MANAGER-only (the ``subcontractors.rate`` gate) so a rating cannot be
    forged by an EDITOR. Validates the ``period`` shape (YYYY-MM); 404 when the
    subcontractor does not exist.
    """
    # Validate the period shape through the request model too (defence in depth
    # against a future Query regression dropping the pattern).
    MonthlyRatingComputeRequest(period=period)
    svc = SubcontractorService(session)
    entity = await svc.compute_monthly_rating(sub_id, period)
    if entity is None:
        raise HTTPException(status_code=404, detail="Subcontractor not found")
    return RatingResponse.model_validate(entity)


# ── Schedule of Values ─────────────────────────────────────────────────


@router.get(
    "/agreements/{agreement_id}/sov",
    response_model=SOVSummaryResponse,
)
async def get_sov_summary(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SOVSummaryResponse:
    """Schedule-of-Values rollup per work package for this agreement.

    For each work package: planned value, completion %, and rollups of
    claimed / certified / approved amounts across every payment app to
    date, plus ``remaining = planned − approved``. The grand totals row
    is returned in ``totals``.
    """
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    return await svc.sov_summary(agreement_id)


# ── Tax-ID / VAT validation ────────────────────────────────────────────


@router.post(
    "/tax-id/validate",
    response_model=TaxIdValidationResponse,
)
async def validate_tax_id_endpoint(
    body: TaxIdValidationRequest,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> TaxIdValidationResponse:
    """Validate a tax-ID / VAT number against the country's published format.

    Format-only - no live registry lookup. Returns the canonical (uppercase,
    de-punctuated) form of the value plus a pass/fail flag and the name of
    the standard the value was matched against.
    """
    return validate_tax_id(body.country, body.tax_id)


# ── Wave 4 / T12 - construction management platform style prequal + insurance + block ──


@router.post(
    "/subcontractors/{sub_id}/prequal",
    response_model=SubcontractorResponse,
)
async def submit_prequal(
    sub_id: uuid.UUID,
    body: PrequalRequest,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractorResponse:
    """Submit a prequalification questionnaire + score.

    The questionnaire payload is stored verbatim on the subcontractor;
    the (optional) caller-supplied score wins over the auto-computed
    value when present. Stamps ``prequal_completed_at`` to now.
    """
    svc = SubcontractorService(session)
    entity = await svc.submit_prequal(
        sub_id,
        questionnaire_data=body.questionnaire,
        score=body.score,
        require_complete=body.require_complete,
    )
    return SubcontractorResponse.model_validate(entity)


@router.post(
    "/subcontractors/check-insurance-expiry",
    response_model=list[InsuranceExpiryEntry],
)
async def check_insurance_expiry(
    session: SessionDep,
    _user: CurrentUserId,
    days_ahead: int = Query(default=30, ge=0, le=365),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[InsuranceExpiryEntry]:
    """Surface subcontractors whose insurance expires within ``days_ahead``.

    Already-past expiries are also surfaced so dispatcher sees both
    "renew soon" and "renew now". Emits a
    ``subcontractors.insurance.expiring`` event per flagged sub for the
    notification pipeline.
    """
    from datetime import date as _date  # local import to keep module load light

    svc = SubcontractorService(session)
    today = _date.today()
    rows = await svc.flag_expiring_insurance(days_ahead=days_ahead, today=today)
    return [
        InsuranceExpiryEntry(
            id=r.id,
            legal_name=r.legal_name,
            insurance_expiry_date=r.insurance_expiry_date,
            days_until_expiry=((r.insurance_expiry_date - today).days if r.insurance_expiry_date else 0),
            is_blocked=bool(r.is_blocked),
        )
        for r in rows
    ]


@router.post(
    "/subcontractors/{sub_id}/block",
    response_model=SubcontractorResponse,
)
async def block_subcontractor_endpoint(
    sub_id: uuid.UUID,
    body: BlockRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.block")),
) -> SubcontractorResponse:
    """Hard-block a subcontractor from bidding / payment with a reason.

    R5: gated by the dedicated ``subcontractors.block`` permission
    (MANAGER-only). Previously the generic ``update`` gate let any
    EDITOR exclude a competing firm from all future bids.
    """
    svc = SubcontractorService(session)
    entity = await svc.block_subcontractor(sub_id, reason=body.reason, by_user_id=user_id)
    return SubcontractorResponse.model_validate(entity)


@router.post(
    "/subcontractors/{sub_id}/unblock",
    response_model=SubcontractorResponse,
)
async def unblock_subcontractor_endpoint(
    sub_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("subcontractors.block")),
) -> SubcontractorResponse:
    """Clear the block flag + reason on a subcontractor."""
    svc = SubcontractorService(session)
    entity = await svc.unblock_subcontractor(sub_id, by_user_id=user_id)
    return SubcontractorResponse.model_validate(entity)


# ── Lien waivers / tax forms ───────────────────────────────────────────


def _serialize_lien_waiver(entity: LienWaiver) -> LienWaiverResponse:
    """Hand-roll the response so the ``metadata`` alias resolves."""
    return LienWaiverResponse.model_validate(entity, from_attributes=True)


@router.get(
    "/subcontractors/{sub_id}/lien-waivers",
    response_model=list[LienWaiverResponse],
)
async def list_lien_waivers(
    sub_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> list[LienWaiverResponse]:
    """List the lien waivers / W-9 / W-8 filed against a subcontractor.

    Newest first so the most recent waiver wins on the dashboard. Returns
    an empty list when no waivers exist - the UI shows an empty state.

    A waiver tied to a payment application carries that project's amount
    and document, so it is listed only when the caller can open the
    project, the same rule the dashboard applies to agreement figures.
    Stand-alone W-9 / W-8 forms describe the firm and are always listed.
    """
    svc = SubcontractorService(session)
    rows = await svc.lien_waivers.list_for_subcontractor(
        sub_id,
        visible_project_ids=await accessible_project_ids(session, user_id),
    )
    return [_serialize_lien_waiver(r) for r in rows]


@router.post(
    "/subcontractors/{sub_id}/lien-waivers/upload",
    response_model=LienWaiverResponse,
    status_code=201,
)
async def upload_lien_waiver(
    sub_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    waiver_type: str = Form(...),
    file: UploadFile = File(...),
    payment_application_id: uuid.UUID | None = Form(default=None),
    signed_date: str | None = Form(default=None),
    through_date: str | None = Form(default=None),
    amount: str | None = Form(default=None),
    currency: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> LienWaiverResponse:
    """Upload a lien waiver / W-9 / W-8 PDF or image.

    Magic-byte gated against :data:`ALLOWED_DOCUMENT_TYPES` (pdf, png,
    jpeg, gif, webp, zip, ole, xml). The Content-Type header is
    attacker-controlled, so we sniff the first
    :data:`SIGNATURE_BYTES_REQUIRED` bytes and reject anything outside
    the allow-list with HTTP 415. The stored MIME is derived from the
    detected signature, not the request header.

    422 when the form fields fail validation (bad waiver_type, bad
    currency, negative amount). 404 when the linked subcontractor does
    not exist (IDOR-safe - generic message, no enumeration leak).
    """
    # Cap the read at the configured ceiling. UploadFile streams in
    # chunks; we collect into memory here because a lien waiver is
    # tiny relative to a CAD file and we need the bytes for both the
    # magic-byte sniff and the disk write.
    raw = await file.read(LIEN_WAIVER_MAX_BYTES + 1)
    if len(raw) > LIEN_WAIVER_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"file exceeds maximum size of {LIEN_WAIVER_MAX_BYTES} bytes",
        )
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="file body is empty",
        )

    # Magic-byte gate. Returns the detected signature token (e.g. "pdf")
    # or raises FileSignatureMismatch - which we convert to 415 so the
    # frontend can show a "Format not supported" toast.
    try:
        detected = require_signature(
            raw[:SIGNATURE_BYTES_REQUIRED],
            ALLOWED_DOCUMENT_TYPES,
            filename=file.filename,
        )
    except FileSignatureMismatch as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(exc),
        )
    safe_mime = mime_for_signature(detected)

    # Validate the structured form fields via Pydantic so the same
    # checks apply that we'd use on a JSON-only endpoint. Convert raw
    # form strings into typed values up-front so a bad ``amount``
    # produces a 422 with a useful Pydantic-style detail.
    try:
        parsed_amount = Decimal(amount) if amount not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"amount is not a valid decimal: {amount!r}",
        )
    try:
        from datetime import date as _date

        parsed_signed = _date.fromisoformat(signed_date) if signed_date else None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"signed_date is not a valid ISO date: {signed_date!r}",
        )
    try:
        parsed_through = _date.fromisoformat(through_date) if through_date else None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"through_date is not a valid ISO date: {through_date!r}",
        )
    try:
        form_payload = LienWaiverFormFields(
            waiver_type=waiver_type,
            payment_application_id=payment_application_id,
            signed_date=parsed_signed,
            through_date=parsed_through,
            amount=parsed_amount,
            currency=currency or "",
            notes=notes,
        )
    except Exception as exc:  # pydantic.ValidationError
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )

    # IDOR-safe: 404 if the subcontractor doesn't exist BEFORE we touch
    # the disk - avoids leaving orphan files when the URL was guessed.
    svc = SubcontractorService(session)
    parent = await svc.subs.get_by_id(sub_id)
    if parent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subcontractor not found",
        )
    # If a payment_application_id was provided, also verify ownership
    # via the agreement → project chain. None means "free-standing W-9".
    if form_payload.payment_application_id is not None:
        await _verify_payment_application_project(
            form_payload.payment_application_id,
            user_id,
            session,
            svc,
        )
        # A waiver filed against a pay application is what releases that
        # payment, so it must be this subcontractor's own pay application, in
        # its currency. Otherwise one sub's paper, or an amount in another
        # currency, would clear a payment it was never signed for: the release
        # gate compares amounts, not who signed or in what money.
        pay_app = await svc.payments.get_by_id(form_payload.payment_application_id)
        agreement = await svc.agreements.get_by_id(pay_app.agreement_id) if pay_app is not None else None
        if pay_app is None or agreement is None or agreement.subcontractor_id != sub_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "payment_application_other_subcontractor",
                    "message": "The payment application does not belong to this subcontractor.",
                },
            )
        if not form_payload.currency:
            form_payload = form_payload.model_copy(update={"currency": pay_app.currency})
        elif pay_app.currency and form_payload.currency != pay_app.currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "currency_mismatch",
                    "message": "The waiver's currency differs from the payment application's.",
                },
            )

    payable_invoice_id = None
    if form_payload.payment_application_id is not None and pay_app is not None:
        raw_invoice = (pay_app.metadata_ or {}).get("payable_invoice_id")
        payable_invoice_id = uuid.UUID(str(raw_invoice)) if raw_invoice else None

    # Disk write - per-subcontractor folder so listings stay cheap.
    target_dir = LIEN_WAIVERS_DIR / str(sub_id)
    ext = Path(file.filename or "waiver.pdf").suffix or ".pdf"
    safe_filename = f"{form_payload.waiver_type}_{uuid.uuid4().hex[:10]}{ext}"
    on_disk = target_dir / safe_filename
    # mkdir inside the try - creating the folder is the call that fails on an
    # unwritable storage root, and outside the try it bypassed this handler.
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        on_disk.write_bytes(raw)
    except OSError:
        logger.exception("Failed to persist lien waiver for sub %s", sub_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="storage error",
        )

    # Relative path keeps storage URLs portable when moving between
    # local disk and MinIO/S3 backends.
    rel_path = f"subcontractors/lien_waivers/{sub_id}/{safe_filename}"

    entity = LienWaiver(
        subcontractor_id=sub_id,
        payment_application_id=form_payload.payment_application_id,
        invoice_id=payable_invoice_id,
        waiver_type=form_payload.waiver_type,
        document_url=rel_path,
        mime_type=safe_mime,
        file_size=len(raw),
        signed_date=form_payload.signed_date,
        through_date=form_payload.through_date,
        amount=form_payload.amount,
        currency=form_payload.currency,
        notes=form_payload.notes,
        uploaded_by=user_id,
    )
    await svc.lien_waivers.create(entity)
    await session.commit()
    await session.refresh(entity)
    return _serialize_lien_waiver(entity)


@router.get("/subcontractors/{sub_id}/lien-waivers/{waiver_id}/download")
async def download_lien_waiver(
    sub_id: uuid.UUID,
    waiver_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> StreamingResponse:
    """Download the uploaded waiver or tax form, under the same visibility as the list."""
    svc = SubcontractorService(session)
    entity = await svc.lien_waivers.get_by_id(waiver_id)
    if entity is None or entity.subcontractor_id != sub_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=t("api_errors.portal_document_not_found"),
        )
    if entity.payment_application_id is not None:
        await _verify_payment_application_project(entity.payment_application_id, user_id, session, svc)
    path = LIEN_WAIVERS_DIR / str(sub_id) / Path(entity.document_url).name
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=t("api_errors.portal_document_not_found"),
        ) from None
    return StreamingResponse(
        io.BytesIO(data),
        media_type=entity.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": attachment_disposition(path.name),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/subcontractors/{sub_id}/lien-waivers/{waiver_id}",
    status_code=204,
)
async def delete_lien_waiver(
    sub_id: uuid.UUID,
    waiver_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Delete a lien waiver record (file remains on disk for audit).

    IDOR-safe: 404 when the waiver doesn't exist OR belongs to a
    different subcontractor. Returning a generic 404 in both cases
    prevents an attacker enumerating waiver UUIDs across the tenant.
    """
    svc = SubcontractorService(session)
    entity = await svc.lien_waivers.get_by_id(waiver_id)
    if entity is None or entity.subcontractor_id != sub_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lien waiver not found",
        )
    # Stand-alone W-9 / W-8 forms belong to no project, as in the list route.
    if entity.payment_application_id is not None:
        await _verify_payment_application_project(entity.payment_application_id, user_id, session, svc)
    await svc.lien_waivers.delete(waiver_id)
    await session.commit()


# ── Insurance compliance ────────────────────────────────────────────────


@router.get(
    "/subcontractors/{subcontractor_id}/insurance-status",
    response_model=SubcontractorInsuranceStatus,
)
async def subcontractor_insurance_status(
    subcontractor_id: uuid.UUID,
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SubcontractorInsuranceStatus:
    """Insurance status of one subcontractor (card, bidder prequalification)."""
    from app.modules.subcontractors.insurance import InsuranceComplianceService  # noqa: PLC0415

    return SubcontractorInsuranceStatus.model_validate(
        await InsuranceComplianceService(session).subcontractor_status(subcontractor_id)
    )


@router.get(
    "/payment-applications/{payment_id}/insurance-check",
    response_model=PaymentInsuranceStatus,
)
async def payment_insurance_check(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PaymentInsuranceStatus:
    """Whether lapsed mandatory insurance blocks this pay application."""
    from app.modules.subcontractors.insurance import InsuranceComplianceService  # noqa: PLC0415

    await _verify_payment_application_project(payment_id, user_id, session, SubcontractorService(session))
    return PaymentInsuranceStatus.model_validate(await InsuranceComplianceService(session).payment_status(payment_id))


@router.post(
    "/payment-applications/{payment_id}/insurance-override",
    response_model=InsuranceOverrideView,
    status_code=201,
)
async def payment_insurance_override(
    payment_id: uuid.UUID,
    data: InsuranceOverrideRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.override_insurance")),
) -> InsuranceOverrideView:
    """Manager override of the insurance gate, with a recorded reason (audit trail)."""
    from app.modules.subcontractors.insurance import InsuranceComplianceService  # noqa: PLC0415

    await _verify_payment_application_project(payment_id, user_id, session, SubcontractorService(session))
    row = await InsuranceComplianceService(session).override(payment_id, reason=data.reason, user_id=user_id)
    return InsuranceOverrideView.model_validate(row)


@router.get(
    "/insurance/project/{project_id}",
    response_model=ProjectInsuranceDashboard,
)
async def project_insurance_dashboard(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> ProjectInsuranceDashboard:
    """Insurance compliance dashboard for one project."""
    from app.modules.subcontractors.insurance import InsuranceComplianceService  # noqa: PLC0415

    await verify_project_access(project_id, user_id, session)
    data = await InsuranceComplianceService(session).project_dashboard(project_id)
    return ProjectInsuranceDashboard.model_validate(data)


@router.post("/insurance/alerts/run")
async def run_insurance_alerts(
    session: SessionDep,
    _user: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.override_insurance")),
) -> dict[str, int]:
    """Send the 30 / 14 / 0-day and expired certificate alerts not yet sent."""
    from app.modules.subcontractors.insurance import InsuranceComplianceService  # noqa: PLC0415

    return {"sent": await InsuranceComplianceService(session).run_expiry_alerts()}


# ── Subcontract changes (owner change -> subcontract change chain) ──────────


async def _change_service(session: SessionDep, user_id: str, change_id: uuid.UUID) -> SubcontractChangeService:
    svc = SubcontractChangeService(session)
    row = await svc.get(change_id)
    await verify_project_access(row.project_id, user_id, session)
    return svc


@router.get("/agreements/{agreement_id}/changes/", response_model=SubcontractChangeListResponse)
async def list_agreement_changes(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SubcontractChangeListResponse:
    """Every change to one subcontract agreement, oldest first."""
    await _verify_agreement_project(agreement_id, user_id, session, SubcontractorService(session))
    rows, total = await SubcontractChangeService(session).page_for_agreement(agreement_id, offset=offset, limit=limit)
    return SubcontractChangeListResponse(
        items=[SubcontractChangeResponse.of(r) for r in rows], total=total, offset=offset, limit=limit
    )


@router.get("/agreements/{agreement_id}/changes/sov-lines", response_model=SovChangeLineListResponse)
async def agreement_change_sov_lines(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> SovChangeLineListResponse:
    """Approved changes not yet billed, as candidate lines for the next payment application."""
    await _verify_agreement_project(agreement_id, user_id, session, SubcontractorService(session))
    rows = await SubcontractChangeService(session).sov_lines(agreement_id)
    return SovChangeLineListResponse(
        items=[SovChangeLine.of(r) for r in rows[offset : offset + limit]], total=len(rows), offset=offset, limit=limit
    )


@router.post("/changes/{change_id}/mark-billed/", response_model=SubcontractChangeResponse)
async def mark_subcontract_change_billed(
    change_id: uuid.UUID,
    data: MarkBilled,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.approve_change")),
) -> SubcontractChangeResponse:
    """Record the payment application that billed an approved change; a replay changes nothing."""
    svc = await _change_service(session, user_id, change_id)
    return SubcontractChangeResponse.of(await svc.mark_billed(change_id, data.application_id))


@router.post("/changes/", response_model=SubcontractChangeResponse, status_code=201)
async def create_subcontract_change(
    data: SubcontractChangeCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractChangeResponse:
    """Raise a change against a subcontract agreement, optionally linked to an owner change."""
    await _verify_agreement_project(data.agreement_id, user_id, session, SubcontractorService(session))
    row = await SubcontractChangeService(session).create(data, user_id=user_id)
    return SubcontractChangeResponse.of(row)


@router.post("/changes/from-owner-change/", response_model=list[SubcontractChangeResponse], status_code=201)
async def spawn_subcontract_changes(
    data: SpawnFromOwnerChange,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> list[SubcontractChangeResponse]:
    """Pass one owner change down to one or more subcontract agreements."""
    svc = SubcontractorService(session)
    for line in data.lines:
        await _verify_agreement_project(line.agreement_id, user_id, session, svc)
    rows = await SubcontractChangeService(session).spawn_from_owner_change(data, user_id=user_id)
    return [SubcontractChangeResponse.of(r) for r in rows]


@router.get("/changes/by-owner-change/{owner_change_type}/{owner_change_id}", response_model=OwnerChangeChainResponse)
async def owner_change_chain(
    owner_change_type: str,
    owner_change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> OwnerChangeChainResponse:
    """Owner value, subcontract cost and margin for one owner change."""
    svc = SubcontractChangeService(session)
    owner = await svc.owner_change(owner_change_type, owner_change_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Owner change not found")
    await verify_project_access(owner["project_id"], user_id, session)
    return await svc.chain(owner_change_type, owner_change_id)


@router.patch("/changes/{change_id}", response_model=SubcontractChangeResponse)
async def update_subcontract_change(
    change_id: uuid.UUID,
    data: SubcontractChangeUpdate,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractChangeResponse:
    svc = await _change_service(session, user_id, change_id)
    return SubcontractChangeResponse.of(await svc.update(change_id, data))


@router.post("/changes/{change_id}/submit/", response_model=SubcontractChangeResponse)
async def submit_subcontract_change(
    change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractChangeResponse:
    svc = await _change_service(session, user_id, change_id)
    return SubcontractChangeResponse.of(await svc.transition(change_id, "submitted", user_id))


@router.post("/changes/{change_id}/approve/", response_model=SubcontractChangeResponse)
async def approve_subcontract_change(
    change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    data: SubcontractChangeDecision | None = None,
    _perm: None = Depends(RequirePermission("subcontractors.approve_change")),
) -> SubcontractChangeResponse:
    """Approve: the agreement value and the cost-control commitment move by the change amount, once."""
    svc = await _change_service(session, user_id, change_id)
    note = data.note if data else ""
    return SubcontractChangeResponse.of(await svc.transition(change_id, "approved", user_id, note))


@router.post("/changes/{change_id}/reject/", response_model=SubcontractChangeResponse)
async def reject_subcontract_change(
    change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    data: SubcontractChangeDecision | None = None,
    _perm: None = Depends(RequirePermission("subcontractors.approve_change")),
) -> SubcontractChangeResponse:
    svc = await _change_service(session, user_id, change_id)
    note = data.note if data else ""
    return SubcontractChangeResponse.of(await svc.transition(change_id, "rejected", user_id, note))


@router.post("/changes/{change_id}/withdraw/", response_model=SubcontractChangeResponse)
async def withdraw_subcontract_change(
    change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> SubcontractChangeResponse:
    svc = await _change_service(session, user_id, change_id)
    return SubcontractChangeResponse.of(await svc.transition(change_id, "withdrawn", user_id))


@router.get("/changes/{change_id}/validate/")
async def validate_subcontract_change(
    change_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> dict[str, Any]:
    """Run the subcontract-change checks (owner link, amount, margin); read-only."""
    svc = await _change_service(session, user_id, change_id)
    return SubcontractorService._agreement_report_to_dict(await svc.validate(change_id))


# ── Progress statement of a pay application ──────────────────────────────


@router.get(
    "/payment-applications/{payment_id}/statement",
    response_model=PayAppStatementResponse,
)
async def get_pay_application_statement(
    payment_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PayAppStatementResponse:
    """Schedule-of-values statement of one pay application, and what the rules say about it.

    Per line: scheduled value, previous applications, this period, total
    completed to date, percent complete, retention and balance to finish. The
    previous figures come from the earlier approved pay applications of the same
    agreement only. The summary block carries the original sum, change orders,
    completed to date, retention held, previous certified and the amount due.
    """
    svc = SubcontractorService(session)
    await _verify_payment_application_project(payment_id, user_id, session, svc)
    return PayAppStatementResponse.model_validate(await svc.pay_app_statement(payment_id))


@router.get(
    "/agreements/{agreement_id}/progress-suggestion",
    response_model=ProgressSuggestionResponse,
)
async def suggest_pay_application_lines(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    as_of: str | None = Query(default=None, description="ISO date; the latest reading up to this day is used"),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> ProgressSuggestionResponse:
    """Amounts the next pay application could claim, from measured site progress. Saves nothing."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    return ProgressSuggestionResponse.model_validate(
        await svc.progress_suggestion(agreement_id, as_of=_optional_date(as_of, "as_of"))
    )


@router.post(
    "/agreements/{agreement_id}/statement-preview",
    response_model=PayAppStatementResponse,
)
async def preview_pay_application_statement(
    agreement_id: uuid.UUID,
    data: StatementPreviewRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> PayAppStatementResponse:
    """The statement a new pay application would carry for the typed lines. Saves nothing."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    return PayAppStatementResponse.model_validate(await svc.preview_statement(agreement_id, data))


# ── Agreement documents and the required-documents policy ────────────────

AGREEMENT_DOCUMENT_MAX_BYTES: int = 50 * 1024 * 1024
AGREEMENT_DOCUMENTS_DIR: Path = module_uploads_dir("subcontractors", "agreement_documents")
_ROLE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_]{0,39}$")


def _optional_date(raw: str | None, field: str):  # noqa: ANN202
    from datetime import date as _date  # noqa: PLC0415

    if not raw:
        return None
    try:
        return _date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field} is not a valid ISO date: {raw!r}",
        ) from None


@router.get(
    "/agreements/{agreement_id}/documents",
    response_model=AgreementDocumentListResponse,
)
async def list_agreement_documents(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> AgreementDocumentListResponse:
    """Files attached to a subcontract agreement, newest first."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    rows = await svc.agreement_documents.list_for_agreement(agreement_id)
    return AgreementDocumentListResponse(
        items=[AgreementDocumentResponse.model_validate(r) for r in rows[offset : offset + limit]],
        total=len(rows),
        offset=offset,
        limit=limit,
    )


@router.post(
    "/agreements/{agreement_id}/documents/upload",
    response_model=AgreementDocumentResponse,
    status_code=201,
)
async def upload_agreement_document(
    agreement_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    doc_role: str = Form(default="other"),
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    signed_date: str | None = Form(default=None),
    valid_until: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.update")),
) -> AgreementDocumentResponse:
    """Attach a file to an agreement under a document role.

    Magic-byte gated like a lien waiver: the first bytes are sniffed against
    :data:`ALLOWED_DOCUMENT_TYPES` (415 outside it), and the stored MIME type is
    the detected one, never the request header.
    """
    role = (doc_role or "other").strip().lower()
    if not _ROLE_SLUG.match(role):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid document role")
    signed = _optional_date(signed_date, "signed_date")
    until = _optional_date(valid_until, "valid_until")

    raw = await file.read(AGREEMENT_DOCUMENT_MAX_BYTES + 1)
    if len(raw) > AGREEMENT_DOCUMENT_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"file exceeds maximum size of {AGREEMENT_DOCUMENT_MAX_BYTES} bytes",
        )
    if not raw:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="file body is empty")
    try:
        detected = require_signature(
            raw[:SIGNATURE_BYTES_REQUIRED],
            ALLOWED_DOCUMENT_TYPES,
            filename=file.filename,
        )
    except FileSignatureMismatch as exc:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc

    svc = SubcontractorService(session)
    # IDOR-safe and before any disk write: an unknown agreement leaves no orphan file.
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    if await svc.agreements.get_by_id(agreement_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agreement not found")

    ext = Path(file.filename or "document.pdf").suffix[:12] or ".pdf"
    stored = f"{role}_{uuid.uuid4().hex[:10]}{ext}"
    target_dir = AGREEMENT_DOCUMENTS_DIR / str(agreement_id)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / stored).write_bytes(raw)
    except OSError:
        logger.exception("Failed to persist agreement document for %s", agreement_id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="storage error") from None

    entity = await svc.create_agreement_document(
        agreement_id=agreement_id,
        doc_role=role,
        title=(title or Path(file.filename or "").stem)[:500],
        filename=Path(file.filename or stored).name[:500],
        document_url=f"subcontractors/agreement_documents/{agreement_id}/{stored}",
        mime_type=mime_for_signature(detected),
        file_size=len(raw),
        signed_date=signed,
        valid_until=until,
        notes=notes,
        uploaded_by=user_id,
    )
    if role == "insurance":
        agreement = await svc.agreements.get_by_id(agreement_id)
        await svc.record_certificate_from_document(agreement, entity)
    await session.commit()
    await session.refresh(entity)
    return AgreementDocumentResponse.model_validate(entity)


async def _agreement_document_or_404(
    svc: SubcontractorService, agreement_id: uuid.UUID, document_id: uuid.UUID
) -> SubcontractDocument:
    entity = await svc.agreement_documents.get_by_id(document_id)
    if entity is None or entity.agreement_id != agreement_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return entity


@router.get("/agreements/{agreement_id}/documents/{document_id}/download")
async def download_agreement_document(
    agreement_id: uuid.UUID,
    document_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> StreamingResponse:
    """Download one attached file. The row, not the URL, decides which file is read."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    entity = await _agreement_document_or_404(svc, agreement_id, document_id)
    path = AGREEMENT_DOCUMENTS_DIR / str(agreement_id) / Path(entity.document_url).name
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found") from None
    return StreamingResponse(
        io.BytesIO(data),
        media_type=entity.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": attachment_disposition(entity.filename or path.name),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/agreements/{agreement_id}/documents/{document_id}", status_code=204)
async def delete_agreement_document(
    agreement_id: uuid.UUID,
    document_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.delete")),
) -> None:
    """Remove the record (the file stays on disk for audit, like a lien waiver)."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    await _agreement_document_or_404(svc, agreement_id, document_id)
    await svc.agreement_documents.delete(document_id)
    await session.commit()


@router.get(
    "/agreements/{agreement_id}/required-documents",
    response_model=RequiredDocumentStatus,
)
async def get_required_documents_status(
    agreement_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> RequiredDocumentStatus:
    """Which required documents this agreement lacks, and whether a gap blocks."""
    svc = SubcontractorService(session)
    await _verify_agreement_project(agreement_id, user_id, session, svc)
    return RequiredDocumentStatus.model_validate(await svc.required_documents_status(agreement_id))


@router.get("/document-policy", response_model=DocumentPolicyResponse)
async def get_document_policy(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("subcontractors.read")),
) -> DocumentPolicyResponse:
    """The required-documents policy, the roles the platform names, and national presets for a project."""
    from app.modules.subcontractors.validators import DOCUMENT_ROLES  # noqa: PLC0415

    svc = SubcontractorService(session)
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    policy = await svc.document_policy()
    return DocumentPolicyResponse(
        required=policy.required,
        enforcement=policy.enforcement,
        is_default=await svc.document_policy_is_default(),
        roles=list(DOCUMENT_ROLES),
        presets=await svc.document_presets(project_id),
    )


@router.put("/document-policy", response_model=DocumentPolicy)
async def put_document_policy(
    data: DocumentPolicy,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("subcontractors.configure_documents")),
) -> DocumentPolicy:
    """Set which documents every subcontract needs and whether a gap warns or blocks."""
    svc = SubcontractorService(session)
    policy = await svc.set_document_policy(data, user_id)
    await session.commit()
    return policy


from app.modules.subcontractors.terms_router import terms_router  # noqa: E402

router.include_router(terms_router)
