# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Submittals API routes.

Endpoints:
    GET    /                          - List submittals for a project (filters, sorting)
    GET    /summary/                  - Register header counts for a project
    GET    /vocabulary/               - Types, disciplines and outcome codes with labels
    POST   /                          - Create submittal
    GET    /{submittal_id}            - Get single submittal
    PATCH  /{submittal_id}            - Update submittal
    DELETE /{submittal_id}            - Delete submittal
    GET    /{submittal_id}/validate   - Report what is missing before filing
    POST   /{submittal_id}/submit     - Move to submitted status
    POST   /{submittal_id}/review     - Review (approve/reject/revise) [MANAGER]
    POST   /{submittal_id}/approve    - Final approval [MANAGER]
    GET    /{submittal_id}/attachments/ - List attachment refs
    POST   /{submittal_id}/attachments/upload/ - Direct magic-byte gated upload
    POST   /{submittal_id}/attachments/ - Link existing Document as attachment
    DELETE /{submittal_id}/attachments/{document_id} - Remove attachment ref
"""

import logging
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.file_signature import (
    SIGNATURE_BYTES_REQUIRED,
    FileSignatureMismatch,
)
from app.core.file_signature import (
    require as require_signature,
)
from app.core.i18n import get_locale
from app.core.project_time import project_today_for
from app.core.rate_limiter import approval_limiter
from app.core.storage import module_uploads_dir
from app.core.validation.messages import translate
from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    RequireRole,
    SessionDep,
    verify_project_access,
)
from app.modules.approval_routes.schemas import (
    InstanceResponse,
    StepStateResponse,
)
from app.modules.approval_routes.service import ApprovalRouteService
from app.modules.submittals.schemas import (
    DISCIPLINE_PATTERN,
    REVIEW_OUTCOME_PATTERN,
    SUBMITTAL_SORT_FIELDS,
    SUBMITTAL_TYPE_PATTERN,
    StartApprovalRequest,
    SubmittalApproveRequest,
    SubmittalCreate,
    SubmittalResponse,
    SubmittalReviewRequest,
    SubmittalUpdate,
)
from app.modules.submittals.service import SubmittalService
from app.modules.submittals.tracking import track

router = APIRouter(tags=["submittals"])

# Register and record exports (workbook and PDF). Included first, so the
# static "export" paths are matched before the "/{id}" routes below.
from app.modules.submittals.export_routes import export_router  # noqa: E402

router.include_router(export_router)

# The register header and the picker vocabularies: static paths too, so they
# are included before the "/{id}" routes for the same reason.
from app.modules.submittals.register_routes import register_router  # noqa: E402

router.include_router(register_router)
logger = logging.getLogger(__name__)

# Magic-byte allow-list for direct submittal-attachment uploads.
# Submittals are shop drawings, product data, samples, test reports -
# the realistic format set is PDFs, vector CAD (DWG/DXF/IFC/GLB), Office
# ZIP containers, and site photos. ``xml`` is excluded deliberately: the
# stdlib detector tolerates ``<html>...`` as XML and HTML payloads have
# repeatedly been XSS sinks across audited modules.
_ALLOWED_ATTACHMENT_TYPES = frozenset(
    {
        "pdf",
        "png",
        "jpeg",
        "gif",
        "webp",
        "heic",
        "heif",
        "tiff",
        "zip",
        "ole",
        "dwg",
        "dxf",
        "ifc",
        "glb",
    }
)

# On-disk storage for direct attachment uploads. The path mirrors
# correspondence (``uploads/<module>/<bucket>/``) so the prod backup
# already covers it; created lazily on first upload.
#
# Anchored on the platform data dir so it does not depend on the directory the
# process was launched from - that varies per deployment and on a per-machine
# Windows install is a Program Files folder nothing can be created in.
ATTACHMENTS_DIR = module_uploads_dir("submittals", "attachments")

# Per-file upload cap - submittal attachments occasionally include large
# RVT exports / BIM glTF files. 50 MB matches the documents-module cap
# in v4.2.3 and bounds memory at a couple of attachments per request.
_MAX_UPLOAD_BYTES = 200 * 1024 * 1024


def _get_service(session: SessionDep) -> SubmittalService:
    return SubmittalService(session)


async def _fetch_user_names(
    session: AsyncSession,
    user_ids: Iterable[str | None],
) -> dict[str, str]:
    """Resolve ``ball_in_court`` user UUIDs -> display name in one round trip.

    Returns a dict keyed by the string form of the user UUID. Unknown IDs
    (user deleted, typo in the string, etc.) just don't appear in the map,
    so the caller falls back to showing the raw UUID. Mirrors the
    ``_fetch_vendor_names`` pattern used by the procurement module.
    """
    from app.modules.users.models import User

    ids: set[uuid.UUID] = set()
    for raw in user_ids:
        if not raw:
            continue
        try:
            ids.add(uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            continue
    if not ids:
        return {}
    rows = (await session.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    out: dict[str, str] = {}
    for u in rows:
        name = (u.full_name or "").strip() or (u.email or "").split("@", 1)[0]
        if name:
            out[str(u.id)] = name
    return out


async def _name_map(session: AsyncSession, submittals: Iterable[object]) -> dict[str, str]:
    """Names for one page of submittals: who holds the ball, and the supplier.

    ``supplier`` holds a contact id or a typed name, like ``submitted_by_org``,
    so it goes through the shared party lookup. That lookup is skipped when no
    row names a supplier, which keeps a page of older rows at one query.
    """
    rows = list(submittals)
    people: list[object] = [getattr(s, "ball_in_court", None) for s in rows]
    for s in rows:
        people.extend(getattr(s, "distribution_list", None) or [])
    names = await _fetch_user_names(session, people)  # type: ignore[arg-type]
    suppliers = [getattr(s, "supplier", None) for s in rows]
    if any(suppliers):
        from app.core.party_names import resolve_party_names

        names.update(await resolve_party_names(session, suppliers))
    return names


def _supplier_name(supplier: object, names: dict[str, str]) -> str | None:
    """The supplier as a name: the resolved contact, or the text as typed."""
    text = str(supplier or "").strip()
    if not text:
        return None
    if text in names:
        return names[text]
    try:
        uuid.UUID(text)
    except ValueError:
        return text
    return None  # an id nobody answers to; the client shows the raw value


def _iso(value: object) -> str | None:
    return value.isoformat() if value is not None else None  # type: ignore[attr-defined]


async def _site_today(session: Any, project_id: Any) -> str:
    return (await project_today_for(session, project_id)).isoformat()


def _to_response(item: object, name_map: dict[str, str] | None = None, today: str | None = None) -> SubmittalResponse:
    names = name_map or {}
    ball = str(item.ball_in_court) if item.ball_in_court else None  # type: ignore[attr-defined]
    meta = getattr(item, "metadata_", {}) or {}
    figures = track(item, today or SubmittalService._today())
    supplier = getattr(item, "supplier", None)
    history = getattr(item, "review_history", None)
    drawings = getattr(item, "linked_drawing_ids", None)
    raw_distribution = getattr(item, "distribution_list", None)
    distribution = [str(u) for u in raw_distribution] if isinstance(raw_distribution, list) else []
    return SubmittalResponse(
        id=item.id,  # type: ignore[attr-defined]
        project_id=item.project_id,  # type: ignore[attr-defined]
        submittal_number=item.submittal_number,  # type: ignore[attr-defined]
        title=item.title,  # type: ignore[attr-defined]
        spec_section=item.spec_section,  # type: ignore[attr-defined]
        submittal_type=item.submittal_type,  # type: ignore[attr-defined]
        status=item.status,  # type: ignore[attr-defined]
        ball_in_court=ball,
        ball_in_court_name=names.get(ball) if ball else None,
        current_revision=item.current_revision,  # type: ignore[attr-defined]
        submitted_by_org=item.submitted_by_org,  # type: ignore[attr-defined]
        reviewer_id=str(item.reviewer_id) if item.reviewer_id else None,  # type: ignore[attr-defined]
        approver_id=str(item.approver_id) if item.approver_id else None,  # type: ignore[attr-defined]
        date_submitted=item.date_submitted,  # type: ignore[attr-defined]
        date_required=item.date_required,  # type: ignore[attr-defined]
        date_returned=item.date_returned,  # type: ignore[attr-defined]
        linked_boq_item_ids=item.linked_boq_item_ids or [],  # type: ignore[attr-defined]
        created_by=item.created_by,  # type: ignore[attr-defined]
        metadata=meta,
        description=meta.get("description"),
        review_notes=meta.get("review_notes"),
        discipline=getattr(item, "discipline", None),
        manufacturer=getattr(item, "manufacturer", None),
        model_reference=getattr(item, "model_reference", None),
        country_of_origin=getattr(item, "country_of_origin", None),
        supplier=supplier,
        supplier_name=_supplier_name(supplier, names),
        review_period_days=getattr(item, "review_period_days", None),
        required_on_site_date=getattr(item, "required_on_site_date", None),
        long_lead=getattr(item, "long_lead", False) is True,
        lead_time_weeks=getattr(item, "lead_time_weeks", None),
        linked_drawing_ids=[str(d) for d in drawings] if isinstance(drawings, list) else [],
        distribution_list=distribution,
        distribution_names=[names[u] for u in distribution if u in names],
        review_history=[e for e in history if isinstance(e, dict)] if isinstance(history, list) else [],
        review_outcome=figures.outcome,
        review_code=figures.code,
        may_proceed=figures.may_proceed,
        resubmit_for_record=figures.resubmit_for_record,
        days_in_review=figures.days_in_review,
        review_due_date=_iso(figures.review_due_date),
        review_overdue_days=figures.review_overdue_days,
        approval_needed_by=_iso(figures.approval_needed_by),
        approval_late_days=figures.approval_late_days,
        submit_by_date=_iso(figures.submit_by_date),
        created_at=item.created_at,  # type: ignore[attr-defined]
        updated_at=item.updated_at,  # type: ignore[attr-defined]
    )


@router.get(
    "/",
    response_model=list[SubmittalResponse],
    dependencies=[Depends(RequirePermission("submittals.read"))],
)
async def list_submittals(
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    type_filter: str | None = Query(default=None, alias="type", pattern=SUBMITTAL_TYPE_PATTERN),
    discipline: str | None = Query(default=None, pattern=DISCIPLINE_PATTERN),
    outcome: str | None = Query(default=None, pattern=REVIEW_OUTCOME_PATTERN),
    review_code: str | None = Query(default=None, max_length=20),
    long_lead: bool | None = Query(default=None),
    review_overdue: bool | None = Query(default=None),
    approval_late: bool | None = Query(default=None),
    sort: str | None = Query(default=None, pattern=rf"^({'|'.join(SUBMITTAL_SORT_FIELDS)})$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    service: SubmittalService = Depends(_get_service),
) -> list[SubmittalResponse]:
    """List a project's submittals.

    ``type=shop_drawing`` is the shop drawing register and ``type=product_data``
    the material approval register: one register, filtered. ``outcome`` is the
    reviewer's decision and ``review_code`` the mark as stamped.
    ``review_overdue`` and ``approval_late`` are measured as of today.
    """
    await verify_project_access(project_id, user_id, session)
    submittals, _ = await service.list_submittals(
        project_id,
        offset=offset,
        limit=limit,
        status_filter=status_filter,
        submittal_type=type_filter,
        discipline=discipline,
        review_outcome=outcome,
        review_code=review_code,
        long_lead=long_lead,
        review_overdue=review_overdue,
        approval_late=approval_late,
        sort=sort,
        descending=order == "desc",
    )
    name_map = await _name_map(session, submittals)
    today = await _site_today(session, project_id)
    return [_to_response(s, name_map, today) for s in submittals]


@router.post("/", response_model=SubmittalResponse, status_code=201)
async def create_submittal(
    data: SubmittalCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("submittals.create")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    await verify_project_access(data.project_id, user_id, session)
    submittal = await service.create_submittal(data, user_id=user_id)
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.get(
    "/{submittal_id}",
    response_model=SubmittalResponse,
    dependencies=[Depends(RequirePermission("submittals.read"))],
)
async def get_submittal(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.patch("/{submittal_id}", response_model=SubmittalResponse)
async def update_submittal(
    submittal_id: uuid.UUID,
    data: SubmittalUpdate,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    submittal = await service.update_submittal(submittal_id, data)
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.delete("/{submittal_id}", status_code=204)
async def delete_submittal(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("submittals.delete")),
    service: SubmittalService = Depends(_get_service),
) -> None:
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    await service.delete_submittal(submittal_id)


@router.get("/{submittal_id}/validate/")
async def validate_submittal(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("submittals.read")),
    service: SubmittalService = Depends(_get_service),
) -> dict[str, Any]:
    """Report what is missing on a submittal before it is filed.

    Read-only: it changes nothing and refuses nothing. Submission runs the same
    checks and records the findings on the state-change line, so this endpoint
    is where to look first rather than where the problem is discovered.
    """
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    return await service.validate_submittal(submittal_id)


@router.post("/{submittal_id}/submit/", response_model=SubmittalResponse)
async def submit_submittal(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    """Move a submittal from draft to submitted."""
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    submittal = await service.submit_submittal(submittal_id)
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.post(
    "/{submittal_id}/review/",
    response_model=SubmittalResponse,
    # Reviewer-role gate: approve / reject / revise-and-resubmit are
    # contract-level decisions that touch payment scheduling downstream.
    # A plain editor with ``submittals.update`` (e.g. an admin assistant
    # entering submittal metadata) must NOT be able to drive the decision.
    dependencies=[Depends(RequireRole("manager"))],
)
async def review_submittal(
    submittal_id: uuid.UUID,
    body: SubmittalReviewRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    """Review a submittal (approve, reject, revise and resubmit, etc.).

    Requires the ``manager`` role (or higher). The base
    ``submittals.update`` permission alone is not sufficient.
    """
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    submittal = await service.review_submittal(
        submittal_id,
        body.status,
        reviewer_id=user_id,
        notes=body.notes,
        code=body.code,
        resubmit_for_record=body.resubmit_for_record,
    )
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.post(
    "/{submittal_id}/approve/",
    response_model=SubmittalResponse,
    # See note on /review/. Final approval is the most consequential
    # FSM transition and must be MANAGER-or-higher only.
    dependencies=[Depends(RequireRole("manager"))],
)
async def approve_submittal(
    submittal_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    body: SubmittalApproveRequest | None = None,
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    """Final approval of a submittal.

    Requires the ``manager`` role (or higher). An optional body may carry the
    approver's ``notes``, which are persisted into the submittal metadata.
    """
    allowed, _ = approval_limiter.is_allowed(str(user_id))
    if not allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Rate limit exceeded. Try again later.",
        )
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    submittal = await service.approve_submittal(
        submittal_id,
        approver_id=user_id,
        notes=body.notes if body else None,
        code=body.code if body else None,
    )
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


@router.post(
    "/{submittal_id}/close/",
    response_model=SubmittalResponse,
    dependencies=[Depends(RequireRole("manager"))],
)
async def close_submittal(
    submittal_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> SubmittalResponse:
    """Close an approved, approved-as-noted or rejected submittal (manager or higher)."""
    existing = await service.get_submittal(submittal_id)
    await verify_project_access(existing.project_id, str(user_id), session)
    submittal = await service.close_submittal(submittal_id, closed_by=user_id)
    name_map = await _name_map(session, [submittal])
    return _to_response(submittal, name_map, await _site_today(session, submittal.project_id))


# ── Approval workflow (feature 06) ─────────────────────────────────────────
#
# Thin convenience surface that resolves the submittal's project scope and
# delegates to the generic approval-routes engine, so a caller never has to
# know the submittal's project id or juggle two modules. The decide / cancel
# actions stay on the generic ``/approval-routes/instances/{id}`` endpoints
# (the frontend already calls them and they carry the engine's race guard).


async def _instance_to_response(
    instance: object,
    engine: ApprovalRouteService,
) -> InstanceResponse:
    """Serialise an engine instance + its step states (mirror of the engine router)."""
    states = await engine.list_step_states(instance.id)  # type: ignore[attr-defined]
    payload = InstanceResponse.model_validate(instance)
    payload.step_states = [StepStateResponse.model_validate(s) for s in states]
    return payload


@router.post(
    "/{submittal_id}/route/",
    response_model=InstanceResponse,
    status_code=201,
    # Both verbs: starting a routed sign-off touches the submittal (it moves
    # the FSM into review) and creates an approval instance. Requiring both
    # keeps RBAC consistent with the engine surface, mirroring the RFI
    # create-variation double-permission pattern.
    dependencies=[
        Depends(RequirePermission("submittals.update")),
        Depends(RequirePermission("approval_routes.write")),
    ],
)
async def start_submittal_approval(
    submittal_id: uuid.UUID,
    body: StartApprovalRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: SubmittalService = Depends(_get_service),
) -> InstanceResponse:
    """Start a routed approval workflow against a submittal.

    Resolves project scope from the submittal (IDOR-safe), then delegates to
    the approval-routes engine. The engine rejects a second pending workflow
    on the same submittal with 409.
    """
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    instance = await service.start_approval(submittal_id, body.route_id, started_by=user_id)
    return await _instance_to_response(instance, ApprovalRouteService(session))


@router.get(
    "/{submittal_id}/route/",
    response_model=InstanceResponse | None,
    dependencies=[Depends(RequirePermission("submittals.read"))],
)
async def get_submittal_approval(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SubmittalService = Depends(_get_service),
) -> InstanceResponse | None:
    """Return the latest approval instance on a submittal, or null if none."""
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    instance = await service.get_latest_approval(submittal_id)
    if instance is None:
        return None
    return await _instance_to_response(instance, ApprovalRouteService(session))


# ── Attachments ──────────────────────────────────────────────────────────
#
# Two flavours of attachment:
#   * Direct upload (``POST /attachments/upload/``) - raw bytes pass through
#     the magic-byte gate before they are written to disk. New in R4+R5,
#     mirroring correspondence / compliance_docs / punchlist gates.
#   * Document link (``POST /attachments/``) - references an already-
#     uploaded ``Document`` row by id. Retained for backwards compat with
#     existing front-end flows; the magic-byte gate runs in the documents
#     module at the original upload site.


class AttachmentLinkRequest(BaseModel):
    """Request body for linking a document as a submittal attachment."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    document_id: uuid.UUID
    label: str = Field(default="", max_length=255)


class AttachmentResponse(BaseModel):
    """Attachment reference returned from the API."""

    document_id: uuid.UUID
    label: str = ""
    added_by: str = ""
    added_at: str = ""
    # True for direct uploads, which the download route can serve; linked
    # documents are fetched through the documents module.
    downloadable: bool = False
    size_bytes: int | None = None


@router.get(
    "/{submittal_id}/attachments/",
    response_model=list[AttachmentResponse],
    dependencies=[Depends(RequirePermission("submittals.read"))],
)
async def list_submittal_attachments(
    submittal_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SubmittalService = Depends(_get_service),
) -> list[AttachmentResponse]:
    """List attachments linked to a submittal."""
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    meta = dict(getattr(submittal, "metadata_", {}) or {})
    attachments_raw = meta.get("attachments", [])
    if not isinstance(attachments_raw, list):
        return []
    out: list[AttachmentResponse] = []
    for a in attachments_raw:
        if not isinstance(a, dict):
            continue
        try:
            out.append(
                AttachmentResponse(
                    document_id=uuid.UUID(str(a.get("document_id", ""))),
                    label=str(a.get("label", "")),
                    added_by=str(a.get("added_by", "")),
                    added_at=str(a.get("added_at", "")),
                    downloadable=bool(a.get("path")),
                    size_bytes=a.get("size_bytes") if isinstance(a.get("size_bytes"), int) else None,
                )
            )
        except (ValueError, TypeError):
            continue
    return out


@router.get(
    "/{submittal_id}/attachments/{document_id}/download/",
    dependencies=[Depends(RequirePermission("submittals.read"))],
)
async def download_submittal_attachment(
    submittal_id: uuid.UUID,
    document_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SubmittalService = Depends(_get_service),
) -> FileResponse:
    """Serve a directly uploaded attachment; the stored name is server-derived."""
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    meta = dict(getattr(submittal, "metadata_", {}) or {})
    entry = next(
        (
            a
            for a in (meta.get("attachments") or [])
            if isinstance(a, dict) and str(a.get("document_id")) == str(document_id) and a.get("path")
        ),
        None,
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    # Only the final path component is trusted, so a poisoned entry cannot leave the uploads dir.
    filepath = ATTACHMENTS_DIR / Path(str(entry["path"])).name
    if not filepath.is_file():
        raise HTTPException(status_code=404, detail="Attachment file is missing")
    label = str(entry.get("label") or "").strip()
    ext = filepath.suffix
    download_name = filepath.name if not label else (label if label.lower().endswith(ext.lower()) else label + ext)
    return FileResponse(filepath, filename=download_name)


@router.post(
    "/{submittal_id}/attachments/upload/",
    response_model=AttachmentResponse,
    status_code=201,
)
async def upload_submittal_attachment(
    submittal_id: uuid.UUID,
    session: SessionDep,
    file: UploadFile = File(...),
    label: str = "",
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> AttachmentResponse:
    """Directly upload an attachment (magic-byte validated).

    Unlike :func:`add_submittal_attachment` which links a pre-uploaded
    Document by ID, this endpoint accepts the raw bytes and inspects the
    magic bytes via :func:`require_signature`. ``Content-Type`` and
    extension are attacker-controlled, so only the detector decides what
    we keep on disk. Mirrors the v4.2.1 punchlist gate and v4.2.3 photo
    upload gate. The stored filename is server-derived to prevent path
    poisoning, and the body is bounded by :data:`_MAX_UPLOAD_BYTES` to
    cap memory.
    """
    from datetime import UTC, datetime

    # IDOR gate must run BEFORE we read any bytes - a caller without
    # project access never causes us to touch the disk or learn whether
    # the submittal exists.
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)

    # Reject closed submittals - they're terminal and should not accept
    # late attachments. ``draft`` and the active FSM states are fine.
    if submittal.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot attach files to a closed submittal",
        )

    # Snapshot row attributes BEFORE update_fields - that helper expires
    # the ORM row so a later lazy-attribute access (project_id, status)
    # would trigger MissingGreenlet under async context.
    project_id_s = str(submittal.project_id)

    try:
        content = await file.read()
    except Exception as exc:
        logger.exception(
            "Unable to read attachment upload for submittal %s",
            submittal_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to read uploaded attachment",
        ) from exc

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload cap",
        )

    try:
        detected = require_signature(
            content[:SIGNATURE_BYTES_REQUIRED],
            _ALLOWED_ATTACHMENT_TYPES,
            filename=file.filename,
        )
    except FileSignatureMismatch as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(exc),
        ) from exc

    # Server-derived filename. Extension is from client's name purely as
    # a hint for OS file managers; the magic-byte gate above decided.
    ext = Path(file.filename or "attachment.bin").suffix or ".bin"
    ext = ext.replace("/", "").replace("\\", "")
    safe_name = f"{submittal_id}_{uuid.uuid4().hex[:8]}{ext}"
    filepath = ATTACHMENTS_DIR / safe_name

    # mkdir inside the try: it is the call that fails on an unwritable storage
    # root, and outside the try that failure escaped as a bare 500.
    try:
        ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        filepath.write_bytes(content)
    except Exception as exc:
        logger.exception(
            "Unable to save attachment for submittal %s",
            submittal_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save attachment - storage error",
        ) from exc

    relative_path = f"submittals/attachments/{safe_name}"
    now = datetime.now(UTC).isoformat()
    entry = {
        "document_id": str(uuid.uuid4()),
        "path": relative_path,
        "label": (label or file.filename or "")[:255],
        "added_by": str(user_id) if user_id else "",
        "added_at": now,
        "detected_type": detected,
        "size_bytes": len(content),
    }
    meta = dict(getattr(submittal, "metadata_", {}) or {})
    attachments: list[dict] = list(meta.get("attachments", []) or [])
    attachments.append(entry)
    meta["attachments"] = attachments
    await service.repo.update_fields(submittal_id, metadata_=meta)

    logger.info(
        "submittal.attachment_uploaded %s",
        {
            "event": "submittal.attachment_uploaded",
            "submittal_id": str(submittal_id),
            "project_id": project_id_s,
            "actor_id": str(user_id) if user_id else None,
            "detected_type": detected,
            "size_bytes": len(content),
            "path": relative_path,
        },
    )

    return AttachmentResponse(
        document_id=uuid.UUID(entry["document_id"]),
        label=entry["label"],
        added_by=entry["added_by"],
        added_at=entry["added_at"],
    )


@router.post(
    "/{submittal_id}/attachments/",
    response_model=AttachmentResponse,
    status_code=201,
)
async def add_submittal_attachment(
    submittal_id: uuid.UUID,
    data: AttachmentLinkRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("submittals.update")),
    service: SubmittalService = Depends(_get_service),
) -> AttachmentResponse:
    """Link an existing Document to a submittal.

    The Document must already exist (upload via ``POST /api/documents/``);
    this endpoint creates the association and stores it inside the
    submittal's metadata - no new table required.
    """
    from datetime import UTC, datetime

    from app.modules.documents.repository import DocumentRepository

    # Verify the document exists and is accessible.
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_by_id(data.document_id)
    if document is None:
        raise HTTPException(status_code=404, detail=translate("errors.document_not_found", locale=get_locale()))

    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    meta = dict(getattr(submittal, "metadata_", {}) or {})
    attachments: list[dict] = list(meta.get("attachments", []) or [])

    # Reject duplicates - idempotency for retry-safe clients.
    if any(str(a.get("document_id")) == str(data.document_id) for a in attachments if isinstance(a, dict)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document already attached to this submittal",
        )

    now = datetime.now(UTC).isoformat()
    entry = {
        "document_id": str(data.document_id),
        "label": data.label or getattr(document, "name", ""),
        "added_by": str(user_id) if user_id else "",
        "added_at": now,
    }
    attachments.append(entry)
    meta["attachments"] = attachments

    # Persist through the repository so the write goes through the same path
    # as the rest of the module (same pattern as BUG-122/123).
    await service.repo.update_fields(submittal_id, metadata_=meta)

    return AttachmentResponse(**entry)


@router.delete(
    "/{submittal_id}/attachments/{document_id}",
    status_code=204,
    dependencies=[Depends(RequirePermission("submittals.update"))],
)
async def remove_submittal_attachment(
    submittal_id: uuid.UUID,
    document_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: SubmittalService = Depends(_get_service),
) -> None:
    """Remove a document attachment reference from a submittal.

    Does not delete the underlying Document - use
    ``DELETE /api/documents/{id}`` for that.
    """
    submittal = await service.get_submittal(submittal_id)
    await verify_project_access(submittal.project_id, str(user_id), session)
    meta = dict(getattr(submittal, "metadata_", {}) or {})
    attachments: list[dict] = list(meta.get("attachments", []) or [])

    new_list = [a for a in attachments if isinstance(a, dict) and str(a.get("document_id")) != str(document_id)]
    if len(new_list) == len(attachments):
        raise HTTPException(status_code=404, detail="Attachment not found")

    meta["attachments"] = new_list
    await service.repo.update_fields(submittal_id, metadata_=meta)
