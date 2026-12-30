# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠BOQ API routes.

Endpoints:
    POST   /boqs/                              - Create a new BOQ
    GET    /boqs/?project_id=xxx               - List BOQs for a project
    POST   /boqs/by-projects/                  - List BOQs for several projects in one call
    GET    /boqs/templates                     - List available BOQ templates
    POST   /boqs/from-template                 - Create a BOQ from a template
    GET    /boqs/{boq_id}                      - Get BOQ with all positions
    PATCH  /boqs/{boq_id}                      - Update BOQ metadata
    DELETE /boqs/{boq_id}                      - Delete BOQ and all positions
    GET    /boqs/{boq_id}/structured           - Full BOQ with sections + markups
    GET    /boqs/{boq_id}/activity             - Activity log for a BOQ
    POST   /boqs/{boq_id}/positions            - Add a position to a BOQ
    POST   /boqs/{boq_id}/positions/bulk      - Bulk insert multiple positions
    PATCH  /boqs/{boq_id}/positions/bulk-update - v3.12 Stream A: bulk field/factor/find-replace update
    POST   /boqs/{boq_id}/positions/{position_id}/restore-field - v3.12 Stream A: restore one field from a log entry
    PATCH  /positions/{position_id}            - Update a position
    PATCH  /positions/{position_id}/resources/{resource_idx}/variant/
                                               - Re-pick variant on a resource row
    DELETE /positions/{position_id}            - Delete a position
    POST   /boqs/{boq_id}/positions/reorder   - Reorder positions via drag-and-drop
    POST   /boqs/{boq_id}/sections             - Create a section header
    POST   /boqs/{boq_id}/markups              - Add a markup line
    PATCH  /boqs/{boq_id}/markups/{markup_id}  - Update a markup
    DELETE /boqs/{boq_id}/markups/{markup_id}  - Delete a markup
    POST   /boqs/{boq_id}/markups/apply-defaults - Apply regional default markups
    POST   /boqs/{boq_id}/duplicate            - Duplicate a BOQ with all data
    POST   /boqs/{boq_id}/scenarios/           - Create a what-if scenario from a baseline BOQ
    POST   /positions/{position_id}/duplicate  - Duplicate a single position
    POST   /boqs/{boq_id}/lock                 - Lock BOQ (prevent edits)
    POST   /boqs/{boq_id}/unlock               - Unlock BOQ (admin/manager only)
    POST   /boqs/{boq_id}/recalculate-rates    - Recalculate unit_rates from resources
    POST   /boqs/{boq_id}/validate             - Validate a BOQ against rule sets
    GET    /boqs/{boq_id}/export/csv           - Export BOQ as CSV
    GET    /boqs/{boq_id}/export/excel         - Export BOQ as Excel (xlsx)
    GET    /boqs/{boq_id}/export/pdf           - Export BOQ as PDF report
    GET    /boqs/{boq_id}/export/gaeb          - Export BOQ as GAEB XML 3.3 (X83)
    POST   /boqs/{boq_id}/import/excel         - Import positions from Excel/CSV
    POST   /boqs/{boq_id}/import/smart         - Smart import: any file via AI (incl. CAD/BIM)
    POST   /import/preview                     - Preview a BOQ file without importing
    GET    /boqs/{boq_id}/abc-report          - Pareto / ABC ranking of positions by cost
    GET    /boqs/{boq_id}/resource-summary    - Aggregated resource summary across positions
    GET    /boqs/{boq_id}/cost-breakdown     - Cost breakdown by resource category
    GET    /boqs/{boq_id}/sensitivity       - Sensitivity analysis (tornado chart)
    GET    /boqs/{boq_id}/cost-risk        - Monte Carlo cost risk simulation
    GET    /positions/{id}/quantity-links     - List model→position quantity links
    POST   /positions/{id}/quantity-links     - Bind a position quantity to BIM elements
    DELETE /positions/{id}/quantity-links/{lid} - Delete a quantity link
    PATCH  /positions/{id}/quantity-links/{lid} - Replace imposed variables of a link
    GET    /boqs/{id}/quantity-links          - Every link of a bill with its health
    POST   /boqs/{id}/quantity-links/refresh  - Re-pull bound quantities (review only)
    POST   /boqs/{id}/quantity-links/apply    - Apply re-pulled quantities (confirm)
    GET    /boqs/{id}/compare/{other_id}      - Line-level compare of two BOQs
    GET    /projects/{project_id}/activity     - Activity log for a project
    POST   /boqs/classify                    - AI: suggest classification codes
    POST   /boqs/suggest-rate                - AI: suggest market rate
    POST   /boqs/{boq_id}/check-anomalies   - AI: detect pricing anomalies
"""

import asyncio
import base64
import csv
import hashlib
import io
import json
import logging
import re
import tempfile
import uuid
import zipfile
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.modules.boq.copilot_service import BOQCopilotService
    from app.modules.boq.importers import ImportedBOQ
    from app.modules.boq.models import BOQ, BOQSnapshot

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.content_disposition import attachment_disposition
from app.core.csv_safety import neutralise_formula
from app.core.file_signature import detect as detect_signature
from app.core.i18n import get_locale
from app.core.i18n import t as translate
from app.core.regional_format import format_date, project_country, sheet_date_pattern
from app.core.upload_guards import reject_if_xlsx_bomb
from app.core.upload_limits import read_upload_limited
from app.core.validation.messages import translate
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.boq import cost_risk_engine as cre
from app.modules.boq.abc_report import AbcReport, build_abc_report
from app.modules.boq.ai_provenance import AI_MARK_TOKEN, ai_mark_text, ai_origin
from app.modules.boq.branch_router import branch_router
from app.modules.boq.budget_basis import is_priced_leaf, is_section_row
from app.modules.boq.change_review_router import change_review_router
from app.modules.boq.copilot_schemas import (
    CopilotApplyRequest,
    CopilotApplyResponse,
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotMessageOut,
    CopilotReviewRequest,
    CopilotReviewResponse,
)
from app.modules.boq.estimate_tools_router import estimate_tools_router
from app.modules.boq.exchange_fidelity_router import exchange_fidelity_router
from app.modules.boq.exchange_fidelity_service import with_exchange_fidelity
from app.modules.boq.exchange_formats import ExchangeCatalogue, build_catalogue
from app.modules.boq.final_price import pricing_metadata
from app.modules.boq.gaeb_exchange_router import gaeb_exchange_router
from app.modules.boq.importers._encoding import is_malformed_cell, parse_numeric_cell
from app.modules.boq.importers.excel import (
    _parse_csv,
    _parse_rows_from_csv,
    _parse_rows_from_excel,
    _rows_to_positions,
    partition_summary_rows,
    summary_row_warning,
)
from app.modules.boq.markup_templates import DEFAULT_MARKUP_TEMPLATES
from app.modules.boq.pdf_details_router import pdf_details_router
from app.modules.boq.position_image_router import position_image_router
from app.modules.boq.position_images import image_id_of, require_usable_image
from app.modules.boq.rate_card_router import rate_card_router
from app.modules.boq.resource_review_router import resource_review_router
from app.modules.boq.roundtrip import (
    EXPORT_META_SHEET,
    ID_COLUMN_HEADER,
    ROW_VERSION_COLUMN_HEADER,
    ApplyChoices,
    RoundTripRow,
    diff_import_rows,
    field_changes,
    is_formula_id,
    normalise_id,
    parse_row_version,
)
from app.modules.boq.schemas import (
    ActivityLogList,
    AIChatRequest,
    AIChatResponse,
    AnomalyCheckResponse,
    AnomalyResponse,
    ApplyRiskContingencyRequest,
    BOQCompareResponse,
    BOQCreate,
    BOQFromTemplateRequest,
    BOQListByProjectsRequest,
    BOQListItem,
    BOQQuantityFactorResult,
    BOQQuantityFactorUpdate,
    BOQResponse,
    BOQRevisionLineage,
    BOQStatisticsResponse,
    BOQUpdate,
    BOQWithPositions,
    BOQWithSections,
    BulkPositionUpdate,
    BulkUpdateResult,
    CheckScopeRequest,
    CheckScopeResponse,
    ClassificationSuggestion,
    ClassifiedElement,
    ClassifyElementsRequest,
    ClassifyElementsResponse,
    ClassifyRequest,
    ClassifyResponse,
    CO2AssignRequest,
    CO2EnrichResponse,
    CO2MaterialBreakdown,
    CostBreakdownResponse,
    CostItemSearchRequest,
    CostItemSearchResponse,
    CostItemSearchResult,
    CostRiskCdfPoint,
    CostRiskDriver,
    CostRiskHistogramBin,
    CostRiskPercentiles,
    CostRiskResponse,
    CostRollupItem,
    EnhanceDescriptionRequest,
    EnhanceDescriptionResponse,
    EscalateRateRequest,
    EscalateRateResponse,
    EscalationFactors,
    EstimateClassificationResponse,
    LineItemResponse,
    MarkupCreate,
    MarkupListResponse,
    MarkupResponse,
    MarkupUpdate,
    PeerLinkRequest,
    PeerLinkResponse,
    PositionCO2Detail,
    PositionComposition,
    PositionCreate,
    PositionLinksResponse,
    PositionResponse,
    PositionUpdate,
    PrerequisiteItem,
    PriceAlignmentApplyRequest,
    PriceAlignmentApplyResult,
    PriceAlignmentPreview,
    PricingAnomaly,
    QuantityLinkApplyRequest,
    QuantityLinkApplyResponse,
    QuantityLinkCreate,
    QuantityLinkRefreshResponse,
    QuantityLinkResponse,
    QuantityLinkUpdate,
    RateMatch,
    ResourceCodeLookupResponse,
    ResourcePositionRef,
    ResourceSummaryItem,
    ResourceSummaryResponse,
    ResourceTypeSummary,
    RestoreFieldRequest,
    RestoreFieldResponse,
    RestructureRequest,
    RestructureResult,
    RiskContingencyStatus,
    ScenarioCreate,
    ScopeMissingItem,
    SectionCreate,
    SensitivityItem,
    SensitivityResponse,
    SheetEditedRow,
    SheetEditRequest,
    SheetEditResult,
    SnapshotCompareRequest,
    SnapshotCompareResponse,
    SnapshotCreate,
    SnapshotDetail,
    SnapshotPositionDiff,
    SnapshotResponse,
    SuggestPrerequisitesRequest,
    SuggestPrerequisitesResponse,
    SuggestRateRequest,
    SuggestRateResponse,
    SustainabilityResponse,
    TemplateInfo,
)
from app.modules.boq.service import (
    IMPORT_DEDUCTIONS_ROLE,
    MAX_NESTING_DEPTH,
    SECTION_UNITS,
    SNAPSHOT_TOTALS_KEY,
    BOQService,
    PricedLine,
    _currency_of_line,
    _position_currency,
    _round_currency,
    _str_to_float,
    build_position_response,
    exportable_positions,
    resource_fx_factor,
    total_flags,
)
from app.modules.boq.supplier_suggestion_router import supplier_suggestion_router
from app.modules.boq.template_schemas import (
    TemplateDetail,
    TemplateFromBOQRequest,
    TemplateIssue,
    TemplateWrite,
)
from app.modules.boq.template_service import TemplateService, row_to_detail
from app.modules.boq.template_service import summary as tpl_summary
from app.modules.boq.template_service import with_warnings as tpl_with_warnings
from app.modules.boq.units import GAEB_QU_MAX_CHARS, is_lump_sum_unit, to_gaeb_qu
from app.modules.boq.user_templates import validate_template
from app.modules.costs.repository import CostItemRepository
from app.modules.costs.resource_type import resource_type_of
from app.modules.measurement.presets import PRESETS as MEASUREMENT_PRESETS
from app.modules.price_breakdown.presets import PRESETS as PRICE_BREAKDOWN_PRESETS

router = APIRouter(tags=["boq"])

# The module loader mounts exactly one router per module, this one. Sub-routers
# that live in their own files answer nowhere until they are included here.
router.include_router(resource_review_router)
router.include_router(supplier_suggestion_router)
router.include_router(change_review_router)
router.include_router(estimate_tools_router)
router.include_router(gaeb_exchange_router)
router.include_router(exchange_fidelity_router)
router.include_router(branch_router)
router.include_router(pdf_details_router)
router.include_router(position_image_router)
router.include_router(rate_card_router)
_log = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> BOQService:
    return BOQService(session)


async def _stamp_creator(session: SessionDep, boq: Any, user_id: str) -> None:
    """Record who started ``boq``, so the author can delete it later."""
    try:
        boq.created_by = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        return
    await session.flush()


async def _require_delete_right(session: SessionDep, boq_id: uuid.UUID, user_id: str, payload: dict) -> None:
    """Allow a BOQ delete to ``boq.delete`` holders and to the BOQ's own author.

    ``boq.create`` is open to viewers (issue #101) while ``boq.delete`` needs an
    editor, so a viewer could start an estimate and never remove it. The author
    of a bill may now delete it whatever their role; anybody else still needs
    the delete permission. Project access is checked before this by
    :func:`_verify_boq_owner`.

    Raises:
        HTTPException: 403 when the caller holds neither.
    """
    from sqlalchemy import select

    from app.modules.boq.models import BOQ

    try:
        await RequirePermission("boq.delete")(payload)
        return
    except HTTPException:
        author = (await session.execute(select(BOQ.created_by).where(BOQ.id == boq_id))).scalar_one_or_none()
        if author is not None and str(author) == str(uuid.UUID(str(user_id))):
            return
        raise


async def _verify_boq_owner(
    session: SessionDep,
    boq_id: uuid.UUID,
    user_id: str,
    payload: dict | None = None,
) -> None:
    """Verify the user may reach a BOQ through its project.

    Admins bypass the check. Grants access to the project owner and to
    any user who is a team member of the project (added via add_project_member).
    Raises 404 (not 403) on denial to keep 'missing' and 'denied'
    indistinguishable, matching verify_project_access.

    One statement, see :func:`_verify_boqs_owner`.
    """
    await _verify_boqs_owner(session, [boq_id], user_id, payload)


async def _verify_boqs_owner(
    session: SessionDep,
    boq_ids: list[uuid.UUID],
    user_id: str,
    payload: dict | None = None,
) -> None:
    """:func:`_verify_boq_owner` for several BOQs, in one statement for all of them.

    The guard stands in front of nearly every BOQ endpoint, the BOQ editor's
    whole page load included, and it used to cost two statements for an owner
    (the bill's project, then the project's owner) and three for a team member
    (plus the membership lookup), on every request. It now reads the bill, its
    project's owner and the caller's membership together, and a request that
    guards two bills, such as a comparison, reads both in that same statement.

    The answer is exactly the one the bills checked one by one in the order
    given would produce, the first refusal included: 404 "BOQ not found" for a
    bill that does not exist, 404 "project not found" for a bill whose project
    row is gone, 404 "BOQ not found" for a bill the caller neither owns nor is a
    member of. An archived project does not refuse here, as it never has.

    Raises:
        HTTPException: 404 as above, for the first bill in *boq_ids* refused.
    """
    if payload and payload.get("role") == "admin":
        return
    if not boq_ids:
        return
    from sqlalchemy import select

    from app.modules.boq.models import BOQ
    from app.modules.projects.access import caller_uuid, membership_exists
    from app.modules.projects.models import Project

    # The rows come back keyed by UUID, so a caller handing in the id as a
    # string must still find its row rather than be told the bill is missing.
    boq_ids = [b if isinstance(b, uuid.UUID) else uuid.UUID(str(b)) for b in boq_ids]
    # Scalar columns only. Loading the BOQ object loaded every position and
    # markup of the bill (both collections are ``selectin``) to read one
    # column. The outer join keeps a bill whose project row is gone, so it
    # still answers "project not found" rather than "BOQ not found".
    rows = (
        await session.execute(
            select(
                BOQ.id,
                Project.id,
                Project.owner_id,
                membership_exists(BOQ.project_id, caller_uuid(user_id)).label("is_member"),
            )
            .select_from(BOQ)
            .outerjoin(Project, Project.id == BOQ.project_id)
            .where(BOQ.id.in_(list(dict.fromkeys(boq_ids))))
        )
    ).all()
    by_boq = {row[0]: row for row in rows}
    for boq_id in boq_ids:
        row = by_boq.get(boq_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
            )
        _, project_id, owner_id, is_member = row
        if project_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.project_not_found", locale=get_locale()),
            )
        if str(owner_id) == user_id or is_member:
            continue
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.boq_not_found", locale=get_locale()),
        )


async def _verify_boq_project(session: SessionDep, boq_id: uuid.UUID, user_id: str) -> None:
    """Resolve the bill's project and run the shared project access check on it (404 when missing or denied)."""
    from sqlalchemy import select

    from app.modules.boq.models import BOQ

    project_id = (await session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
    if project_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
        )
    await verify_project_access(project_id, user_id, session)


async def _verify_project_owner_for_boq(
    session: SessionDep,
    project_id: uuid.UUID,
    user_id: str,
    payload: dict | None = None,
) -> None:
    """Verify the current user has access to the given project.

    Grants access to: admins, the project owner, and team members.
    Treats archived (soft-deleted) projects as 404 - no operations on
    archived projects are permitted via this gateway, an admin's included.
    Anyone else gets 403.

    One statement: the project's owner and status and the caller's membership
    are read together (:func:`app.modules.projects.access.project_access`).
    This used to load the whole project, which pulled its milestones and WBS
    through their ``selectin`` relationships, and then look the membership up
    on its own.
    """
    is_admin = bool(payload and payload.get("role") == "admin")
    from app.modules.projects.access import project_access

    # The answer is keyed by UUID; a string id must still find its project.
    if not isinstance(project_id, uuid.UUID):
        project_id = uuid.UUID(str(project_id))
    access = (await project_access(session, [project_id], user_id)).get(project_id)
    if access is None or access.is_archived:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.project_not_found", locale=get_locale())
        )
    if is_admin:
        return
    if access.is_owned_by(user_id) or access.is_member:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=translate("errors.project_access_denied", locale=get_locale()),
    )


async def _readable_projects_for_boq(
    session: SessionDep,
    project_ids: list[uuid.UUID],
    user_id: str,
    payload: dict | None = None,
) -> list[uuid.UUID]:
    """The projects among ``project_ids`` whose bills the caller may read.

    The rule is :func:`_verify_project_owner_for_boq`, project by project: an
    archived project is not readable (for an admin too), and neither is one
    the caller neither owns nor is a team member of. Those are left out of the
    answer rather than refusing it. The bill register asks for exactly the
    projects its project list showed, so such a project is one archived or
    unshared since the page loaded; refusing the whole register for it left
    the reader with no estimates at all. The client compares what it asked for
    with what came back and says which projects are missing, so a total across
    the rest is never shown as complete.

    An id that names no project at all is different. The page cannot have been
    shown it, so it is a client error, and it still refuses the whole request.

    It costs one statement for the projects and, only when the caller is not an
    admin and does not own every live project asked about, one more for the
    team memberships, however many projects there are.

    Returns:
        The readable ids, in request order.

    Raises:
        HTTPException: 404 when any id names no project. The detail carries
            ``error``, an English ``message`` naming the ids, and the ids
            themselves: ``project_ids`` and ``not_found`` (both every unknown
            id, in request order) and ``forbidden`` (always empty, kept so the
            body keeps its shape).
    """
    if not project_ids:
        return []
    from sqlalchemy import select

    from app.modules.projects.models import Project

    rows = (
        await session.execute(
            select(Project.id, Project.owner_id, Project.status).where(Project.id.in_(project_ids)),
        )
    ).all()
    known = {row[0] for row in rows}
    not_found = [pid for pid in project_ids if pid not in known]
    if not_found:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "projects_not_found",
                "message": (
                    f"{translate('errors.project_not_found', locale=get_locale())}: "
                    f"{', '.join(str(p) for p in not_found)}."
                ),
                "project_ids": [str(p) for p in not_found],
                "not_found": [str(p) for p in not_found],
                "forbidden": [],
            },
        )
    owner_by_project = {row[0]: row[1] for row in rows if row[2] != "archived"}

    forbidden: list[uuid.UUID] = []
    is_admin = bool(payload and payload.get("role") == "admin")
    foreign = [pid for pid in project_ids if pid in owner_by_project and str(owner_by_project[pid]) != user_id]
    if foreign and not is_admin:
        try:
            uid: uuid.UUID | None = uuid.UUID(str(user_id))
        except (ValueError, TypeError):
            uid = None
        member_of: set[uuid.UUID] = set()
        if uid is not None:
            from app.modules.teams.access import member_project_ids_subquery

            # Fails closed like ``is_project_member``: a membership lookup that
            # cannot run answers "not a member", never "a member".
            try:
                member_of = set(
                    (
                        await session.execute(
                            select(Project.id).where(
                                Project.id.in_(foreign),
                                Project.id.in_(member_project_ids_subquery(uid)),
                            ),
                        )
                    ).scalars()
                )
            except Exception:  # noqa: BLE001
                _log.debug("Team membership lookup failed for the bill register", exc_info=True)
        forbidden = [pid for pid in foreign if pid not in member_of]

    unreadable = set(forbidden)
    return [pid for pid in project_ids if pid in owner_by_project and pid not in unreadable]


async def _log_activity(
    service: BOQService,
    *,
    user_id: uuid.UUID,
    action: str,
    target_type: str,
    description: str,
    project_id: uuid.UUID | None = None,
    boq_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
    changes: dict | None = None,
) -> None:
    """Fire-and-forget activity logging - never fails the request."""
    try:
        # Resolve project_id from boq if not provided
        if project_id is None and boq_id is not None:
            try:
                boq = await service.get_boq(boq_id)
                project_id = boq.project_id
            except Exception:
                _log.debug("Activity log: failed to resolve project_id from boq_id", exc_info=True)
        await service.log_activity(
            user_id=user_id,
            action=action,
            target_type=target_type,
            description=description,
            project_id=project_id,
            boq_id=boq_id,
            target_id=target_id,
            changes=changes,
        )
    except Exception:
        _log.debug("Activity log write failed (non-critical)", exc_info=True)


def _position_to_response(position: object) -> PositionResponse:
    """Build a PositionResponse from a Position ORM object.

    Issue #457. This was a second builder that constructed the response itself,
    and it and the service's builder had drifted apart in both directions: this
    one alone set ``cost_item_id`` and ``version``, the service's alone set
    ``risk_dispersion``, ``price_basis``, ``norm_id`` and ``norm_work_key``. So
    ``GET /boqs/{boq_id}`` and ``GET /positions/{position_id}`` gave different
    answers about the same row, and the norm provenance shipped answering null
    on every endpoint a client would ask it from. It now delegates, and there is
    one builder again: the union of what the two of them used to set.

    Kept as a function rather than replaced at its thirteen call sites because
    the router's name for it reads at those sites and because the router, not
    the service, is where a response is a response.

    Args:
        position: The position to render, typed loosely because several call
            sites pass rows built by importers rather than by the ORM.

    Returns:
        The position as the API returns it.
    """
    return build_position_response(position)  # type: ignore[arg-type]


async def _position_to_response_with_links(
    service: BOQService,
    position: object,
) -> PositionResponse:
    """Issue #127: like ``_position_to_response`` but, for a master,
    populate ``linked_instance_count`` via a single project-wide query.

    Used only by the single-position endpoints (GET / PATCH / add /
    unlink) - the grid/list endpoints stay on the cheap sync builder so
    they don't pay a per-row link query.
    """
    resp = _position_to_response(position)
    if getattr(position, "link_role", None) in ("master", "peer"):
        try:
            links = await service.list_links(position.id)  # type: ignore[attr-defined]
            resp.linked_instance_count = (
                links.instance_count if position.link_role == "master" else max(0, links.peer_count - 1)  # type: ignore[attr-defined]
            )
        except Exception:  # noqa: BLE001 - count is advisory, never break
            _log.debug("linked_instance_count enrichment failed", exc_info=True)
    # Issue #127: merge the transient propagation/unlink outcome (set by
    # the service on a NON-mapped attribute so it never hits the DB).
    info = getattr(position, "_link_propagation_info", None)
    if isinstance(info, dict):
        merged = dict(resp.metadata) if isinstance(resp.metadata, dict) else {}
        merged["link_propagation"] = info
        resp.metadata = merged
    # Issue #157 (skolodi): missing-FX warnings - stashed by
    # ``update_position`` when a resource is priced in a currency the
    # project has no rate for. Surfaced as ``metadata.fx_warnings: list[str]``
    # so the UI can render a yellow badge + "Add USD" CTA.
    fx_warnings = getattr(position, "_fx_warnings", None)
    if isinstance(fx_warnings, list) and fx_warnings:
        merged = dict(resp.metadata) if isinstance(resp.metadata, dict) else {}
        merged["fx_warnings"] = list(fx_warnings)
        resp.metadata = merged
    return resp


def _stored_columns(meta: dict) -> list[dict]:
    """The custom column definitions of a bill; a damaged stored value reads as none."""
    raw = meta.get("custom_columns")
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _markup_to_response(markup: object) -> MarkupResponse:
    """Build a MarkupResponse from a BOQMarkup ORM object."""
    from decimal import Decimal as _Decimal
    from decimal import InvalidOperation as _InvOp

    raw_amount = getattr(markup, "fixed_amount", "0")
    try:
        fixed_amount = _Decimal(str(raw_amount or "0"))
        if not fixed_amount.is_finite():
            fixed_amount = _Decimal("0")
    except (_InvOp, ValueError):
        fixed_amount = _Decimal("0")

    return MarkupResponse(
        id=markup.id,  # type: ignore[attr-defined]
        boq_id=markup.boq_id,  # type: ignore[attr-defined]
        name=markup.name,  # type: ignore[attr-defined]
        markup_type=markup.markup_type,  # type: ignore[attr-defined]
        category=markup.category,  # type: ignore[attr-defined]
        percentage=_str_to_float(markup.percentage),  # type: ignore[attr-defined]
        fixed_amount=fixed_amount,  # v3 §10 - Decimal
        apply_to=markup.apply_to,  # type: ignore[attr-defined]
        sort_order=markup.sort_order,  # type: ignore[attr-defined]
        is_active=markup.is_active,  # type: ignore[attr-defined]
        scope_position_id=getattr(markup, "scope_position_id", None),
        overrides_id=getattr(markup, "overrides_id", None),
        metadata_=markup.metadata_,  # type: ignore[attr-defined]
        created_at=markup.created_at,  # type: ignore[attr-defined]
        updated_at=markup.updated_at,  # type: ignore[attr-defined]
    )


# ── BOQ CRUD ──────────────────────────────────────────────────────────────────


@router.post(
    "/boqs/",
    response_model=BOQResponse,
    status_code=201,
    summary="Create BOQ",
    description="Create a new Bill of Quantities for a project. Verifies project ownership.",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_boq(
    data: BOQCreate,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Create a new Bill of Quantities."""
    await _verify_project_owner_for_boq(session, data.project_id, _user_id, payload)
    boq = await service.create_boq(data)
    await _stamp_creator(session, boq, _user_id)
    await _log_activity(
        service,
        user_id=_user_id,
        action="boq_created",
        target_type="boq",
        description=f"Created BOQ '{boq.name}'",
        project_id=data.project_id,
        boq_id=boq.id,
        target_id=boq.id,
    )
    return BOQResponse.model_validate(boq)


@router.get(
    "/boqs/",
    response_model=list[BOQListItem],
    summary="List BOQs",
    description="List all BOQs for a project with computed grand totals and position counts.",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_boqs(
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    project_id: uuid.UUID = Query(..., description="Filter BOQs by project"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: BOQService = Depends(_get_service),
) -> list[BOQListItem]:
    """List all BOQs for a given project with computed grand totals."""
    await _verify_project_owner_for_boq(session, project_id, _user_id, payload)
    boqs, _ = await service.list_boqs_for_project(project_id, offset=offset, limit=limit)
    return await _boq_list_items(service, boqs)


@router.post(
    "/boqs/by-projects/",
    response_model=dict[str, list[BOQListItem]],
    summary="List BOQs of several projects",
    description=(
        "The bill register of every project in the body, in one call, keyed by project id. Each "
        "project's list is exactly what GET /boqs/?project_id= returns for it with the same offset "
        "and limit, which apply per project. Every readable project appears as a key, with an empty "
        "list when it has no bills. A project that is archived, or that the caller may not read, is "
        "left out of the answer, so the client can tell it apart from a project with no bills by the "
        "missing key. If any id names no project at all the request answers 404, the detail names "
        "every such id, and nothing is answered for the others."
    ),
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_boqs_by_projects(
    body: BOQListByProjectsRequest,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: BOQService = Depends(_get_service),
) -> dict[str, list[BOQListItem]]:
    """List the BOQs of many projects at once, for the bill register page.

    The page used to ask ``GET /boqs/?project_id=`` once per project. A browser
    runs six requests to a host at a time over HTTP/1.1, and the desktop app
    has nothing better, so on a workspace with forty projects most of the wait
    was queueing rather than work. This answers the same question in one
    request, with a statement count that does not grow with the number of
    projects (the money rollup takes one pass per hundred bills, as one
    project's largest page already did).
    """
    project_ids = await _readable_projects_for_boq(session, list(dict.fromkeys(body.project_ids)), _user_id, payload)
    if not project_ids:
        return {}
    by_project = await service.list_boqs_for_projects(project_ids, offset=offset, limit=limit)
    items = await _boq_list_items(service, [boq for pid in project_ids for boq in by_project.get(pid, [])])
    register: dict[str, list[BOQListItem]] = {str(pid): [] for pid in project_ids}
    for item in items:
        register[str(item.project_id)].append(item)
    return register


#: Most BOQs one pass of the list rollup reads the positions of. It is the most
#: a single project's page can hold (``limit`` is capped at 100), so the one
#: project listing is always one pass, exactly as before, and the many project
#: listing never holds more positions in memory at once than one project's
#: largest page already did.
_LIST_ROLLUP_CHUNK = 100


async def _boq_list_items(service: BOQService, boqs: "Sequence[BOQ]") -> list[BOQListItem]:
    """Build the list rows of a page of BOQs, with their money and line counts.

    Shared by the one project and the many projects listing, so the two cannot
    report different figures for the same bill.
    """
    boq_ids = [b.id for b in boqs]
    breakdown: dict[uuid.UUID, dict[str, Any]] = {}
    pos_counts: dict[uuid.UUID, int] = {}
    for start in range(0, len(boq_ids), _LIST_ROLLUP_CHUNK):
        chunk = boq_ids[start : start + _LIST_ROLLUP_CHUNK]
        # ``compute_boq_totals`` returns the full breakdown so list and detail
        # endpoints stay in lockstep (BUG-008) AND converts every foreign-currency
        # position into the project base before summing (Issue #111 sibling), so a
        # mixed-currency BOQ no longer reports a blended, meaningless grand total.
        breakdown.update(await service.compute_boq_totals(chunk))
        # Position counts per BOQ. The service owns the definition of a section
        # header; this endpoint used to open-code it as ``unit != ""`` and so
        # counted the headers of every imported bill, which spell it "section",
        # as priced lines.
        pos_counts.update(await service.count_line_items(chunk))

    results: list[BOQListItem] = []
    for b in boqs:
        money = breakdown.get(b.id, {"direct_cost": 0.0, "markups_total": 0.0, "grand_total": 0.0})
        item = BOQListItem(
            id=b.id,
            project_id=b.project_id,
            name=b.name,
            description=b.description,
            status=b.status,
            metadata=b.metadata_,
            created_at=b.created_at,
            updated_at=b.updated_at,
            base_date=b.base_date,
            tax_date=b.tax_date,
            estimate_type=b.estimate_type,
            is_locked=b.is_locked,
            parent_estimate_id=b.parent_estimate_id,
            approved_by=b.approved_by,
            approved_at=b.approved_at,
            variation_request_id=b.variation_request_id,
            created_by=b.created_by,
            branch_of_id=b.branch_of_id,
            direct_cost_total=money["direct_cost"],
            markups_total=money["markups_total"],
            grand_total=money["grand_total"],
            position_count=pos_counts.get(b.id, 0),
            **total_flags(money),
        )
        results.append(item)
    return results


# ── Exchange formats ─────────────────────────────────────────────────────────


@router.get(
    "/boqs/exchange-formats/",
    response_model=ExchangeCatalogue,
    summary="List the BOQ exchange formats by market, with what we can do with each",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_exchange_formats(
    country: str | None = Query(
        None,
        description=(
            "ISO 3166-1 alpha-2 code of the market the caller is working in. "
            "Decides default_format_id and nothing else: the format list is "
            "the same for everybody, because a surveyor in one country is "
            "regularly sent a file from another."
        ),
        max_length=8,
    ),
) -> ExchangeCatalogue:
    """The catalogue of market documents this product can read or write.

    Every row says which countries it belongs to, so a client can fly the
    right flags, and how well we handle it in each direction. Those two
    verdicts are computed from the importer and exporter registries on
    each call rather than stored, so a row cannot outlive the code that
    justified it.

    ``country`` is optional. Supplying it does not filter anything, it
    only picks the row the caller should start on, which is that market's
    own document where we can read one and their document anyway where we
    cannot yet, so the answer is never silently a different market's.
    """
    return build_catalogue(country)


# ── Templates ────────────────────────────────────────────────────────────────


@router.get(
    "/boqs/templates/",
    response_model=list[TemplateInfo],
    summary="List BOQ templates",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_templates(
    _user_id: CurrentUserId,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[TemplateInfo]:
    """List all available BOQ templates.

    Returns summary information for each built-in template: name, description,
    icon, section count, and total position count.

    Templates cover common building types:
    - **residential** - Multi-family apartments, 3-5 floors
    - **office** - Commercial office, 4-8 floors
    - **warehouse** - Logistics warehouse, single-story
    - **school** - Primary/secondary school, 2-3 floors
    - **hospital** - General hospital or clinic
    - **hotel** - 3-5 star hotel with conference
    - **retail** - Shopping mall, 1-3 floors
    - **infrastructure** - Bridge / overpass
    """
    mine = [TemplateInfo(**tpl_summary(row_to_detail(r))) for r in await TemplateService(session).list_rows(_user_id)]
    return [*service.list_templates(), *mine]


@router.post(
    "/boqs/from-template/",
    response_model=BOQResponse,
    status_code=201,
    summary="Create BOQ from template",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_boq_from_template(
    data: BOQFromTemplateRequest,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Create a complete BOQ from a built-in template.

    Provide the template ID, gross floor area (m2), and optionally a custom
    name.  The endpoint creates:
    - A new BOQ
    - Section headers for each trade group
    - All positions with quantities derived from ``area_m2 * qty_factor``

    Use ``GET /boqs/templates`` to discover available template IDs.
    """
    # IDOR guard: the global boq.create role is not project-scoped, so verify the
    # caller may access the target project before seeding a BOQ into it. Without
    # this any role holder could create BOQs in a project/tenant they cannot
    # access (and a bogus project_id would surface as a raw FK 500 instead of 404).
    await _verify_project_owner_for_boq(session, data.project_id, _user_id, payload)
    boq = await service.create_boq_from_template(data, owner_id=_user_id)
    await _stamp_creator(session, boq, _user_id)
    return BOQResponse.model_validate(boq)


@router.post(
    "/boqs/templates/validate/",
    response_model=list[TemplateIssue],
    summary="Check a template body and return warnings",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def validate_template_body(body: TemplateWrite) -> list[TemplateIssue]:
    """Run the template rules on an unsaved body. Warnings only; nothing is stored."""
    return [TemplateIssue(**i) for i in validate_template(body.model_dump())]


@router.post(
    "/boqs/templates/from-boq/",
    response_model=TemplateDetail,
    status_code=201,
    summary="Create a template from an existing estimate",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_template_from_boq(
    data: TemplateFromBOQRequest,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> TemplateDetail:
    """Copy structure, descriptions, units and classification codes of a bill into a template.

    Quantities and rates are kept only when asked for. Project links, BIM links,
    actuals, attachments and notes are never copied; empty sections are dropped
    and positions are renumbered unless ``renumber`` is false.
    """
    await _verify_boq_owner(session, data.boq_id, _user_id, payload)
    from app.modules.boq.models import BOQ

    boq = await session.get(BOQ, data.boq_id)
    if boq is None:
        raise HTTPException(status_code=404, detail="BOQ not found")
    detail = await TemplateService(session).create_from_boq(boq, _user_id, data)
    return TemplateDetail(**detail)


@router.post(
    "/boqs/templates/",
    response_model=TemplateDetail,
    status_code=201,
    summary="Create your own template",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_template(body: TemplateWrite, _user_id: CurrentUserId, session: SessionDep) -> TemplateDetail:
    return TemplateDetail(**await TemplateService(session).create(_user_id, body))


@router.get(
    "/boqs/templates/{template_id}/",
    response_model=TemplateDetail,
    summary="Get a template with its sections and positions",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_template(template_id: str, _user_id: CurrentUserId, session: SessionDep) -> TemplateDetail:
    detail = await TemplateService(session).get_detail(template_id, _user_id)
    return TemplateDetail(**tpl_with_warnings(detail))


@router.put(
    "/boqs/templates/{template_id}/",
    response_model=TemplateDetail,
    summary="Save changes to your own template",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def update_template(
    template_id: str,
    body: TemplateWrite,
    _user_id: CurrentUserId,
    session: SessionDep,
) -> TemplateDetail:
    """Built-in templates answer 403: duplicate one and edit the copy."""
    return TemplateDetail(**await TemplateService(session).update(template_id, _user_id, body))


@router.delete(
    "/boqs/templates/{template_id}/",
    status_code=204,
    summary="Delete your own template",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def delete_template(template_id: str, _user_id: CurrentUserId, session: SessionDep) -> None:
    await TemplateService(session).delete(template_id, _user_id)


@router.post(
    "/boqs/templates/{template_id}/duplicate/",
    response_model=TemplateDetail,
    status_code=201,
    summary="Copy a built-in or own template as your own",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def duplicate_template(
    template_id: str,
    _user_id: CurrentUserId,
    session: SessionDep,
    name: str | None = Query(default=None, max_length=255),
) -> TemplateDetail:
    return TemplateDetail(**await TemplateService(session).duplicate(template_id, _user_id, name))


# ── AI-powered Classification ─────────────────────────────────────────────
# NOTE: These POST routes with literal paths (/boqs/classify, /boqs/suggest-rate)
# MUST be defined BEFORE GET /boqs/{boq_id}, otherwise FastAPI matches "classify"
# and "suggest-rate" as {boq_id} path parameters and returns 405 Method Not Allowed.


@router.post(
    "/boqs/classify/",
    response_model=ClassifyResponse,
    summary="AI: Suggest classification codes",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def classify_position(
    data: ClassifyRequest,
    service: BOQService = Depends(_get_service),
) -> ClassifyResponse:
    """Suggest classification codes for a BOQ position description.

    Uses vector similarity search against the cost database to find items
    with similar descriptions, then aggregates their classification codes
    ranked by frequency weighted by similarity score.

    Returns 3-5 suggestions ordered by confidence (highest first).
    Gracefully returns an empty list if the vector database is unavailable.

    Args:
        data: ClassifyRequest with description, unit, and project_standard.

    Returns:
        ClassifyResponse with a list of ClassificationSuggestion.
    """
    try:
        raw_suggestions = await service.classify_position(
            description=data.description,
            unit=data.unit,
            project_standard=data.project_standard,
        )
    except HTTPException:
        raise
    except Exception as exc:
        _log.exception("classify_position failed")
        # Return a structured error so the frontend can show a clear message
        # instead of an empty suggestion list that looks like "no matches".
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=translate("errors.boq_classification_unavailable", locale=get_locale()),
        )

    suggestions = [
        ClassificationSuggestion(
            standard=s["standard"],
            code=s["code"],
            label=s["label"],
            confidence=s["confidence"],
        )
        for s in raw_suggestions
    ]

    return ClassifyResponse(suggestions=suggestions)


# ── Deterministic CAD Element Classification ──────────────────────────────


@router.post(
    "/boqs/classify-elements/",
    response_model=ClassifyElementsResponse,
    summary="Map CAD elements to classification codes",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def classify_elements(
    data: ClassifyElementsRequest,
) -> ClassifyElementsResponse:
    """Map CAD/BIM element categories to classification codes.

    Uses deterministic lookup tables to map Revit/IFC category names
    (e.g. ``"Walls"``, ``"Doors"``) to classification codes in the
    requested standard (DIN 276, NRM, or MasterFormat).

    This is a fast, offline operation - no AI or database access required.
    Useful for initial classification of CAD-extracted elements before
    importing them into a BOQ.

    Args:
        data: ClassifyElementsRequest with elements list and standard.

    Returns:
        ClassifyElementsResponse with classified elements and counts.
    """
    from app.modules.cad.classification_mapper import map_category_to_standard

    classified: list[ClassifiedElement] = []
    mapped_count = 0

    for elem in data.elements:
        code = map_category_to_standard(elem.category, data.standard)
        # Merge existing classification with the new mapping
        merged_classification = dict(elem.classification)
        was_mapped = False
        if code:
            merged_classification[data.standard] = code
            was_mapped = True
            mapped_count += 1

        classified.append(
            ClassifiedElement(
                id=elem.id,
                category=elem.category,
                classification=merged_classification,
                mapped=was_mapped,
            )
        )

    total = len(data.elements)
    return ClassifyElementsResponse(
        elements=classified,
        standard=data.standard,
        total=total,
        mapped_count=mapped_count,
        unmapped_count=total - mapped_count,
    )


# ── AI Cost Finder (vector search) ────────────────────────────────────────


@router.post(
    "/boqs/search-cost-items/",
    response_model=CostItemSearchResponse,
    summary="AI: Search cost items",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def search_cost_items(
    data: CostItemSearchRequest,
    service: BOQService = Depends(_get_service),
) -> CostItemSearchResponse:
    """Search cost items using AI vector similarity.

    Performs semantic search against the cost database using text embeddings.
    Returns ranked results with similarity scores, enriched with full item
    details (components, classification) from the SQL database.

    Filters: unit (exact match), region, min_score threshold.
    Gracefully returns empty results if vector DB is unavailable.
    """
    try:
        result = await service.search_cost_items(
            query=data.query,
            unit=data.unit,
            region=data.region,
            limit=data.limit,
            min_score=data.min_score,
        )
    except Exception:
        _log.exception("search_cost_items failed")
        result = {
            "results": [],
            "total_found": 0,
            "query_embedding_ms": 0,
            "search_ms": 0,
        }

    items = [
        CostItemSearchResult(
            id=r["id"],
            code=r["code"],
            description=r["description"],
            unit=r["unit"],
            rate=r["rate"],
            region=r["region"],
            score=r["score"],
            classification=r.get("classification", {}),
            components=r.get("components", []),
            currency=r.get("currency", ""),
        )
        for r in result.get("results", [])
    ]

    return CostItemSearchResponse(
        results=items,
        total_found=result.get("total_found", 0),
        query_embedding_ms=result.get("query_embedding_ms", 0),
        search_ms=result.get("search_ms", 0),
    )


# ── AI-powered Rate Suggestion ─────────────────────────────────────────────


@router.post(
    "/boqs/suggest-rate/",
    response_model=SuggestRateResponse,
    summary="AI: Suggest market rate",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def suggest_rate(
    data: SuggestRateRequest,
    service: BOQService = Depends(_get_service),
) -> SuggestRateResponse:
    """Suggest a market rate for a BOQ position based on its description.

    Uses vector similarity search to find cost items with similar
    descriptions, optionally filtered by unit and region. Computes a
    weighted average rate (weighted by similarity score) and returns
    the individual matches for transparency.

    Gracefully returns zero rate with empty matches if the vector database
    is unavailable.

    Args:
        data: SuggestRateRequest with description, unit, classification, region.

    Returns:
        SuggestRateResponse with suggested_rate, confidence, source, matches.
    """
    try:
        result = await service.suggest_rate(
            description=data.description,
            unit=data.unit,
            classification=data.classification,
            region=data.region,
        )
    except Exception:
        _log.exception("suggest_rate failed")
        result = {
            "suggested_rate": 0.0,
            "confidence": 0.0,
            "source": "vector_search",
            "matches": [],
        }

    matches = [
        RateMatch(
            code=m["code"],
            description=m["description"],
            rate=m["rate"],
            region=m["region"],
            score=m["score"],
        )
        for m in result.get("matches", [])
    ]

    return SuggestRateResponse(
        suggested_rate=result["suggested_rate"],
        confidence=result["confidence"],
        source=result["source"],
        matches=matches,
    )


# ── BOQ Anomaly Detection ─────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/check-anomalies/",
    response_model=AnomalyCheckResponse,
    summary="AI: Detect pricing anomalies",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def check_anomalies(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> AnomalyCheckResponse:
    """Check all positions in a BOQ for pricing anomalies.

    For each position with a description and unit_rate > 0, performs a
    vector search to find 5-10 similar cost items. Calculates the p25,
    median, and p75 of matched rates and flags positions whose rate
    deviates significantly from the market range:

    - **error**: rate > 3x median (likely a pricing mistake)
    - **warning**: rate > 2x median (review recommended)
    - **warning**: rate < 0.3x median (suspiciously low)

    Gracefully returns an empty anomaly list if the vector database is
    unavailable.

    Args:
        boq_id: Target BOQ identifier.

    Returns:
        AnomalyCheckResponse with anomalies list and positions_checked count.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    try:
        result = await service.check_anomalies(boq_id)
    except HTTPException:
        raise
    except Exception:
        _log.exception("check_anomalies failed for BOQ %s", boq_id)
        result = {"anomalies": [], "positions_checked": 0}

    anomalies = [
        PricingAnomaly(
            position_id=a["position_id"],
            field=a["field"],
            current_value=a["current_value"],
            market_range=a["market_range"],
            severity=a["severity"],
            message=a["message"],
            suggestion=a["suggestion"],
        )
        for a in result.get("anomalies", [])
    ]

    return AnomalyCheckResponse(
        anomalies=anomalies,
        positions_checked=result.get("positions_checked", 0),
    )


# ── LLM-powered AI features ─────────────────────────────────────────────────


@router.post(
    "/boqs/enhance-description/",
    response_model=EnhanceDescriptionResponse,
    summary="AI: Enhance description",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def enhance_description(
    data: EnhanceDescriptionRequest,
    user_id: CurrentUserId,
    service: BOQService = Depends(_get_service),
) -> EnhanceDescriptionResponse:
    """Enhance a short BOQ position description into a precise technical specification.

    Uses LLM to add material grades, standards references, and technical details.
    Requires an AI API key configured in user settings.
    """
    try:
        result = await service.enhance_description(
            user_id=user_id,
            description=data.description,
            unit=data.unit,
            classification=data.classification,
            locale=data.locale,
        )
    except HTTPException:
        raise
    except Exception:
        _log.exception("enhance_description failed")
        result = {
            "enhanced_description": data.description,
            "specifications": [],
            "standards": [],
            "confidence": 0.0,
            "model_used": "",
            "tokens_used": 0,
        }

    return EnhanceDescriptionResponse(**result)


@router.post(
    "/boqs/suggest-prerequisites/",
    response_model=SuggestPrerequisitesResponse,
    summary="AI: Suggest prerequisites",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def suggest_prerequisites(
    data: SuggestPrerequisitesRequest,
    user_id: CurrentUserId,
    service: BOQService = Depends(_get_service),
) -> SuggestPrerequisitesResponse:
    """Suggest prerequisite and related work items for a BOQ position.

    Analyzes the target position and existing BOQ to identify commonly
    needed companion, prerequisite, and successor work items.
    """
    try:
        result = await service.suggest_prerequisites(
            user_id=user_id,
            description=data.description,
            unit=data.unit,
            classification=data.classification,
            existing_descriptions=data.existing_descriptions,
            locale=data.locale,
        )
    except HTTPException:
        raise
    except Exception:
        _log.exception("suggest_prerequisites failed")
        result = {"suggestions": [], "model_used": "", "tokens_used": 0}

    suggestions = [PrerequisiteItem(**s) for s in result.get("suggestions", [])]
    return SuggestPrerequisitesResponse(
        suggestions=suggestions,
        model_used=result.get("model_used", ""),
        tokens_used=result.get("tokens_used", 0),
    )


@router.post(
    "/boqs/{boq_id}/check-scope/",
    response_model=CheckScopeResponse,
    summary="AI: Check scope completeness",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def check_scope(
    boq_id: uuid.UUID,
    data: CheckScopeRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> CheckScopeResponse:
    """Analyze BOQ for scope completeness - find missing trades and work packages.

    Sends a summary of all positions to the LLM which identifies gaps:
    missing structural items, MEP, finishes, external works, preliminaries, etc.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    try:
        result = await service.check_scope_completeness(
            user_id=user_id,
            boq_id=boq_id,
            project_type=data.project_type,
            region=data.region,
            currency=data.currency,
            locale=data.locale,
        )
    except HTTPException:
        raise
    except Exception:
        _log.exception("check_scope failed for BOQ %s", boq_id)
        result = {
            "completeness_score": 0.0,
            "missing_items": [],
            "warnings": ["Analysis failed"],
            "summary": "",
            "model_used": "",
            "tokens_used": 0,
        }

    missing = [ScopeMissingItem(**m) for m in result.get("missing_items", [])]
    return CheckScopeResponse(
        completeness_score=result.get("completeness_score", 0.0),
        missing_items=missing,
        warnings=result.get("warnings", []),
        summary=result.get("summary", ""),
        model_used=result.get("model_used", ""),
        tokens_used=result.get("tokens_used", 0),
    )


@router.post(
    "/boqs/escalate-rate/",
    response_model=EscalateRateResponse,
    summary="AI: Escalate rate to current prices",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def escalate_rate(
    data: EscalateRateRequest,
    user_id: CurrentUserId,
    service: BOQService = Depends(_get_service),
) -> EscalateRateResponse:
    """Escalate a unit rate from a base year to current prices.

    Uses LLM to estimate inflation factors (material, labor, regional)
    and compute an escalated rate.
    """
    try:
        result = await service.escalate_rate(
            user_id=user_id,
            description=data.description,
            unit=data.unit,
            rate=data.rate,
            currency=data.currency,
            base_year=data.base_year,
            target_year=data.target_year,
            region=data.region,
            locale=data.locale,
        )
    except HTTPException:
        raise
    except Exception:
        _log.exception("escalate_rate failed")
        result = {
            "original_rate": data.rate,
            "escalated_rate": data.rate,
            "escalation_percent": 0.0,
            "factors": {},
            "confidence": "low",
            "reasoning": "Analysis failed",
            "model_used": "",
            "tokens_used": 0,
        }

    factors = result.get("factors", {})
    return EscalateRateResponse(
        original_rate=result["original_rate"],
        escalated_rate=result["escalated_rate"],
        escalation_percent=result["escalation_percent"],
        factors=EscalationFactors(**factors) if isinstance(factors, dict) else EscalationFactors(),
        confidence=result.get("confidence", "low"),
        reasoning=result.get("reasoning", ""),
        model_used=result.get("model_used", ""),
        tokens_used=result.get("tokens_used", 0),
    )


@router.get(
    "/boqs/{boq_id}",
    response_model=BOQWithPositions,
    summary="Get BOQ with positions",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQWithPositions:
    """Get a BOQ with all its positions and grand total."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_boq_with_positions(boq_id)


@router.get(
    "/boqs/{boq_id}/structured/",
    response_model=BOQWithSections,
    summary="Get BOQ with sections and markups",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq_structured(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQWithSections:
    """Get a BOQ with hierarchical sections, subtotals, markups, and totals.

    Returns the full structured view that a professional estimator needs:
    - Sections with grouped positions and subtotals
    - Ungrouped positions (no parent section)
    - Direct cost (sum of all item totals)
    - Markup lines with computed amounts
    - Net total (direct cost + markups)
    - Grand total
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_boq_structured(boq_id)


@router.get(
    "/boqs/{boq_id}/activity/",
    response_model=ActivityLogList,
    summary="Get BOQ activity log",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq_activity(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: BOQService = Depends(_get_service),
) -> ActivityLogList:
    """Get the activity log for a BOQ (paginated, newest first).

    Returns a chronological audit trail of all mutations: position additions,
    updates, deletions, markup changes, exports, etc.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_activity_for_boq(boq_id, offset=offset, limit=limit)


@router.get(
    "/projects/{project_id}/activity/",
    response_model=ActivityLogList,
    summary="Get project activity log",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_project_activity(
    project_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: BOQService = Depends(_get_service),
) -> ActivityLogList:
    """Get the activity log for a project (paginated, newest first).

    Returns all BOQ-related activity across all BOQs in the project.
    """
    # IDOR guard: the global boq.read role is not project-scoped, so verify the
    # caller may access this project before returning its full activity log.
    # Without this any role holder could read the audit trail of any project by id.
    await _verify_project_owner_for_boq(session, project_id, _user_id, payload)
    return await service.get_activity_for_project(project_id, offset=offset, limit=limit)


@router.get(
    "/projects/{project_id}/resource-by-code/",
    response_model=ResourceCodeLookupResponse,
    summary="Look up an existing resource by its code (project-wide)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def lookup_resource_by_code(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    # Bound the length so a pathological multi-KB value can't force an
    # unbounded casefold + full-project position scan. The param stays
    # REQUIRED (no default) and an empty string is still accepted - the
    # service returns found=False - to preserve the existing contract;
    # reference codes are short (the schema caps reference_code at 64).
    code: str = Query(
        ...,
        max_length=128,
        description="Reusable resource code to look up project-wide (e.g. '0040').",
    ),
    service: BOQService = Depends(_get_service),
) -> ResourceCodeLookupResponse:
    """Issue #133 - find the first existing resource using ``code``.

    Drives the "this code is already in use - insert the existing
    resource, or create a new one with another code?" prompt in the BOQ
    editor's manual resource form. Returns ``found=False`` when the code
    is unused anywhere in the project.
    """
    await _verify_project_owner_for_boq(session, project_id, user_id, payload)
    return await service.find_resource_by_code(project_id, code)


@router.patch(
    "/boqs/{boq_id}",
    response_model=BOQResponse,
    summary="Update BOQ",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def update_boq(
    boq_id: uuid.UUID,
    data: BOQUpdate,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Update BOQ metadata (name, description, status)."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq = await service.update_boq(boq_id, data)
    return BOQResponse.model_validate(boq)


@router.delete(
    "/boqs/{boq_id}",
    status_code=204,
    summary="Delete BOQ",
    description="Needs ``boq.delete``, except for the user who started the BOQ, who may always delete it.",
)
async def delete_boq(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> None:
    """Delete a BOQ and all its positions."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await _require_delete_right(session, boq_id, _user_id, payload)
    await service.delete_boq(boq_id)


# ── Duplicate ────────────────────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/duplicate/",
    response_model=BOQResponse,
    status_code=201,
    summary="Duplicate BOQ",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def duplicate_boq(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Duplicate an entire BOQ with all its positions and markups.

    Creates a new BOQ named "<original> (Copy)" in the same project.
    All positions (with hierarchy) and markups are deep-copied with new IDs.
    """
    # IDOR guard: verify the caller owns the source BOQ before cloning it
    await _verify_boq_owner(session, boq_id, user_id, payload)
    new_boq = await service.duplicate_boq(boq_id)
    await _stamp_creator(session, new_boq, user_id)
    return BOQResponse.model_validate(new_boq)


@router.post(
    "/boqs/{boq_id}/scenarios/",
    response_model=BOQResponse,
    status_code=201,
    summary="Create what-if scenario",
    description=(
        "Clone a baseline BOQ into a named what-if scenario. "
        "Optionally apply a rate_factor to every position in the clone so you "
        "can model cost escalation or regional adjustments without touching the "
        "baseline. The new BOQ is linked back via parent_estimate_id and carries "
        "a 'scenario' metadata block for downstream filtering."
    ),
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_scenario(
    boq_id: uuid.UUID,
    data: ScenarioCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Create a what-if scenario clone of a baseline BOQ.

    Deep-copies all positions and markups, renames the clone to
    ``data.name``, links it back to the baseline via
    ``parent_estimate_id``, and optionally scales every unit_rate by
    ``data.rate_factor``. Writes one activity log entry with action
    ``scenario.created``.
    """
    # IDOR guard: verify the caller can access the source BOQ.
    await _verify_boq_owner(session, boq_id, user_id, payload)
    new_boq = await service.create_scenario(boq_id, data, actor_id=user_id)
    await _stamp_creator(session, new_boq, user_id)
    return BOQResponse.model_validate(new_boq)


@router.post(
    "/positions/{position_id}/duplicate/",
    response_model=PositionResponse,
    status_code=201,
    summary="Duplicate position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def duplicate_position(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Duplicate a single position within the same BOQ.

    Creates a copy with ordinal "<original>.1" placed after the original.
    """
    # IDOR guard: load position → derive boq_id → verify ownership chain
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    new_position = await service.duplicate_position(position_id)
    return _position_to_response(new_position)


# ── Lock & Revision ──────────────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/lock/",
    response_model=BOQResponse,
    summary="Lock BOQ",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def lock_boq(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Lock a BOQ to prevent further edits.

    Sets is_locked=True, approved_by to the current user, approved_at to now.

    Audit B7 / CC4 - was vulnerable to a TOCTOU race. The old flow was
    READ → CHECK → UPDATE, which let two concurrent callers both pass
    the "not locked" check and both write their (different) approval
    metadata. We now use a single compare-and-swap UPDATE:

        UPDATE boqs SET is_locked=true, approved_by=:u, approved_at=:t,
                       status='final'
        WHERE id=:boq_id AND is_locked=false

    If rowcount == 0, either the BOQ doesn't exist or it was already
    locked by another caller (race winner) - both are 409 Conflict so
    the loser can distinguish the second case via the message and
    just refresh.
    """
    # IDOR guard - lock is a state transition; mirror duplicate_boq and the
    # PATCH/DELETE routes so a boq.update holder cannot lock a BOQ on a
    # project they are not a member of (admins bypass inside the helper).
    await _verify_boq_owner(service.session, boq_id, str(user_id), payload)

    # Existence check up-front: gives us a clean 404 (vs the ambiguous
    # 409 you'd otherwise get from a race-loser-or-missing row).
    await service.get_boq(boq_id)  # raises 404 if missing

    if not await service.lock_boq(boq_id, user_id):
        # Lost the race. Surface a 409 so the client can decide whether
        # to refresh or surface an "already locked" message.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=translate("errors.boq_already_locked", locale=get_locale()),
        )

    boq = await service.get_boq(boq_id)
    return BOQResponse.model_validate(boq)


@router.post(
    "/boqs/{boq_id}/unlock/",
    response_model=BOQResponse,
    summary="Unlock BOQ",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def unlock_boq(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Unlock a previously locked BOQ, allowing further edits.

    Only admin or manager roles can unlock. Sets is_locked=False and
    status back to "draft". Returns a warning if revisions exist.

    Audit B7 / CC4 - symmetrical CAS treatment with ``lock_boq``: the
    UPDATE only fires when ``is_locked = true``, so double-unlock
    races degrade cleanly into a 400 instead of double-recording
    "draft" reverts in the activity log.
    """
    from sqlalchemy import update as sa_update

    from app.modules.boq.models import BOQ

    role = payload.get("role", "")
    if role not in ("admin", "manager"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=translate("errors.boq_unlock_role", locale=get_locale()),
        )

    # IDOR guard - a project manager must also belong to this BOQ's project
    # (admins bypass inside the helper), matching lock_boq and the mutators.
    await _verify_boq_owner(service.session, boq_id, str(user_id), payload)

    # Existence check first (separates 404 from race-loser).
    await service.get_boq(boq_id)

    stmt = (
        sa_update(BOQ)
        .where(BOQ.id == boq_id)
        .where(BOQ.is_locked == True)  # noqa: E712
        .values(
            is_locked=False,
            status="draft",
        )
    )
    result = await service.session.execute(stmt)
    await service.session.flush()
    service.session.expire_all()

    if result.rowcount == 0:  # type: ignore[union-attr]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("errors.boq_not_locked", locale=get_locale()),
        )

    # FSM audit row - record final -> draft transition in oe_activity_log
    # for compliance traceability (regulatory dispute records).
    try:
        from app.core.audit_log import log_activity

        await log_activity(
            service.session,
            actor_id=str(user_id),
            entity_type="boq",
            entity_id=str(boq_id),
            action="status_changed",
            from_status="final",
            to_status="draft",
            reason="Unlocked via /boqs/{id}/unlock",
            metadata={"actor_role": role},
        )
    except Exception:
        _log.exception("FSM audit write skipped for BOQ %s unlock", boq_id)

    boq = await service.get_boq(boq_id)
    return BOQResponse.model_validate(boq)


@router.post(
    "/boqs/{boq_id}/create-budget/",
    status_code=201,
    summary="Create budget from BOQ",
    description="Create project budget lines from BOQ sections/positions. "
    "BOQ must be locked first. Groups positions by WBS or section.",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def create_budget_from_boq(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict:
    """Make the locked bill the project budget, on both the finance and the 5D side.

    Locking a bill already does this: the lock generates the cost model's
    budget lines and the finance budget follows through
    ``costmodel.budget.generated``. This endpoint is for a bill locked before
    that existed, or one whose lock-time seeding failed, and it goes through
    the same writer (``FinanceService.seed_budget_from_boq``), so the finance
    budget is one set of rows per bill whichever of the two runs first. It
    used to write a second set of its own (category ``other``), and pressing
    it after a lock doubled the budget.

    The costmodel BudgetLine generation skips positions already wired to a
    line, so the 5D Cost Spine gets its EVM baseline exactly once. Returns the
    bill's finance budget ids, how many of them are new, and the number of new
    costmodel budget lines.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)

    boq = await service.get_boq(boq_id)
    if not boq.is_locked:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("errors.boq_budget_requires_lock", locale=get_locale()),
        )

    positions = boq.positions or []
    if not positions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("errors.boq_budget_no_positions", locale=get_locale()),
        )

    try:
        from sqlalchemy import select as sa_select

        from app.modules.boq.revisions import RevisionService
        from app.modules.finance.models import ProjectBudget
        from app.modules.finance.service import FinanceService

        # Idempotency guard (audit M2): the groups this bill already holds a
        # share of, whether seeded by the lock (``from_boq:<id>`` marker) or
        # written by this button before 18.1 (``boq_id`` in the metadata).
        # The writer below leaves them as they are; this set is what the
        # response reports as skipped rather than created.
        # A formal revision shares the budget of its lineage, so a share of any
        # revision counts.
        lineage_ids = {str(boq_id), *(str(i) for i in await RevisionService(session).lineage_bill_ids(boq_id))}
        markers = {f"from_boq:{i}" for i in lineage_ids}
        existing_rows = (
            (await session.execute(sa_select(ProjectBudget).where(ProjectBudget.project_id == boq.project_id)))
            .scalars()
            .all()
        )
        existing_group_keys = {
            row.wbs_id or "ungrouped"
            for row in existing_rows
            if isinstance(row.metadata_, dict)
            and (markers & row.metadata_.keys() or row.metadata_.get("boq_id") in lineage_ids)
        }
        budgets = await FinanceService(session).seed_budget_from_boq(boq.project_id, boq_id)
        # Committed before the cost model runs: when it creates lines it
        # publishes ``costmodel.budget.generated``, and the finance handler
        # seeds the same bill from a session of its own. It has to find this
        # bill's share already there, or it writes it a second time.
        await session.commit()
    except Exception as exc:
        _log.exception("Failed to create budgets from BOQ %s: %s", boq_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=translate("errors.boq_budget_failed", locale=get_locale()),
        )
    if not budgets:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("errors.boq_budget_nothing_budgetable", locale=get_locale()),
        )
    budget_ids = [str(b.id) for b in budgets]
    created_ids = [str(b.id) for b in budgets if (b.wbs_id or "ungrouped") not in existing_group_keys]
    skipped_existing = len(budget_ids) - len(created_ids)

    # 5D Cost Spine baseline: one costmodel BudgetLine per BOQ position so
    # progress entries have a row to land earned value on. The costmodel
    # service is idempotent (positions already wired to a budget line are
    # skipped), so re-running this endpoint never doubles the BAC.
    try:
        from app.modules.costmodel.service import CostModelService

        budget_lines = await CostModelService(session).generate_budget_from_boq(boq.project_id, boq_id)
        budget_lines_created = len(budget_lines)
    except HTTPException:
        # A refusal with its own explanation, e.g. a revision that cannot be matched.
        raise
    except Exception as exc:
        _log.exception("Failed to create costmodel budget lines from BOQ %s: %s", boq_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=translate("errors.boq_costmodel_budget_failed", locale=get_locale()),
        )

    await _log_activity(
        service,
        user_id=user_id,
        action="boq.budget_created",
        target_type="boq",
        description=(f"Created {len(created_ids)} budgets and {budget_lines_created} costmodel budget lines from BOQ"),
        boq_id=boq_id,
        project_id=boq.project_id,
    )

    _log.info(
        "Created %d budgets (%d already existed) and %d costmodel budget lines from BOQ %s (project %s)",
        len(created_ids),
        skipped_existing,
        budget_lines_created,
        boq_id,
        boq.project_id,
    )
    return {
        "created": len(created_ids),
        "skipped_existing": skipped_existing,
        "budget_ids": budget_ids,
        "budget_lines_created": budget_lines_created,
        "project_id": str(boq.project_id),
    }


@router.post(
    "/boqs/{boq_id}/create-revision/",
    response_model=BOQResponse,
    status_code=201,
    summary="Create BOQ revision",
    dependencies=[Depends(RequirePermission("boq.create"))],
)
async def create_revision(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQResponse:
    """Create the next formal revision (R1, R2, ...) of a BOQ.

    Duplicates the entire BOQ (positions + markups), links the copy back to
    the source via parent_estimate_id and numbers it within its lineage.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    from app.modules.boq.revisions import RevisionService

    # Ensure Projects model is registered in SQLAlchemy metadata (FK resolution)
    from app.modules.projects import models as _proj_models  # noqa: F401

    created = await RevisionService(session).create_revision(boq_id, user_id=uuid.UUID(str(_user_id)))
    new_boq_id = created.id
    response = BOQResponse.model_validate(created)
    await _log_activity(
        service,
        user_id=_user_id,
        action="revision_created",
        target_type="boq",
        description=f"Created revision '{response.name}'",
        boq_id=new_boq_id,
        target_id=new_boq_id,
        changes={"source_boq_id": str(boq_id)},
    )
    return response


@router.get(
    "/boqs/{boq_id}/revisions/",
    response_model=BOQRevisionLineage,
    summary="Formal revision lineage of a BOQ",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_revision_lineage(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
) -> BOQRevisionLineage:
    """Every formal revision linked to this BOQ (R0 to Rn), oldest first, with totals.

    Pure read. The walk stays inside the BOQ's own project, so the access check
    on this BOQ's project covers every revision returned.
    """
    from sqlalchemy import select

    from app.modules.boq.models import BOQ
    from app.modules.boq.revisions import RevisionService

    project_id = (await session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()
    if project_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
        )
    await verify_project_access(project_id, user_id, session)
    return await RevisionService(session).lineage(boq_id)


# ── Position CRUD ─────────────────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/positions/",
    response_model=PositionResponse,
    status_code=201,
    summary="Add position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def add_position(
    boq_id: uuid.UUID,
    data: PositionCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Add a new position to a BOQ.

    The boq_id in the URL takes precedence over the body field.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # Override body boq_id with URL path parameter
    data.boq_id = boq_id
    await require_usable_image(session, data.image_document_id, user_id)
    position = await service.add_position(data)
    await _log_activity(
        service,
        user_id=user_id,
        action="position_added",
        target_type="position",
        description=f"Added position '{data.description[:60]}'",
        boq_id=boq_id,
        target_id=position.id,
    )
    # Issue #127: a reuse may have promoted an existing row to master -
    # surface linked_instance_count on the new instance's response.
    return await _position_to_response_with_links(service, position)


@router.post(
    "/boqs/{boq_id}/positions/bulk/",
    response_model=list[PositionResponse],
    status_code=201,
    summary="Bulk add positions",
    dependencies=[Depends(RequirePermission("boq.import"))],
)
async def bulk_add_positions(
    boq_id: uuid.UUID,
    payload: dict[str, Any],
    user_id: CurrentUserId,
    auth_payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[PositionResponse]:
    """Bulk insert multiple positions into a BOQ.

    Accepts ``{"items": [{"description": ..., "quantity": ..., "unit": ...}, ...]}``
    as sent by the Takeoff page.

    Probe-A perf fix (v2.10): batch-validate inputs into
    :class:`PositionCreate`, then call ``service.bulk_add_positions``
    which performs a single ``add_all`` + flush. Was a per-item
    ``service.add_position`` loop (51 ms/pos for 100 rows on SQLite).
    """
    await _verify_boq_owner(session, boq_id, user_id, auth_payload)
    items: list[dict[str, Any]] = payload.get("items", [])
    if not items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("errors.boq_bulk_items_required", locale=get_locale()),
        )

    # Determine next ordinal base from existing positions (cheap, one query)
    try:
        boq_data = await service.get_boq_with_positions(boq_id)
        existing_count = len(boq_data.positions) if boq_data.positions else 0
    except HTTPException:
        existing_count = 0

    # Validate every row up-front. A bad row aborts the whole batch with
    # 422; the previous serial loop accepted partial success which made
    # debugging harder than the perf saved.
    payloads: list[PositionCreate] = []
    errors: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        try:
            ordinal = item.get("ordinal", f"{existing_count + idx + 1:03d}")
            description = str(item.get("description", "")).strip()
            if not description:
                description = f"Position {existing_count + idx + 1}"

            try:
                quantity = float(item.get("quantity", 0))
            except (ValueError, TypeError):
                quantity = 0.0

            try:
                unit_rate = float(item.get("unit_rate", 0))
            except (ValueError, TypeError):
                unit_rate = 0.0

            # Issue #79: forward an optional ``cost_item_id`` per row so
            # bulk imports can carry CostItem linkage too. Pydantic does
            # the UUID parsing; the service validates the target.
            raw_cost_item_id = item.get("cost_item_id")
            payloads.append(
                PositionCreate(
                    boq_id=boq_id,
                    ordinal=ordinal,
                    description=description,
                    unit=item.get("unit", "pcs"),
                    quantity=quantity,
                    unit_rate=unit_rate,
                    source=item.get("source", "takeoff"),
                    classification=item.get("classification", {}),
                    metadata=item.get("metadata", {}),
                    cost_item_id=raw_cost_item_id if raw_cost_item_id else None,
                    image_document_id=item.get("image_document_id"),
                ),
            )
        except Exception as exc:
            logger.warning("Bulk import: item %d failed: %s", idx, exc)
            errors.append({"index": idx, "error": str(exc)})

    if errors and not payloads:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=translate(
                "errors.boq_bulk_all_failed", locale=get_locale(), count=len(errors), error=errors[0]["error"]
            ),
        )
    if errors:
        # Mixed batch - historically the serial path accepted partial
        # success. Preserve that contract by skipping the bad rows and
        # bulk-inserting the rest.
        logger.warning(
            "Bulk import: %d/%d rows skipped due to validation errors",
            len(errors),
            len(items),
        )

    for image_id in {p.image_document_id for p in payloads}:
        await require_usable_image(session, image_id, user_id)
    try:
        inserted = await service.bulk_add_positions(boq_id, payloads)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    return [_position_to_response(p) for p in inserted]


@router.get(
    "/positions/{position_id}/composition/",
    response_model=PositionComposition,
    summary="Check that a position's resources add up to its unit rate",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def inspect_position_composition(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionComposition:
    """Re-derive the unit rate from the resource rows and list per-row issues. Writes nothing."""
    from app.modules.boq.composition_check import inspect_composition

    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    owning_boq = await service.boq_repo.get_by_id(existing.boq_id)
    if owning_boq is not None:
        await verify_project_access(owning_boq.project_id, str(user_id), session)
    base, fx_map = await service._resolve_project_fx(existing.boq_id)
    return PositionComposition(
        **inspect_composition(
            unit_rate=existing.unit_rate,
            quantity=existing.quantity,
            metadata=existing.metadata_,
            fx_rates_map=fx_map,
            base_currency=base,
        )
    )


@router.get(
    "/positions/{position_id}",
    response_model=PositionResponse,
    summary="Get position by id",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_position(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Return a single BOQ position by id (BUG-API14).

    Previously this verb-path combination was unhandled and FastAPI fell
    through to a route that returned ``200 {}`` - a confusing 200-with-
    empty-body which masked race-condition fallout from BUG-CONCURRENCY01.
    Now it returns the full :class:`PositionResponse` or 404.
    """
    # IDOR guard: load position → derive boq_id → verify ownership chain
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    return await _position_to_response_with_links(service, existing)


@router.patch(
    "/positions/{position_id}",
    response_model=PositionResponse,
    summary="Update position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def update_position(
    position_id: uuid.UUID,
    data: PositionUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Update a BOQ position. Recalculates total if quantity or unit_rate changed."""
    # IDOR guard: load position → derive boq_id → verify ownership chain
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    await require_usable_image(session, data.image_document_id, user_id, current=existing.image_document_id)
    # Pass actor_id through so the audit log records who made the change
    # (BUG-AUDIT01).  Without it the service falls back to anonymous and
    # the FK to ``oe_users_user`` would fail.
    try:
        position = await service.update_position(position_id, data, actor_id=user_id)
    except ValueError as exc:
        # Probe-A scenario 11 - overflow cap and similar service-layer
        # validation failures are user-facing input errors, not 500s.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    # Issue #127: master propagation count / unlink flag is on the
    # position metadata; enrich linked_instance_count for masters.
    return await _position_to_response_with_links(service, position)


@router.put(
    "/boqs/{boq_id}/quantity-factor/",
    response_model=BOQQuantityFactorResult,
    summary="Set the bill's default quantity factor",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def set_boq_quantity_factor(
    boq_id: uuid.UUID,
    data: BOQQuantityFactorUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQQuantityFactorResult:
    """Set or clear the default factor; lines with a net quantity are re-priced."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    repriced = await service.set_boq_quantity_factor(boq_id, data.quantity_factor)
    value = None if data.quantity_factor is None else format(data.quantity_factor.normalize(), "f")
    return BOQQuantityFactorResult(quantity_factor=value, repriced=repriced)


# ── v3.12.0 Stream A - bulk update & per-field restore ─────────────────────


@router.patch(
    "/boqs/{boq_id}/positions/bulk-update/",
    response_model=BulkUpdateResult,
    summary="Bulk update many positions",
    description=(
        "Apply one of four bulk mutations to many positions atomically: "
        "direct field assignment, multiply unit_rate by a factor, multiply "
        "quantity by a factor, or find-and-replace text in the description "
        "field. Each row goes through the normal update path so totals "
        "recompute, validation resets, and audit rows are written. For "
        "find_replace, rows with no match are silently skipped."
    ),
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def bulk_update_positions(
    boq_id: uuid.UUID,
    data: BulkPositionUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BulkUpdateResult:
    """Bulk-update endpoint - see :class:`BulkPositionUpdate` for payload.

    The umbrella activity-log entry uses ``action='position.bulk_<kind>'``
    and carries the full id list (plus failures) in ``changes``, so the
    activity panel renders one bulk row instead of N per-position rows.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    try:
        return await service.bulk_update_positions(boq_id, data, actor_id=user_id)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.post(
    "/boqs/{boq_id}/positions/link-peers/",
    response_model=PeerLinkResponse,
    summary="Link the occurrences of a recurring line",
    description=(
        "Links lines of one bill as occurrences of the same work. The lines take the description, unit, "
        "rate, classification and resources of source_id and keep their own quantity; afterwards an edit "
        "of any of them reaches the others. A source that is already linked takes the lines into its group."
    ),
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def link_peer_lines(
    boq_id: uuid.UUID,
    data: PeerLinkRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PeerLinkResponse:
    """Link occurrences (issue #593); see :meth:`BOQService.link_peer_lines`."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    result = await service.link_peer_lines(boq_id, data.ids, data.source_id, actor_id=user_id)
    return PeerLinkResponse(**result)


@router.post(
    "/boqs/{boq_id}/positions/restructure/",
    response_model=RestructureResult,
    summary="Rebuild sections from one level per row",
    description=(
        "Takes every row of the bill in document order with a level (0 = position, n = section of "
        "level n) and rebuilds the tree: a section hangs under the nearest open section of a lower "
        "level, a position under the deepest open section."
    ),
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def restructure_positions(
    boq_id: uuid.UUID,
    data: RestructureRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> RestructureResult:
    """Turn a flat bill into sections and sub-sections in one step."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    result = await service.restructure_positions(boq_id, data)
    await _log_activity(
        service,
        user_id=user_id,
        action="position_updated",
        target_type="boq",
        description=(
            f"Restructured bill: {result.sections} sections, {result.positions} positions "
            f"({result.converted_to_section} to section, {result.converted_to_position} to position)"
        ),
        boq_id=boq_id,
    )
    return result


@router.patch(
    "/boqs/{boq_id}/positions/sheet-edit/",
    response_model=SheetEditResult,
    summary="Write a spreadsheet-mode batch of cell edits",
    description=(
        "Writes different values to many positions in one transaction. Each row carries the version "
        "the client read; one stale row refuses the whole batch with 409. Totals and markups are "
        "recomputed exactly and the validation engine runs on the result."
    ),
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def sheet_edit_positions(
    boq_id: uuid.UUID,
    data: SheetEditRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> SheetEditResult:
    """Apply a sheet edit, then answer with new versions, exact totals and the validation verdict."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    try:
        rows, log_id = await service.apply_sheet_edits(boq_id, data, actor_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    report = await validate_boq(boq_id, user_id, payload, session, service)
    bill = await service.get_boq_with_positions(boq_id)
    counts = report.get("counts", {}) if isinstance(report, dict) else {}
    return SheetEditResult(
        rows=[
            SheetEditedRow(
                id=r.id,
                version=int(r.version or 0),
                quantity=Decimal(str(r.quantity)),
                unit_rate=Decimal(str(r.unit_rate)),
                total=Decimal(str(r.total)),
            )
            for r in rows
        ],
        direct_cost_total=bill.direct_cost_total,
        markups_total=bill.markups_total,
        grand_total=bill.grand_total,
        validation_status=report.get("status") if isinstance(report, dict) else None,
        validation_errors=int(counts.get("errors", 0)),
        validation_warnings=int(counts.get("warnings", 0)),
        issues=[
            {
                "position_id": r.get("element_ref"),
                "rule_id": r.get("rule_id"),
                "severity": r.get("severity"),
                "message": r.get("message"),
            }
            for r in (report.get("results", []) if isinstance(report, dict) else [])
            if not r.get("passed") and r.get("element_ref")
        ],
        log_id=log_id,
    )


@router.post(
    "/boqs/{boq_id}/positions/{position_id}/restore-field/",
    response_model=RestoreFieldResponse,
    summary="Restore a single field on a position from an activity-log entry",
    description=(
        "Look up the supplied log entry, verify it targets this position "
        "and recorded a change for the named field, then write the supplied "
        "value through the normal update path. A fresh log row is appended "
        "noting the source entry id so the restore chain is auditable."
    ),
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def restore_position_field(
    boq_id: uuid.UUID,
    position_id: uuid.UUID,
    data: RestoreFieldRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> RestoreFieldResponse:
    """Per-cell restore from a prior :class:`BOQActivityLog` entry."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # Cross-check the position membership before touching the service so
    # path-tampering returns 404 not 422.
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None or existing.boq_id != boq_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate(
                "errors.boq_position_not_in_boq", locale=get_locale(), position_id=position_id, boq_id=boq_id
            ),
        )
    updated = await service.restore_position_field(
        position_id,
        field=data.field,
        value=data.value,
        log_id=data.log_id,
        actor_id=user_id,
    )
    # Re-read the freshest log so we can echo the restore entry id.
    new_log_id: uuid.UUID | None = None
    try:
        recent, _total = await service.activity_repo.list_for_boq(boq_id, offset=0, limit=1)
        if recent and recent[0].action == "position.field_restored":
            new_log_id = recent[0].id
    except Exception:  # noqa: BLE001 - informational only
        new_log_id = None
    return RestoreFieldResponse(
        position_id=updated.id,
        field=data.field,
        restored_value=data.value,
        source_log_id=data.log_id,
        new_log_id=new_log_id,
    )


class _ResourceVariantRepickBody(BaseModel):
    """Payload for the per-resource variant re-pick endpoint."""

    model_config = ConfigDict(str_strip_whitespace=True)

    variant_code: str = Field(
        ...,
        min_length=1,
        max_length=512,
        description=(
            "Label of the desired variant in the resource's cached "
            "``available_variants`` array. Matches ``CostVariant.label``."
        ),
    )


class ResourceReplaceBody(BaseModel):
    """Confirmed replacement of one resource row by a matched cost item."""

    cost_item_id: uuid.UUID
    score: float | None = Field(default=None, ge=0, le=1, description="Match confidence the user saw, 0..1")
    quantity: Decimal | None = Field(default=None, ge=0, description="Keep the old quantity when omitted")
    version: int | None = Field(default=None, description="Position version the user read (409 when stale)")


@router.post(
    "/positions/{position_id}/resources/{resource_idx}/replace/",
    response_model=PositionResponse,
    summary="Replace a resource row by a matched cost item",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def replace_position_resource(
    position_id: uuid.UUID,
    resource_idx: int,
    data: ResourceReplaceBody,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Swap one resource row for a cost item the user picked from the ranked matches.

    Quantity and type of the old row stay; price, unit, name and code come
    from the cost item. The unit rate of the position is re-derived by the
    normal update. A locked bill answers 409, an unknown row or an unusable
    candidate (inactive, negative rate) 422.
    """
    from app.modules.boq.resource_replace import CandidateNotUsableError, replacement_row

    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    owning_boq = await service.boq_repo.get_by_id(existing.boq_id)
    if owning_boq is not None:
        await verify_project_access(owning_boq.project_id, str(user_id), session)
    await service._ensure_boq_writable(existing.boq_id)
    meta = dict(existing.metadata_) if isinstance(existing.metadata_, dict) else {}
    rows = [dict(r) if isinstance(r, dict) else {} for r in (meta.get("resources") or [])]
    if resource_idx < 0 or resource_idx >= len(rows):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"resource_idx {resource_idx} is out of range"
        )
    item = await CostItemRepository(session).get_by_id(data.cost_item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost item not found")
    if item.metadata_ and item.metadata_.get("variants"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cost item has variants, pick one in the cost database",
        )
    from app.modules.costs.router import _resolve_currency

    try:
        rows[resource_idx] = replacement_row(
            rows[resource_idx],
            item=item,
            currency=_resolve_currency(item.currency, getattr(item, "region", None)),
            score=data.score,
            quantity=data.quantity,
        )
    except CandidateNotUsableError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    meta["resources"] = rows
    position = await service.update_position(
        position_id, PositionUpdate(metadata=meta, version=data.version), actor_id=user_id
    )
    return _position_to_response(position)


@router.patch(
    "/positions/{position_id}/resources/{resource_idx}/variant/",
    response_model=PositionResponse,
    summary="Re-pick variant on an existing resource entry",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def repick_resource_variant(
    position_id: uuid.UUID,
    resource_idx: int,
    data: _ResourceVariantRepickBody,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Swap the variant on an already-added BOQ resource row.

    Reads the variant set cached on
    ``position.metadata.resources[resource_idx].available_variants`` (stamped
    at apply-time by the frontend), finds the variant whose label matches
    ``variant_code``, and patches that single resource's ``unit_rate``,
    ``variant`` marker, and ``variant_snapshot``. Other resources on the
    position are untouched - their snapshots keep their original
    ``captured_at`` per the v2.6.25 immutability contract.
    """
    # IDOR guard: load position → derive boq_id → verify ownership chain.
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)

    position = await service.repick_resource_variant(
        position_id,
        resource_idx,
        data.variant_code,
        actor_id=user_id,
    )
    return _position_to_response(position)


# ── Issue #127: linked-position (code reuse) endpoints ────────────────────────


@router.get(
    "/positions/{position_id}/links/",
    response_model=PositionLinksResponse,
    summary="List linked positions sharing this code",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_position_links(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionLinksResponse:
    """List every position that reuses this position's ``reference_code``.

    Issue #127. Returns the reuse group across the WHOLE project: which
    member is the master, per-instance ordinals + quantities + totals, and
    counts. A standalone position (code used once) returns ``linked=False``.
    """
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    return await service.list_links(position_id)


@router.post(
    "/positions/{position_id}/unlink/",
    response_model=PositionResponse,
    summary="Unlink a position from its reuse group",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def unlink_position(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Detach a position from its reference-code reuse group.

    Issue #127. Values are unchanged (the position keeps its definition
    and ``reference_code``); it just stops following the master. Unlinking
    a master promotes the oldest remaining instance (or dissolves the
    group) so no instance is orphaned.
    """
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    position = await service.unlink_position(position_id, actor_id=user_id)
    return await _position_to_response_with_links(service, position)


@router.delete(
    "/positions/{position_id}",
    status_code=204,
    summary="Delete position",
    dependencies=[Depends(RequirePermission("boq.delete"))],
)
async def delete_position(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    cascade: bool = Query(
        default=False,
        description="If true, delete all descendant positions when deleting a section.",
    ),
    service: BOQService = Depends(_get_service),
) -> None:
    """Delete a single position. For sections, pass ?cascade=true to delete children."""
    # IDOR guard: load position → derive boq_id → verify ownership chain
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.position_not_found", locale=get_locale())
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    await _log_activity(
        service,
        user_id=user_id,
        action="position_deleted",
        target_type="position",
        description=f"Deleted position {position_id} (cascade={cascade})",
        target_id=position_id,
    )
    await service.delete_position(position_id, cascade=cascade)


# ── POST /boqs/{boq_id}/audit/apply-fix - one-click estimate-audit fix ──────


class AuditFixBody(BaseModel):
    """Payload for applying a single one-click estimate-audit fix.

    ``fix_type`` selects the action; ``position_id`` is the primary line the fix
    targets (for rate / unit changes) and ``params`` carries the fix-specific
    values produced by the audit (target rate, target unit, duplicate ids,
    companion-line fields). Every referenced position is verified to belong to
    the BOQ before anything is written.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    fix_type: Literal[
        "set_rate_to_median",
        "switch_unit",
        "merge_duplicate",
        "add_companion_line",
    ]
    position_id: uuid.UUID | None = None
    params: dict[str, Any] = Field(default_factory=dict)


async def _require_boq_position(service: BOQService, position_id: uuid.UUID, boq_id: uuid.UUID) -> object:
    """Load a position and confirm it belongs to ``boq_id`` (else 404)."""
    pos = await service.position_repo.get_by_id(position_id)
    if pos is None or pos.boq_id != boq_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate(
                "errors.boq_position_not_in_boq", locale=get_locale(), position_id=position_id, boq_id=boq_id
            ),
        )
    return pos


def _decimal_param(raw: object) -> Decimal | None:
    """Parse a money param to Decimal, or ``None`` when blank/invalid."""
    from decimal import InvalidOperation

    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _next_free_ordinal(existing: set[str], base: str) -> str:
    """Return ``base`` if unused, otherwise ``base-2``, ``base-3`` ... free."""
    if base and base not in existing:
        return base
    counter = 2
    while f"{base}-{counter}" in existing:
        counter += 1
    return f"{base}-{counter}"


@router.post(
    "/boqs/{boq_id}/audit/apply-fix/",
    summary="Apply a one-click estimate-audit fix",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_audit_fix(
    boq_id: uuid.UUID,
    data: AuditFixBody,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Apply one estimate-audit fix, reusing the normal position write paths.

    ``set_rate_to_median`` / ``switch_unit`` patch the target line;
    ``merge_duplicate`` renumbers the redundant duplicate lines to fresh unique
    ordinals (non-destructive - no line is deleted); ``add_companion_line``
    inserts a first child line under an empty section. Totals recompute,
    validation resets and an audit-log row is written through the service, so a
    follow-up audit re-run reflects the change and the score improves.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    changed: list[str] = []
    result: dict[str, Any] = {"applied": True, "fix_type": data.fix_type}

    if data.fix_type in ("set_rate_to_median", "switch_unit"):
        if data.position_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=translate("errors.boq_fix_position_id_required", locale=get_locale()),
            )
        await _require_boq_position(service, data.position_id, boq_id)
        if data.fix_type == "set_rate_to_median":
            rate = _decimal_param(data.params.get("unit_rate"))
            if rate is None or rate < 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=translate("errors.boq_fix_unit_rate_required", locale=get_locale()),
                )
            update = PositionUpdate(unit_rate=rate)
        else:
            unit = str(data.params.get("unit") or "").strip()[:20]
            if not unit:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=translate("errors.boq_fix_unit_required", locale=get_locale()),
                )
            update = PositionUpdate(unit=unit)
        try:
            await service.update_position(data.position_id, update, actor_id=user_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        changed.append(str(data.position_id))

    elif data.fix_type == "merge_duplicate":
        dup_ids = data.params.get("duplicate_position_ids") or []
        if not isinstance(dup_ids, list) or not dup_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=translate("errors.boq_fix_duplicates_required", locale=get_locale()),
            )
        boq_data = await service.get_boq_with_positions(boq_id)
        existing_ordinals = {p.ordinal for p in (boq_data.positions or [])}
        for raw_id in dup_ids:
            try:
                dup_id = uuid.UUID(str(raw_id))
            except (ValueError, TypeError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid position id: {raw_id!r}",
                ) from exc
            dup_pos = await _require_boq_position(service, dup_id, boq_id)
            new_ord = _next_free_ordinal(existing_ordinals, str(getattr(dup_pos, "ordinal", "")))
            existing_ordinals.add(new_ord)
            try:
                await service.update_position(dup_id, PositionUpdate(ordinal=new_ord), actor_id=user_id)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
            changed.append(str(dup_id))
        result["kept_position_id"] = str(data.params.get("keep_position_id") or "")

    else:  # add_companion_line
        boq_data = await service.get_boq_with_positions(boq_id)
        existing_ordinals = {p.ordinal for p in (boq_data.positions or [])}
        parent = None
        section_id = data.params.get("section_id")
        if section_id:
            try:
                parent_uuid = uuid.UUID(str(section_id))
            except (ValueError, TypeError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid section id: {section_id!r}",
                ) from exc
            parent = await _require_boq_position(service, parent_uuid, boq_id)
        base = f"{getattr(parent, 'ordinal', '')}.001" if parent else f"{len(boq_data.positions or []) + 1:03d}"
        new_ord = _next_free_ordinal(existing_ordinals, base)
        unit = str(data.params.get("unit") or "pcs").strip()[:20] or "pcs"
        rate = _decimal_param(data.params.get("unit_rate")) or Decimal("0")
        try:
            qty = float(data.params.get("quantity") or 1)
        except (ValueError, TypeError):
            qty = 1.0
        # Give the companion a non-empty placeholder description so the re-run
        # audit does not immediately flag it as missing a description; the
        # estimator renames it in place.
        description = str(data.params.get("description") or "").strip() or "New item"
        create = PositionCreate(
            boq_id=boq_id,
            parent_id=(getattr(parent, "id", None) if parent else None),
            ordinal=new_ord,
            description=description,
            unit=unit,
            quantity=max(qty, 0.0),
            unit_rate=rate,
            source="manual",
            metadata={"audit_companion": True},
        )
        new_pos = await service.add_position(create)
        changed.append(str(new_pos.id))
        result["created_position_id"] = str(new_pos.id)

    await _log_activity(
        service,
        user_id=user_id,
        action="position.audit_fix_applied",
        target_type="position",
        description=f"Applied estimate-audit fix '{data.fix_type}'",
        boq_id=boq_id,
        target_id=(uuid.UUID(changed[0]) if changed else None),
    )

    result["position_ids"] = changed
    return result


@router.post(
    "/boqs/{boq_id}/positions/reorder/",
    summary="Reorder positions",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def reorder_positions(
    boq_id: uuid.UUID,
    payload: CurrentUserPayload,
    session: SessionDep,
    data: dict = Body(...),
    user_id: CurrentUserId = None,
    service: BOQService = Depends(_get_service),
) -> dict:
    """Reorder positions within a BOQ.

    Expects ``{"position_ids": ["uuid1", "uuid2", ...]}``.
    The list order determines the new ``sort_order`` for each position.
    """
    # IDOR guard: verify BOQ ownership before any mutation
    await _verify_boq_owner(session, boq_id, user_id, payload)
    raw_ids = data.get("position_ids", [])
    if len(raw_ids) > 50_000:
        raise HTTPException(status_code=400, detail="Cannot reorder more than 50,000 positions at once")
    try:
        position_ids = [pid if isinstance(pid, uuid.UUID) else uuid.UUID(str(pid)) for pid in raw_ids]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="position_ids must contain position UUIDs only") from exc
    await service.reorder_positions(boq_id, position_ids)
    await _log_activity(
        service,
        user_id=user_id,
        action="position_updated",
        target_type="boq",
        description=f"Reordered {len(position_ids)} positions",
        boq_id=boq_id,
    )
    return {"ok": True}


# ── BOQ limits (Issue #136) ───────────────────────────────────────────────────


@router.get(
    "/limits/",
    summary="BOQ structural limits (max nesting depth, etc.)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq_limits() -> dict[str, int]:
    """Return server-enforced BOQ structural limits.

    Issue #136 - the editor reads ``max_nesting_depth`` so it can disable
    "add child" / "add sub-section" once the configurable cap is reached
    and show a tooltip, keeping the UI in lock-step with the backend
    validation (single source of truth: ``service.MAX_NESTING_DEPTH``).
    """
    return {"max_nesting_depth": MAX_NESTING_DEPTH}


# ── Section CRUD ──────────────────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/sections/",
    response_model=PositionResponse,
    status_code=201,
    summary="Create section",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def create_section(
    boq_id: uuid.UUID,
    data: SectionCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> PositionResponse:
    """Create a section header row in a BOQ.

    Sections are positions with unit="section", quantity=0, unit_rate=0.
    They serve as grouping headers for estimating line items.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    section = await service.create_section(boq_id, data)
    return _position_to_response(section)


# ── Markup CRUD ───────────────────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/markups/",
    response_model=MarkupListResponse,
    summary="List markups",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_markups(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> MarkupListResponse:
    """List all markups for a BOQ, with any escalation factor resolved.

    The factor is attached here rather than left to the client because the
    browser holds no cost-index series. Resolving it once on the way out keeps
    the date-to-date arithmetic in the price-index module and still lets the
    markup panel mirror the cascade locally.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    markups = await service.list_markups(boq_id)
    # The check above lets an admin through for a bill that no longer exists.
    if (
        not markups
        and payload.get("role") == "admin"
        and await service.position_repo.project_id_for_boq(boq_id) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=translate("errors.boq_not_found", locale=get_locale())
        )
    factors = await service.escalation_factors(markups)
    rows: list[MarkupResponse] = []
    for markup in markups:
        row = _markup_to_response(markup)
        row.escalation_factor = factors.get(markup.id)
        rows.append(row)
    return MarkupListResponse(markups=rows)


@router.post(
    "/boqs/{boq_id}/markups/",
    response_model=MarkupResponse,
    status_code=201,
    summary="Add markup",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def add_markup(
    boq_id: uuid.UUID,
    data: MarkupCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> MarkupResponse:
    """Add a markup/overhead line to a BOQ."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    markup = await service.add_markup(boq_id, data)
    return _markup_to_response(markup)


@router.patch(
    "/boqs/{boq_id}/markups/{markup_id}",
    response_model=MarkupResponse,
    summary="Update markup",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def update_markup(
    boq_id: uuid.UUID,
    markup_id: uuid.UUID,
    data: MarkupUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> MarkupResponse:
    """Update a markup/overhead line on a BOQ."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # IDOR guard: owning the URL boq_id is not enough - confirm the markup
    # actually belongs to it, otherwise a user owning BOQ-A could mutate a markup
    # of another tenant's BOQ-B via /boqs/{A}/markups/{B-markup-id} (404, not 403,
    # to avoid leaking existence - same cross-check delete_quantity_link uses).
    existing_markup = await service.markup_repo.get_by_id(markup_id)
    if existing_markup is None or existing_markup.boq_id != boq_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Markup not found",
        )
    markup = await service.update_markup(markup_id, data)
    return _markup_to_response(markup)


@router.delete(
    "/boqs/{boq_id}/markups/{markup_id}",
    status_code=204,
    summary="Delete markup",
    dependencies=[Depends(RequirePermission("boq.delete"))],
)
async def delete_markup(
    boq_id: uuid.UUID,
    markup_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> None:
    """Delete a markup/overhead line from a BOQ."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # IDOR guard: owning the URL boq_id is not enough - confirm the markup
    # actually belongs to it, otherwise a user owning BOQ-A could delete a markup
    # of another tenant's BOQ-B via /boqs/{A}/markups/{B-markup-id} (404, not 403,
    # to avoid leaking existence - same cross-check delete_quantity_link uses).
    existing_markup = await service.markup_repo.get_by_id(markup_id)
    if existing_markup is None or existing_markup.boq_id != boq_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Markup not found",
        )
    await service.delete_markup(markup_id)


@router.post(
    "/boqs/{boq_id}/markups/apply-defaults/",
    response_model=list[MarkupResponse],
    summary="Apply regional default markups",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_default_markups(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    region: str | None = Query(
        default=None,
        description=(
            "Region code, one of: "
            f"{', '.join(sorted(DEFAULT_MARKUP_TEMPLATES))}. "
            "Omit it to resolve the region from the project's own country."
        ),
    ),
    service: BOQService = Depends(_get_service),
) -> list[MarkupResponse]:
    """Apply regional default markups to a BOQ.

    Replaces any existing markups with the standard template for the region.
    Pass region as query parameter: ``?region=DACH``. The list of codes is read
    from the markup table itself rather than written out here, because it was
    written out here: the docstring and the query description both carried a
    hand-kept list of fourteen regions, and six national stacks were added
    without either of them noticing. A caller reading the API had no way to
    learn that Hungary, Italy, Spain, the Netherlands, Poland or Turkiye had a
    stack at all.

    Omitting ``region`` now means "decide from the project" rather than "use
    the neutral stack". The resolution reads the project's ``country_code``
    against the markup table's country map, and a country the table does not
    cover falls to the neutral stack rather than to a neighbour.

    That was not safe until v3319. The column was NOT NULL with a 'DE' default
    while the API accepted the field as optional, so a project where nobody had
    chosen a country was stored identically to a German one, and deriving from
    it would have quoted an unstated market with German overheads, German
    profit and German VAT. The migration makes an unknown country expressible,
    and an unknown country resolves to the neutral stack, which is exactly what
    every caller used to get.

    ``project.region`` is deliberately not consulted, despite the name. It
    holds a cost-database region slug and is read as one by the cost lookups
    and by language inference, so reading it here would give one column two
    meanings that disagree the first time a Hungarian project prices from an
    Austrian cost database.
    """
    # IDOR guard: this destructively REPLACES all markups, yet the global
    # boq.update role is not project-scoped - verify the caller may access the
    # BOQ's project before wiping/resetting markups on a BOQ in another tenant.
    await _verify_boq_owner(session, boq_id, user_id, payload)
    markups = await service.apply_default_markups(boq_id, region)
    return [_markup_to_response(m) for m in markups]


# ── Feature 1: model→BOQ quantity links ───────────────────────────────────────


@router.get(
    "/positions/{position_id}/quantity-links/",
    response_model=list[QuantityLinkResponse],
    summary="List quantity links for a position",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_quantity_links(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[QuantityLinkResponse]:
    """List every live model→position quantity binding for a position."""
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    return await service.list_quantity_links(position_id)


@router.post(
    "/positions/{position_id}/quantity-links/",
    response_model=QuantityLinkResponse,
    status_code=201,
    summary="Bind a position quantity to BIM model elements",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def create_quantity_link(
    position_id: uuid.UUID,
    data: QuantityLinkCreate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> QuantityLinkResponse:
    """Create a live binding (extraction rule) - does NOT change the quantity.

    The position's quantity is only ever changed by an explicit confirm
    (the architecture guide §7 - human-confirmed). Creating the link records the rule
    and provenance so a later model revision can be re-pulled for review.
    """
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    if data.element_source == "inherit" and data.replace_own:
        # Replacing the line's own links removes BIM element links, which
        # takes the same permission as removing them on the BIM side.
        await RequirePermission("bim.delete")(payload)
    link = await service.create_quantity_link(position_id, data, created_by=user_id)
    if data.element_source == "inherit":
        description = "Quantity taken from the model elements of the section above"
    else:
        description = (
            f"Bound {data.quantity_field or data.formula} → quantity from "
            f"{len(data.element_stable_ids)} model element(s)"
        )
    await _log_activity(
        service,
        user_id=user_id,
        action="quantity_link_created",
        target_type="position",
        description=description,
        boq_id=existing.boq_id,
        target_id=position_id,
    )
    return link


@router.patch(
    "/positions/{position_id}/quantity-links/{link_id}",
    response_model=QuantityLinkResponse,
    summary="Replace the imposed variables of a quantity link",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def update_quantity_link(
    position_id: uuid.UUID,
    link_id: uuid.UUID,
    data: QuantityLinkUpdate,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> QuantityLinkResponse:
    """Change the rule only; the quantity moves on the next refresh and apply."""
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    link = await service.quantity_link_repo.get_by_id(link_id)
    if link is None or link.position_id != position_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quantity link not found")
    return await service.update_quantity_link(link_id, data)


@router.get(
    "/boqs/{boq_id}/quantity-links/",
    response_model=list[QuantityLinkResponse],
    summary="List every quantity link of a bill with its health",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_boq_quantity_links(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[QuantityLinkResponse]:
    """All links of the bill, so the grid can mark lines whose quantity left elements out."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    return await service.list_boq_quantity_links(boq_id)


@router.delete(
    "/positions/{position_id}/quantity-links/{link_id}",
    status_code=204,
    summary="Delete a quantity link",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def delete_quantity_link(
    position_id: uuid.UUID,
    link_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> None:
    """Stop tracking a binding. The last-applied quantity stays put."""
    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)
    link = await service.quantity_link_repo.get_by_id(link_id)
    if link is None or link.position_id != position_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quantity link not found")
    await service.delete_quantity_link(link_id)


@router.post(
    "/boqs/{boq_id}/quantity-links/refresh/",
    response_model=QuantityLinkRefreshResponse,
    summary="Re-pull bound quantities against the latest model version",
    # Refresh persists the stale flag on each link, so it is a write.
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def refresh_quantity_links(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> QuantityLinkRefreshResponse:
    """Probe every link against the latest model and flag stale links; positions are not changed.

    Returns a per-position review payload (old qty, new computed qty,
    delta, contributing elements). Applying the change is a separate,
    explicit confirm call.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    return await service.refresh_quantity_links(boq_id)


@router.post(
    "/boqs/{boq_id}/quantity-links/apply/",
    response_model=QuantityLinkApplyResponse,
    summary="Apply re-pulled quantities to the chosen positions",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_quantity_links(
    boq_id: uuid.UUID,
    data: QuantityLinkApplyRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> QuantityLinkApplyResponse:
    """Human-confirmed apply: only the listed links write to their positions.

    Each applied position records a provenance entry in
    ``metadata.model_quantity_pull`` / ``..._history`` - the figure's
    origin is auditable and never silently overwritten.
    """
    await _verify_boq_owner(session, boq_id, user_id, payload)
    result = await service.apply_quantity_links(boq_id, data.link_ids, applied_by=user_id)
    await _log_activity(
        service,
        user_id=user_id,
        action="quantity_link_applied",
        target_type="boq",
        description=(f"Applied {result.applied} model-driven quantity update(s)"),
        boq_id=boq_id,
    )
    return result


# ── Feature 2: estimate baseline / line-level comparison ──────────────────────


@router.get(
    "/boqs/{boq_id}/compare/{other_id}",
    response_model=BOQCompareResponse,
    summary="Line-level comparison of two BOQs",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def compare_boqs(
    boq_id: uuid.UUID,
    other_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQCompareResponse:
    """Compare two BOQs line-by-line (added / removed / qty / rate / delta).

    Pure read. Ownership is verified on BOTH BOQs so a baseline can never
    leak positions from a project the caller does not own.
    """
    await _verify_boqs_owner(session, [boq_id, other_id], user_id, payload)
    return await service.compare_boqs(boq_id, other_id)


# ── Snapshots (Version History) ───────────────────────────────────────────────


def _snap_to_response(s: "BOQSnapshot", totals: Mapping[str, Any] | None = None) -> SnapshotResponse:
    """Build a SnapshotResponse; ``totals`` is what the snapshot recorded about its own total."""
    known = totals or {}
    grand_total: Decimal | None = None
    if s.total_value is not None:
        try:
            grand_total = Decimal(str(s.total_value))
        except (InvalidOperation, ValueError, TypeError):
            grand_total = None
    return SnapshotResponse(
        id=s.id,
        boq_id=s.boq_id,
        name=s.name,
        description=s.description or "",
        position_count=s.position_count,
        grand_total=grand_total,
        grand_total_basis=known.get("basis", "positions_only"),
        currency=known.get("currency"),
        is_total_complete=known.get("is_total_complete"),
        fx_missing=known.get("fx_missing", []),
        created_at=s.created_at,
        created_by=s.created_by,
    )


@router.get(
    "/boqs/{boq_id}/snapshots/",
    response_model=list[SnapshotResponse],
    summary="List snapshots",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_snapshots(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[SnapshotResponse]:
    """List all snapshots for a BOQ, newest first."""
    # IDOR guard: the global boq.read role is not project-scoped - verify the
    # caller may access this BOQ's project before listing its version history.
    await _verify_boq_owner(session, boq_id, user_id, payload)
    snapshots = await service.list_snapshots(boq_id)
    totals = await service.snapshot_total_facts(boq_id)
    return [_snap_to_response(s, totals.get(s.id)) for s in snapshots]


@router.post(
    "/boqs/{boq_id}/snapshots/",
    response_model=SnapshotResponse,
    status_code=201,
    summary="Create snapshot",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def create_snapshot(
    boq_id: uuid.UUID,
    data: SnapshotCreate,
    payload: CurrentUserPayload,
    session: SessionDep,
    user_id: CurrentUserId = None,
    service: BOQService = Depends(_get_service),
) -> SnapshotResponse:
    """Create a point-in-time snapshot of the current BOQ state."""
    # IDOR guard: the global boq.update role is not project-scoped - verify the
    # caller may access this BOQ's project before snapshotting it.
    await _verify_boq_owner(session, boq_id, user_id, payload)
    snap = await service.create_snapshot(boq_id, name=data.name, description=data.description, user_id=user_id)
    return _snap_to_response(snap, snap.snapshot_data.get(SNAPSHOT_TOTALS_KEY))


@router.get(
    "/boqs/{boq_id}/snapshots/{snapshot_id}",
    response_model=SnapshotDetail,
    summary="Get snapshot detail",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_snapshot(
    boq_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> SnapshotDetail:
    """Return a single snapshot with the full data payload."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    snap = await service.get_snapshot(boq_id, snapshot_id)
    base = _snap_to_response(snap, snap.snapshot_data.get(SNAPSHOT_TOTALS_KEY))
    return SnapshotDetail(
        **base.model_dump(),
        snapshot_data=snap.snapshot_data,
    )


@router.delete(
    "/boqs/{boq_id}/snapshots/{snapshot_id}",
    status_code=204,
    summary="Delete snapshot",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def delete_snapshot(
    boq_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> None:
    """Delete a snapshot permanently."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    await service.delete_snapshot(boq_id, snapshot_id)


@router.post(
    "/boqs/{boq_id}/snapshots/compare",
    response_model=SnapshotCompareResponse,
    summary="Compare two snapshots",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def compare_snapshots(
    boq_id: uuid.UUID,
    data: SnapshotCompareRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> SnapshotCompareResponse:
    """Compare two snapshots of the same BOQ and return a position-level diff."""
    await _verify_boq_owner(session, boq_id, user_id, payload)
    result = await service.compare_snapshots(boq_id, data.snapshot_id_a, data.snapshot_id_b)
    return SnapshotCompareResponse(
        snapshot_a=_snap_to_response(result["snapshot_a"], result["snapshot_a"].snapshot_data.get(SNAPSHOT_TOTALS_KEY)),
        snapshot_b=_snap_to_response(result["snapshot_b"], result["snapshot_b"].snapshot_data.get(SNAPSHOT_TOTALS_KEY)),
        added=[SnapshotPositionDiff(**p) for p in result["added"]],
        removed=[SnapshotPositionDiff(**p) for p in result["removed"]],
        changed=[SnapshotPositionDiff(**p) for p in result["changed"]],
        summary=result["summary"],
    )


@router.post(
    "/boqs/{boq_id}/restore/{snapshot_id}",
    response_model=BOQWithPositions,
    summary="Restore snapshot",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def restore_snapshot(
    boq_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQWithPositions:
    """Restore a BOQ to a previous snapshot state."""
    # IDOR guard: restore OVERWRITES the BOQ, yet the global boq.update role is
    # not project-scoped - verify the caller may access this BOQ's project before
    # rolling it back to a snapshot in a project/tenant they cannot access.
    await _verify_boq_owner(session, boq_id, user_id, payload)
    boq = await service.restore_snapshot(boq_id, snapshot_id)
    return boq


# ── Validation ────────────────────────────────────────────────────────────────


async def _unreviewed_proposal_meta(
    session: SessionDep,
    project_id: uuid.UUID,
    rule_sets: list[str],
) -> dict[str, int]:
    """Count takeoff rows still awaiting review, for the validation report.

    A proposal is a suggestion, not a measurement, so it is deliberately kept
    out of priced quantities. That exclusion is correct and silent, which is
    the problem: a BOQ total can be short of what the drawings show with
    nothing on the report to explain the difference.
    ``ai_takeoff.unreviewed_proposals`` says so, but only if it is handed a
    count.

    Nothing is counted when ``rule_sets`` does not reach that rule. A project
    that configures its own sets and leaves out the one the rule belongs to
    has opted out of the warning, and a count nobody reads is a query per
    validation for nothing. The registry is asked the same question the engine
    asks, so this stays true if the rule is ever filed elsewhere.

    Returns an empty dict when the count cannot be taken. The rule reads an
    absent key as "no claim" rather than as zero, so a failed query stays
    quiet instead of certifying a review queue nobody has looked at.
    """
    from app.core.validation.engine import rule_registry
    from app.core.validation.rules import UNREVIEWED_PROPOSALS_META_KEY, TakeoffUnreviewedProposalsRule
    from app.modules.takeoff.repository import MeasurementRepository

    wanted = TakeoffUnreviewedProposalsRule.rule_id
    if not any(rule.rule_id == wanted and rule.enabled for rule in rule_registry.get_rules_for_sets(rule_sets)):
        return {}

    try:
        pending = await MeasurementRepository(session).count_unreviewed_for_project(project_id)
    except Exception as exc:  # noqa: BLE001 - a missing count must not cost the whole report
        logger.warning("BOQ validation could not count unreviewed takeoff proposals: %s", exc)
        return {}
    meta: dict[str, Any] = {UNREVIEWED_PROPOSALS_META_KEY: pending}
    try:
        from app.core.validation.rules import UNSURE_ACCEPTED_META_KEY

        meta[UNSURE_ACCEPTED_META_KEY] = await MeasurementRepository(session).count_unsure_confirmed_for_project(
            project_id
        )
    except Exception as exc:  # noqa: BLE001 - an absent count leaves the rule silent
        logger.warning("BOQ validation could not count unsure AI takeoff quantities: %s", exc)
    return meta


# Classification standard -> the rule set that checks it. Module level so a
# test can hold every value against the rule sets the engine registers.
_STANDARD_RULE_SETS: dict[str, str] = {
    "din276": "din276",
    "nrm": "nrm",
    "masterformat": "masterformat",
    "sinapi": "sinapi",
    # NBR 12721 (Brazil ABNT cost-group hierarchy) - picked up when a
    # Brazilian project sets classification_standard="nbr" explicitly.
    # SINAPI rules also fire via the BR region rules below; the two
    # rule packs are complementary, not redundant.
    "nbr": "nbr",
    "gesn": "gesn",
    "dpgf": "dpgf",
    "onorm": "onorm",
    "gbt50500": "gbt50500",
    "cpwd": "cpwd",
    "birimfiyat": "birimfiyat",
    "sekisan": "sekisan",
    "bc3": "bc3",
    # Hungary. The classification is called ``tetelrend`` and the rule set
    # that checks it is called ``hungary``: two names for one market, and a
    # lookup keyed on the first that expects the second finds nothing. The
    # engine logs an unknown rule set and carries on, so a Hungarian project
    # validated without a single Hungarian rule and nothing said so.
    "tetelrend": "hungary",
    # China. The registry and the demos store the standard as ``gb50500``,
    # the rule set is registered as ``gbt50500``: the same two-names shape as
    # Hungary, reachable whenever a Chinese project's region names no country.
    "gb50500": "gbt50500",
    # Poland. A kosztorys cites the KNR catalogue table of every line under
    # ``knr``; the rule set that checks it is ``poland``.
    "knr": "poland",
    # Italy. A computo cites the prezzario voce of every line under ``voci``,
    # the registry's standard for IT; the rule set that checks it is ``italy``.
    "voci": "italy",
}


# Rule sets that fail every line with an error unless it carries a code of
# one classification standard, and the classification key they read. A country
# row is added to every project of the country whatever standard it declares,
# so a row that carried one of these for another standard failed a correctly
# coded bill line by line: the Swiss BKP bill against DIN 276, the Emirati
# MasterFormat bill against NRM, the Mexican and Spanish bills against BC3 and
# MasterFormat. :func:`_build_rule_sets` drops such a set when the project
# names a different standard. The import persistence reads the same table to
# carry a line's raw code under the key the project's rules read.
_CLASSIFICATION_CODE_SETS: dict[str, str] = {
    "din276": "din276",
    "nrm": "nrm",
    "masterformat": "masterformat",
    "sinapi": "sinapi",
    "gesn": "gesn",
    "gbt50500": "gb50500",
    "cpwd": "cpwd",
    "hungary": "tetelrend",
    "birimfiyat": "birimfiyat",
    "sekisan": "sekisan",
    "bc3": "bc3",
    "poland": "knr",
    "italy": "voci",
}

# The code sets a spreadsheet import carries its code column into. Each is a
# market's own price-book or item code, which a bill of that market prints in
# its code column: the CPWD DSR item, the GESN rate, the SINAPI composition,
# the GB 50500 item code, the poz number, the sekisan item, the KNR table, the
# Hungarian item code, the BC3 concept code. The column holds other things
# too (a price list entry, another bank's composition, a quota number), so a
# value is carried only when it has the key's shape, see
# :func:`_national_code_value`. DIN 276,
# NRM and MasterFormat are left out on purpose. The importer recognises NRM
# and MasterFormat codes by their shape, and DIN 276 is the cost-group axis
# many markets map their bills onto beside a national code (Romania, Greece,
# Ukraine, Croatia, Czechia, Belgium), so the code column of such a bill is
# the national code and copying it under ``din276`` would turn a missing
# cost group into a wrong one.
_IMPORT_CARRIED_CODE_SETS: frozenset[str] = frozenset(
    {"sinapi", "gesn", "gbt50500", "cpwd", "hungary", "birimfiyat", "sekisan", "bc3", "poland", "italy"}
)


def _national_code_key(rule_sets: list[str], classification_standard: str) -> str | None:
    """The classification key an imported line's raw code is carried under.

    The rule sets are the project's, as :func:`_build_rule_sets` returns them.
    The set of the project's standard wins; otherwise the key is taken only
    when exactly one carried code set is in play, since with two there is no
    telling which the column holds.
    """
    carried = [rs for rs in rule_sets if rs in _IMPORT_CARRIED_CODE_SETS]
    std_rule = _STANDARD_RULE_SETS.get((classification_standard or "").strip().lower())
    if std_rule in carried:
        return _CLASSIFICATION_CODE_SETS[std_rule]
    keys = {_CLASSIFICATION_CODE_SETS[rs] for rs in carried}
    return keys.pop() if len(keys) == 1 else None


# The printed prefix of a GESN norm code and of the federal and territorial
# unit rates priced from it: "ГЭСН06-01-001-01", "ФЕР 06-01-001-01". The rule
# reads the bare number, which is also how the platform's own Russian bill
# stores it. The montage, commissioning and repair collections (ГЭСНм, ГЭСНп,
# ГЭСНр and their ФЕР and ТЕР twins) are left out on purpose: they reuse the
# construction collection's numbers, so stripping their prefix would file a
# montage norm as the construction norm with the same number.
_GESN_PRINTED_PREFIX = re.compile(r"^(?:ГЭСН|ФЕР|ТЕР|GESN|FER|TER)(?![мпрmpr])[\s-]*", re.IGNORECASE)


def _national_code_value(key: str, value: str, classification: dict[str, Any]) -> str | None:
    """``value`` as the national rules under ``key`` read it, or ``None`` when it is not such a code.

    A code column holds whatever the estimator wrote: a norm code, a price
    list entry ("Прайс-лист"), a regional price base item ("ФССЦ-04.1.02.05-0006"),
    another bank's composition. Copying all of it under the national key turned
    an uncoded line into a line that cites a norm it does not cite, and the
    format rules then warned on every line. So a value is carried only when it
    has the shape the key's own format rule accepts, read from the rule itself
    so the two cannot drift. Keys whose rule set checks no format (``cpwd``,
    ``sekisan``) take the value as it is.

    A SINAPI code is carried only from a line whose bank is SINAPI or not
    given: an orçamento mixes SINAPI, SICRO, ORSE and own compositions in one
    code column and says which in its bank column.
    """
    from app.core.validation import rules as national_rules

    if key == "gesn":
        bare = re.sub(r"\s+", "", _GESN_PRINTED_PREFIX.sub("", value))
        return bare if national_rules.GESNValidCode._PATTERN.match(bare) else None
    if key == "birimfiyat":
        return value if national_rules.BirimFiyatValidPoz.poz_is_well_formed(value) else None
    if key == "sinapi":
        bank = str(classification.get("banco") or "").strip().upper()
        if bank and not bank.startswith("SINAPI"):
            return None
        return value if national_rules._SINAPI_CODE_RE.match(value) else None
    if key == "gb50500":
        # A quota number ("A1-1", the 定额编号 column) is not a bill item code.
        return value if value.isdigit() and len(value) in (9, 12) else None
    if key == "tetelrend":
        code = re.sub(r"\s+", "", value).upper()
        building = national_rules._HU_BUILDING_CODE_RE.match(code)
        return value if building or national_rules._HU_INFRA_CODE_RE.match(code) else None
    if key == "knr":
        recognised = national_rules._PL_KNR_REFERENCE.match(value) or national_rules._PL_OWN_CALCULATION.match(value)
        return value if recognised else None
    if key == "bc3":
        shaped = national_rules.BC3ValidCode._PATTERN.match(value) and not value.startswith(".")
        return value if shaped else None
    if key == "voci":
        # The tariffa column of a computo: a ministry coded voce, a nuovo
        # prezzo, or the item path of a list that prints no region prefix
        # (Lazio, Umbria). A path is carried and left to the format rule to
        # judge; a word is not a voce.
        from app.core.validation.rules import italy_prezzario

        if italy_prezzario.voce_code_is_well_formed(value):
            return value
        return value if italy_prezzario.looks_like_item_path(value) else None
    return value


def _carry_national_code(classification: Any, key: str | None, *, is_section: bool) -> Any:
    """``classification`` with its raw code also under ``key``, the key the project's rules read.

    An importer files a code column under ``code``, or under ``nrm`` or
    ``masterformat`` when the code has that shape (a DSR item "2.8.1" looks
    like an NRM element). The national rules read their own key, so a bill
    whose every line carried its code failed every line as uncoded. A key the
    line already has is never overwritten, and section rows are left alone.
    A value that is not a code of that key's kind stays under ``code`` only,
    see :func:`_national_code_value`. The input is not modified.
    """
    if key is None or is_section or not isinstance(classification, dict):
        return classification
    if str(classification.get(key) or "").strip():
        return classification
    for source in ("code", "nrm", "masterformat"):
        value = str(classification.get(source) or "").strip()
        if value:
            carried = _national_code_value(key, value, classification)
            return {**classification, key: carried} if carried else classification
    return classification


async def _project_national_code_key(boq_id: uuid.UUID, service: BOQService) -> str | None:
    """:func:`_national_code_key` for the project the BOQ belongs to, ``None`` if it cannot be read."""
    from app.modules.projects.repository import ProjectRepository

    try:
        boq = await service.get_boq(boq_id)
        project = await ProjectRepository(service.session).get_by_id(boq.project_id)
    except Exception as exc:  # noqa: BLE001 - a failed lookup must never block an import
        logger.warning("Import could not read the project of BOQ %s for its code key: %s", boq_id, exc)
        return None
    if project is None:
        return None
    rule_sets = _build_rule_sets(
        project_rule_sets=project.validation_rule_sets or ["boq_quality"],
        classification_standard=project.classification_standard or "",
        region=project.region or "",
        country_code=getattr(project, "country_code", None),
    )
    return _national_code_key(rule_sets, project.classification_standard or "")


# Map country → additional rule sets. This is the rule-pack axis, not
# the classification-standard axis, and it stays a table of its own on
# purpose: a country reads exactly one classification standard but can
# pull several rule packs, so Spain carries BC3 plus MasterFormat and
# Germany carries GAEB plus DIN 276. Folding the two together would
# lose that.
#
# What it does share with the standard registry is the normaliser. The
# keys are ISO 3166-1 alpha-2 and the lookup goes through
# ``normalise_region``, so ``DACH``, ``DE`` and ``DE_BERLIN`` all reach
# the German row. Before that they did not: the region was upper-cased
# and looked up verbatim, so a project keyed to a catalogue region such
# as ``PL_WARSAW`` or ``DE_MUNICH`` picked up no regional rule pack at
# all.
#
# Hispanophone markets pick up BC3 - FIEBDC-3 is the de-facto BOQ
# format in Spain (AENOR-mandated for public tenders) and much of
# LATAM. MasterFormat rides along on the US-/CA-leaning LATAM markets
# that have historically adopted CSI classification alongside BC3.
_COUNTRY_RULE_SETS: dict[str, list[str]] = {
    "DE": ["gaeb", "din276"],
    "AT": ["gaeb", "onorm"],
    # Swiss bills are coded in BKP / eBKP-H, which has no rule set yet, so
    # the row carries the GAEB structure checks and no DIN 276 cost group rule.
    "CH": ["gaeb"],
    "GB": ["nrm"],
    # The Commonwealth markets the registry maps onto NRM, which their packs
    # declare too. Without a row a project created before the pack was active
    # ran no national rule at all, the Hungarian defect of 5460729b7.
    "IE": ["nrm"],
    "AU": ["nrm"],
    "NZ": ["nrm"],
    "SG": ["nrm"],
    "NG": ["nrm"],
    "ZA": ["nrm"],
    "US": ["masterformat"],
    "CA": ["masterformat"],
    "FR": ["dpgf"],
    "BR": ["sinapi"],
    "RU": ["gesn"],
    "CN": ["gbt50500", "cn_vat"],
    "IN": ["cpwd"],
    "TR": ["birimfiyat"],
    "JP": ["sekisan"],
    # The Gulf tenders against MasterFormat, which is what the registry, the
    # UAE and Saudi packs and every Gulf demo say. The row said NRM for the
    # Emirates and failed every line of a MasterFormat bill.
    "AE": ["masterformat"],
    "SA": ["masterformat"],
    "QA": ["masterformat"],
    "KW": ["masterformat"],
    "BH": ["masterformat"],
    "OM": ["masterformat"],
    # Egypt tenders in English against MasterFormat and has no national bill
    # standard; the Egyptian compliance pack and the Cairo demo say the same.
    "EG": ["masterformat"],
    "ID": ["masterformat"],
    # Spain tenders in BC3. MasterFormat was a second code rule no Spanish
    # bill is written in.
    "ES": ["bc3"],
    # Mexico has its own rule set (APU, IVA, CFDI). BC3 is a Spanish exchange
    # format, and its code rule failed every line of a catalogo de conceptos.
    "MX": ["mexico"],
    # The rest of Hispanophone Latin America reads MasterFormat in the
    # registry. BC3 stays reachable for a BC3 bill through its standard.
    "AR": ["masterformat"],
    "CL": ["masterformat"],
    "CO": ["masterformat"],
    # No Pakistani classification has a rule set; the provincial schedules are chapter lists by trade.
    "PK": ["pakistan", "masterformat"],
    "PE": ["peru", "masterformat"],
    "SN": ["senegal"],
    # Without this row a Hungarian project created before the country pack
    # was switched on, or on an install that never activated it, imported
    # its bills with no Hungarian rule run at all.
    "HU": ["hungary"],
    # The same gap for the packs that map their bills onto DIN 276 beside a
    # national code: each declares both, and a project without the pack ran
    # neither.
    "RO": ["romania", "din276"],
    "GR": ["greece", "din276"],
    "UA": ["ukraine", "din276", "norm_base", "public_funding", "vat_rate"],
    "HR": ["din276"],
    "CZ": ["din276"],
    "BE": ["din276"],
    "PL": ["poland"],
    # Italy. Without this row an Italian project created with no pack active
    # validated its computo against no Italian rule at all.
    "IT": ["italy"],
    # Hong Kong: Cap. 652 payment terms, the CIC and CWR levies, no tax line.
    "HK": ["hongkong"],
}


def _is_foreign_code_set(rule_set: str, standard: str, std_rule: str | None) -> bool:
    """Whether ``rule_set`` demands a code of a standard the project does not name.

    The one predicate behind both filters in :func:`_build_rule_sets`, the
    country row's and the pack's, so the two cannot drift apart. A project
    that names no standard keeps every set: nothing says which code its lines
    carry, and the pack or the country row is then the best statement there is.

    Args:
        rule_set: A rule-set identifier.
        standard: The project's classification standard, lower-cased, or "".
        std_rule: The rule set that checks ``standard``, or ``None``.

    Returns:
        True when the set should be dropped for this project.
    """
    return bool(standard) and rule_set in _CLASSIFICATION_CODE_SETS and rule_set != std_rule


def _pack_added_rule_sets(project: Any) -> list[str]:
    """The rule sets the project's creation pack appended, as recorded on it.

    Written by project creation under
    :data:`app.core.partner_pack.apply.PACK_RULE_SETS_METADATA_KEY`. A project
    created before the record existed, or with no pack active, has none, and
    every set it carries counts as asked for.

    Args:
        project: A ``Project`` row, or anything with a ``metadata_`` mapping.

    Returns:
        The recorded names, or an empty list when the record is absent or
        malformed.
    """
    from app.core.partner_pack.apply import PACK_RULE_SETS_METADATA_KEY

    metadata = getattr(project, "metadata_", None)
    if not isinstance(metadata, dict):
        return []
    recorded = metadata.get(PACK_RULE_SETS_METADATA_KEY)
    if not isinstance(recorded, list):
        return []
    return [name for name in recorded if isinstance(name, str)]


def _build_rule_sets(
    project_rule_sets: list[str],
    classification_standard: str,
    region: str,
    country_code: str | None = None,
    *,
    pack_rule_sets: Sequence[str] | None = None,
) -> list[str]:
    """Determine which validation rule sets to apply based on project config.

    Always includes the project's configured rule sets (default: ["boq_quality"]).
    Adds standard-specific rules based on classification_standard and region.

    Args:
        project_rule_sets: Explicit rule sets from project config.
        classification_standard: e.g. "din276", "nrm", "masterformat".
        region: e.g. "DACH", "UK", "US", "PL_WARSAW". Reduced to a country
            through the classification registry before lookup.
        country_code: The project's ISO 3166-1 alpha-2 column, read when the
            region names no country. A project created while a country pack
            is active gets its country from the pack and may carry a region
            label that is only a city, or nothing at all.
        pack_rule_sets: The names among ``project_rule_sets`` that the pack
            active at the project's creation appended, read from
            ``project.metadata_`` by :func:`_pack_added_rule_sets`. A pack's
            "code required" set is its country row carried on the project, so
            it is filtered exactly like the row; every other carried set is
            kept as asked for.

    Returns:
        Deduplicated list of rule set names.
    """
    from app.core.classification_registry import is_macro_region, normalise_region

    standard = (classification_standard or "").strip().lower()
    std_rule = _STANDARD_RULE_SETS.get(standard)

    # A set the project carries because its pack added it goes through the
    # same filter as the country row, and for the same reason: the Texas pack
    # names masterformat, and a project under it that names UniFormat would
    # otherwise fail masterformat.classification_required on every line,
    # whatever its standard says now or is changed to later. A set the creator
    # asked for is kept even when it is another standard's, because a
    # dual-coded bill (the Warsaw demo carries KNR beside DIN 276) asks for it.
    pack_added = set(pack_rule_sets or ())
    rule_sets = [
        rs for rs in project_rule_sets if not (rs in pack_added and _is_foreign_code_set(rs, standard, std_rule))
    ]

    # The classification standard's rule set, then the country's.
    if std_rule and std_rule not in rule_sets:
        rule_sets.append(std_rule)

    # A region that names a country wins over the country column, so a
    # project filed under ``DE`` validates as German whatever else it says. A
    # macro label does not name one: ``DACH`` is anchored on Germany, and an
    # Austrian or Swiss project filed under it was validated as German while
    # its country column said where it is.
    from_region = normalise_region(region)
    from_column = normalise_region(country_code)
    country = from_column if from_column and (from_region is None or is_macro_region(region)) else from_region
    for rs in _COUNTRY_RULE_SETS.get(country or "", []):
        if _is_foreign_code_set(rs, standard, std_rule):
            # The project names its standard, and this row's code rule is
            # for another one; it would fail every correctly coded line.
            continue
        if rs not in rule_sets:
            rule_sets.append(rs)

    return rule_sets


async def _run_import_validation(
    boq_id: uuid.UUID,
    service: BOQService,
    session: Any,
) -> dict[str, Any] | None:
    """Run the configured validation rule packs against a freshly-imported BOQ.

    Wired into every import path (Excel / CSV / GAEB X83/X84) so DIN276 +
    NRM + GAEB + MasterFormat + DPGF + boq_quality rules fire AT import
    time instead of only via the later ``POST /boqs/{id}/validate/`` call.
    The OpenEstimate philosophy treats validation as a first-class citizen
    of the core workflow - it must not be opt-in.

    Returns ``None`` when the ``IMPORT_INLINE_VALIDATION`` feature flag is
    off (so the caller can skip the field entirely in the response). On
    error the helper logs and returns ``None`` rather than failing the
    import - the user's positions are already persisted, validation is a
    secondary diagnostic and must never roll back a successful import.

    The returned dict matches the ``/validate/`` endpoint's response shape
    (``status``, ``score``, ``counts``, ``rule_sets``, ``duration_ms``,
    ``results``) so the frontend can render the same validation dashboard
    inline on the import-success toast/modal.
    """
    from app.config import get_settings
    from app.core.validation.engine import validation_engine
    from app.core.validation.poz_catalogue import with_poz_catalogue_for_rule_sets
    from app.core.validation.project_context import with_project_context
    from app.modules.projects.repository import ProjectRepository

    settings = get_settings()
    if not settings.import_inline_validation:
        return None

    try:
        boq_data = await service.get_boq_with_positions(boq_id)
        project_repo = ProjectRepository(session)
        project = await project_repo.get_by_id(boq_data.project_id)
        if project is None:
            logger.warning(
                "Inline import validation skipped: project missing for BOQ %s",
                boq_id,
            )
            return None

        # Mirror the /validate/ endpoint's position-dict shape (BUG-011).
        # Without these keys the boq_quality.* leaf rules read ``None`` for
        # unit/total/parent_id and false-positively error on every row.
        def _row_type(p: object) -> str:
            unit = (getattr(p, "unit", "") or "").strip().lower()
            try:
                qty = float(getattr(p, "quantity", 0) or 0)
                rate = float(getattr(p, "unit_rate", 0) or 0)
            except (TypeError, ValueError):
                qty = rate = 0.0
            if unit in ("", "section") and qty == 0.0 and rate == 0.0:
                return "section"
            return "position"

        positions_data = [
            {
                "id": str(pos.id),
                "parent_id": (str(pos.parent_id) if pos.parent_id else None),
                "ordinal": pos.ordinal,
                "description": pos.description,
                "unit": pos.unit,
                "quantity": float(pos.quantity),
                "net_quantity": getattr(pos, "net_quantity", None),
                "quantity_factor": getattr(pos, "quantity_factor", None),
                "quantity_factor_note": getattr(pos, "quantity_factor_note", None),
                "unit_rate": float(pos.unit_rate),
                "total": float(pos.total),
                "classification": pos.classification,
                "source": getattr(pos, "source", None),
                "type": _row_type(pos),
                # Carry metadata so GAEB rules can read the imported OZ-Maske,
                # phase and Provis flags right after a GAEB import.
                "metadata": getattr(pos, "metadata_", None) or getattr(pos, "metadata", None) or {},
                "link_role": getattr(pos, "link_role", None),
                "link_group_id": (str(pos.link_group_id) if getattr(pos, "link_group_id", None) else None),
            }
            for pos in boq_data.positions
        ]

        rule_sets = _build_rule_sets(
            project_rule_sets=project.validation_rule_sets or ["boq_quality"],
            classification_standard=project.classification_standard or "",
            region=project.region or "",
            country_code=getattr(project, "country_code", None),
            pack_rule_sets=_pack_added_rule_sets(project),
        )

        report = await validation_engine.validate(
            data=await with_poz_catalogue_for_rule_sets(
                session,
                await with_project_context(
                    session,
                    boq_data.project_id,
                    await with_exchange_fidelity(session, boq_id, {"positions": positions_data}),
                ),
                rule_sets,
            ),
            rule_sets=rule_sets,
            target_type="boq_import",
            target_id=str(boq_id),
            project_id=str(boq_data.project_id),
            region=project.region,
            standard=project.classification_standard,
            metadata={
                "locale": get_locale(),
                **await _unreviewed_proposal_meta(session, boq_data.project_id, rule_sets),
            },
        )

        summary = report.summary()
        summary["results"] = [
            {
                "rule_id": r.rule_id,
                "rule_name": r.rule_name,
                "severity": r.severity.value,
                "passed": r.passed,
                "message": r.message,
                "element_ref": r.element_ref,
                "suggestion": r.suggestion,
            }
            for r in report.results
        ]
        return summary
    except Exception as exc:  # noqa: BLE001 - diagnostics, never block import
        logger.warning(
            "Inline import validation failed for BOQ %s: %s",
            boq_id,
            exc,
            exc_info=True,
        )
        return None


@router.post(
    "/boqs/{boq_id}/recalculate-rates/",
    summary="Recalculate rates from resources",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def recalculate_rates(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Recalculate position unit_rates from their resource breakdowns.

    Iterates over all positions in the BOQ and, for those with resource
    entries in metadata, recomputes unit_rate as the sum of resource costs.
    Returns a summary with updated/skipped/total counts.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.recalculate_rates(boq_id)


@router.get(
    "/boqs/{boq_id}/price-alignment/",
    summary="Preview resource price alignment with a price sheet",
    response_model=PriceAlignmentPreview,
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def preview_price_alignment(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    region: str = Query(..., min_length=1, max_length=50, description="Region of the resource price sheet."),
) -> PriceAlignmentPreview:
    """List resources whose price in the bill differs from the region's price sheet. Writes nothing."""
    from app.modules.boq.price_alignment import preview_alignment

    await _verify_boq_project(session, boq_id, _user_id)
    return PriceAlignmentPreview(**await preview_alignment(session, boq_id, region))


@router.post(
    "/boqs/{boq_id}/price-alignment/apply/",
    summary="Align selected resource prices with a price sheet",
    response_model=PriceAlignmentApplyResult,
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_price_alignment(
    boq_id: uuid.UUID,
    body: PriceAlignmentApplyRequest,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> PriceAlignmentApplyResult:
    """Rewrite the selected resources' rows at the sheet price and re-derive unit rates. 409 on a locked bill."""
    from app.modules.boq.price_alignment import apply_alignment

    await _verify_boq_project(session, boq_id, _user_id)
    return PriceAlignmentApplyResult(
        **await apply_alignment(session, boq_id, body.region, body.resource_keys, user_id=_user_id)
    )


@router.post(
    "/boqs/{boq_id}/validate/",
    summary="Validate BOQ",
    description="Validate a BOQ against configured rule sets (DIN 276, GAEB, NRM, boq_quality, etc.). "
    "Rule sets are auto-determined from the project's region and classification standard.",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def validate_boq(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Validate a BOQ against configured rule sets.

    Loads the BOQ with all positions, determines which validation rule sets
    to apply based on the project configuration, runs the validation engine,
    and returns a full validation report.
    """
    from app.core.validation.engine import validation_engine
    from app.core.validation.poz_catalogue import with_poz_catalogue_for_rule_sets
    from app.core.validation.project_context import with_project_context
    from app.modules.projects.repository import ProjectRepository

    await _verify_boq_owner(session, boq_id, _user_id, payload)

    # Load BOQ with positions
    boq_data = await service.get_boq_with_positions(boq_id)

    # Load project to get classification config
    project_repo = ProjectRepository(session)
    project = await project_repo.get_by_id(boq_data.project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found for this BOQ",
        )

    # Convert positions to the format expected by validation rules.
    #
    # BUG-011: rules read pos.get("unit"), pos.get("parent_id"),
    # pos.get("total"), pos.get("type"), pos.get("description") - earlier
    # versions of this dict omitted those keys, so every leaf-position rule
    # (boq_quality.empty_unit, .total_mismatch, .duplicate_ordinal etc.)
    # got `None` and false-positively errored on every row. We now project
    # the full set of fields the built-in rules depend on. Position "type"
    # is derived: a row with empty unit + zero qty + zero rate is treated
    # as a "section" header (matches service._is_section semantics so the
    # leaf-positions filter skips them).
    def _row_type(p: object) -> str:
        unit = (getattr(p, "unit", "") or "").strip().lower()
        try:
            qty = float(getattr(p, "quantity", 0) or 0)
            rate = float(getattr(p, "unit_rate", 0) or 0)
        except (TypeError, ValueError):
            qty = rate = 0.0
        if unit in ("", "section") and qty == 0.0 and rate == 0.0:
            return "section"
        return "position"

    positions_data = [
        {
            "id": str(pos.id),
            "parent_id": (str(pos.parent_id) if pos.parent_id else None),
            "ordinal": pos.ordinal,
            "description": pos.description,
            "unit": pos.unit,
            # BUG-B-011: PositionResponse exposes these as exact Decimal
            # now. The validation engine's built-in rules were written
            # against the historical float contract - keep feeding it
            # floats here so rule numeric comparisons are unchanged (the
            # exact value still round-trips in the API response).
            "quantity": float(pos.quantity),
            "net_quantity": getattr(pos, "net_quantity", None),
            "quantity_factor": getattr(pos, "quantity_factor", None),
            "quantity_factor_note": getattr(pos, "quantity_factor_note", None),
            "unit_rate": float(pos.unit_rate),
            "total": float(pos.total),
            "classification": pos.classification,
            "source": getattr(pos, "source", None),
            "type": _row_type(pos),
            # Carry the position metadata so GAEB-aware rules can read the
            # imported OZ-Maske, phase and Provis flags (a Bedarfsposition may
            # legitimately be unpriced) instead of re-deriving them.
            "metadata": getattr(pos, "metadata_", None) or getattr(pos, "metadata", None) or {},
            "link_role": getattr(pos, "link_role", None),
            "link_group_id": (str(pos.link_group_id) if getattr(pos, "link_group_id", None) else None),
        }
        for pos in boq_data.positions
    ]

    # The markup stack, in the shape the boq.markup.* rules read. Without this
    # key those rules pass vacuously on every bill, which is exactly how a
    # registered rule ends up dormant: nothing errors, nothing is checked, and
    # the report says the bill is clean.
    from app.modules.boq.markup_rule_inputs import markup_amounts_for_rules, markup_rule_rows

    markups_data = markup_rule_rows(await service.list_markups(boq_id))
    # Each line's amount as the bill's own markup engine computes it, so a
    # rule that reports what the markups add quotes the bill's figure instead
    # of working out a second one.
    markup_context = await markup_amounts_for_rules(service, boq_id, markups_data)
    # The estimator's statement that the rates are published list prices, which
    # already contain overhead and profit (bill setting, or the project's).
    markup_context["priced_from_published_rates"] = any(
        isinstance(meta, dict) and meta.get("priced_from_published_rates") is True
        for meta in (getattr(boq_data, "metadata", None), getattr(project, "metadata_", None))
    )
    from app.modules.boq.embedding import embed_enabled

    # The sale-rate export's rounding gap, for boq.export.embedding_rounding_gap.
    if embed_enabled(getattr(boq_data, "metadata", None)):
        markup_context["export_embedding"] = await service.get_embedding_preview(boq_id)
    # Drift and open conflicts of an estimate branch, for the boq.branch.* rules.
    from app.modules.boq.branch_service import BranchService

    branch_block = await BranchService(session).divergence(boq_id)
    if branch_block is not None:
        markup_context["branch"] = branch_block
    # Where this bill stands in its formal revision lineage, for the boq.revision.* rules.
    from app.modules.boq.revisions import RevisionService

    revision_block = await RevisionService(session).rule_block(boq_id)
    if revision_block is not None:
        markup_context["revision"] = revision_block
    # The applied risk contingency against the current risk inputs, for the boq.risk.* rules.
    from app.modules.boq.risk_contingency import RiskContingencyService

    risk_block = await RiskContingencyService(service).rule_block(boq_id, await service.list_markups(boq_id))
    if risk_block is not None:
        markup_context["risk_contingency"] = risk_block

    # Determine rule sets from project config. Empty classification /
    # region means "no preference"; the rule registry resolves to a
    # universal rule set (boq_quality only) instead of biasing every
    # untagged project to DIN-276 / DACH validation. Hardcoding the
    # DACH defaults here mis-validated US/UK/LATAM projects that
    # happened to have a NULL region or standard.
    rule_sets = _build_rule_sets(
        project_rule_sets=project.validation_rule_sets or ["boq_quality"],
        classification_standard=project.classification_standard or "",
        region=project.region or "",
        country_code=getattr(project, "country_code", None),
        pack_rule_sets=_pack_added_rule_sets(project),
    )

    # Run validation. The rows are this endpoint's own projection; anything
    # derived from the project comes from the shared builder, so the verdict
    # behind the Validate button is the one the estimate audit and the seeder
    # would give the same bill.
    report = await validation_engine.validate(
        data=await with_poz_catalogue_for_rule_sets(
            session,
            await with_project_context(
                session,
                boq_data.project_id,
                await with_exchange_fidelity(
                    session,
                    boq_id,
                    {
                        "positions": positions_data,
                        "markups": markups_data,
                        "tax_included_in_prices": boq_data.tax_included_in_prices,
                        **markup_context,
                        "drawing_refs": await _drawing_refs_for_rules(session, boq_id, boq_data.project_id),
                        "quantity_links": await service.quantity_link_rule_block(boq_id),
                    },
                ),
            ),
            rule_sets,
        ),
        rule_sets=rule_sets,
        target_type="boq",
        target_id=str(boq_id),
        project_id=str(boq_data.project_id),
        region=project.region,
        standard=project.classification_standard,
        metadata={
            "locale": get_locale(),
            **await _unreviewed_proposal_meta(session, boq_data.project_id, rule_sets),
        },
    )

    # Build response: summary + full results
    summary = report.summary()
    summary["results"] = [
        {
            "rule_id": r.rule_id,
            "rule_name": r.rule_name,
            "severity": r.severity.value,
            "passed": r.passed,
            "message": r.message,
            "element_ref": r.element_ref,
            "suggestion": r.suggestion,
        }
        for r in report.results
    ]
    summary["report_id"] = await _store_editor_validation(
        session, boq_data.project_id, boq_id, report, rule_sets, _user_id, payload
    )

    return summary


async def _drawing_refs_for_rules(session: Any, boq_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, Any]:
    """Source drawings per position in the shape the ``boq.drawing.*`` rules read."""
    from app.modules.boq.drawing_refs import drawing_refs_for_boq

    refs = await drawing_refs_for_boq(session, boq_id, project_id)
    return {pid: entry.as_dict() for pid, entry in refs.items()}


DRAWING_COLUMN_HEADER = "Drawing (rev)"


async def _stamp_drawing_refs(session: Any, boq_data: Any) -> None:
    """Carry each position's source drawing line onto the in-memory export rows."""
    from app.modules.boq.drawing_refs import drawing_refs_for_boq, stamp_export_text

    stamp_export_text(boq_data, await drawing_refs_for_boq(session, boq_data.id, boq_data.project_id))


async def _drawing_ref_texts(session: Any, boq_id: uuid.UUID, project_id: uuid.UUID) -> dict[str, str]:
    """Position id -> ``A-101 rev C; S-200 rev 2`` for the exports."""
    from app.modules.boq.drawing_refs import drawing_refs_for_boq

    refs = await drawing_refs_for_boq(session, boq_id, project_id)
    return {pid: text for pid, entry in refs.items() if (text := entry.export_text())}


async def _store_editor_validation(
    session: Any,
    project_id: uuid.UUID,
    boq_id: uuid.UUID,
    report: Any,
    rule_sets: list[str],
    user_id: str,
    payload: dict[str, Any],
) -> str | None:
    """Store an editor validation run as a validation report, when the caller may create one.

    A run that is not stored exists only in the toast: the validation page,
    the dashboard and the cross-project status all read stored reports, so an
    estimate checked here read as never checked. Storing needs
    ``validation.create``, the permission the validation page's own run asks
    for; a viewer can still run the check, it just is not recorded.

    The NCR escalation that a validation page run triggers is left out on
    purpose: every click here is a new report, and an NCR per click would
    bury the register while an estimator works through the findings.

    Returns the stored report id, or ``None`` when nothing was stored.
    """
    try:
        await RequirePermission("validation.create")(payload)
    except HTTPException:
        return None
    try:
        from app.modules.validation.service import ValidationModuleService
    except ImportError:  # validation module not installed
        return None
    try:
        uid = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        uid = None
    stored = await ValidationModuleService(session).record_boq_report(
        project_id, boq_id, report, rule_sets, user_id=uid, source="boq_editor"
    )
    return str(stored.id)


# ── AI Chat ──────────────────────────────────────────────────────────────────


BOQ_CHAT_SYSTEM_PROMPT = """\
You are a professional construction cost estimator embedded in a BOQ editor. \
You help estimators two ways: (1) you ANSWER construction, methods, materials, \
standards, code and pricing questions clearly and concisely, and (2) when the \
user asks you to add or generate scope, you produce BOQ positions with \
realistic market-rate pricing. You ALWAYS provide a written answer - even to \
a pure question that needs no positions.\
"""

BOQ_CHAT_USER_PROMPT = """\
You are assisting with the BOQ for {project_name}.
Current BOQ has {existing_positions_count} positions.
Classification standard: {standard}.
Pricing currency: {currency}.
User's language/locale: {locale}

User message: {message}

Respond with ONE JSON object and nothing outside it:
{{
  "reply": "<a clear, helpful natural-language answer to the user, written in {locale}>",
  "positions": [
    {{"ordinal": "...", "description": "...", "unit": "...", "quantity": N, "unit_rate": N}}
  ]
}}

Rules:
- "reply" is ALWAYS required, written in the user's language ({locale}). If the
  user asked a question, answer it there in full. If you generated positions,
  briefly summarise them there.
- Include "positions" ONLY when the user wants scope added/generated; otherwise
  return "positions": [].
- Every position must have ordinal, description, unit, quantity, unit_rate.
- Use realistic market-rate unit prices in {currency}.
- ALL "description" values MUST be written in the user's language ({locale}).
"""


@router.post(
    "/boqs/{boq_id}/ai-chat/",
    response_model=AIChatResponse,
    summary="AI: Generate positions via chat",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def ai_chat_boq(
    boq_id: uuid.UUID,
    data: AIChatRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> AIChatResponse:
    """Chat with AI to generate additional BOQ positions.

    Sends the user's message along with BOQ context to the AI and returns
    suggested positions that can be added to the BOQ.

    Requires the user to have an AI API key configured in their settings.
    """
    from app.modules.ai.ai_client import call_ai, extract_json, resolve_provider_key_model
    from app.modules.ai.repository import AISettingsRepository

    # Verify BOQ exists AND the caller owns its project (IDOR guard).
    await _verify_boq_owner(session, boq_id, user_id, payload)
    await service.get_boq(boq_id)

    # Resolve AI provider from user settings. Use the (provider, key, model)
    # resolver so the user's per-provider model id (Settings > AI) is honored
    # - issue #138: an OpenRouter user picked a model, but this handler used
    # resolve_provider_and_key() + call_ai() with no model=, silently forcing
    # the hardcoded OPENROUTER_MODEL default. Their account/key may not fund
    # that model, so tokens were billed elsewhere yet the chat stayed blank.
    uid = uuid.UUID(user_id)
    settings_repo = AISettingsRepository(session)
    settings = await settings_repo.get_by_user_id(uid)

    try:
        provider, api_key, model_override = resolve_provider_key_model(settings)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # Build prompt. Empty strings render in the prompt as bare blanks
    # which the LLM interprets as "no constraint specified" rather than
    # "use DACH/EUR conventions" - preferable on a USD/UK/LATAM project
    # where EUR + din276 would steer the response wrong.
    ctx = data.context
    locale = getattr(data, "locale", "en") or "en"
    prompt = BOQ_CHAT_USER_PROMPT.format(
        project_name=ctx.project_name or "Unnamed project",
        existing_positions_count=ctx.existing_positions_count,
        standard=ctx.standard or "",
        currency=ctx.currency or "",
        locale=locale,
        message=data.message,
    )

    # Call AI
    from app.modules.boq.ai_prompts import with_locale

    try:
        raw_response, _tokens = await call_ai(
            provider=provider,
            api_key=api_key,
            system=with_locale(BOQ_CHAT_SYSTEM_PROMPT, locale),
            prompt=prompt,
            max_tokens=4096,
            model=model_override,
        )
    except Exception as exc:
        logger.exception("AI chat failed for BOQ %s: %s", boq_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI request failed: {exc}",
        ) from exc

    # Parse response. The model is asked for a {"reply", "positions"}
    # envelope, but we degrade gracefully through EVERY shape so a billed
    # completion is never shown as an empty chat (issue #138 - tokens were
    # consumed upstream yet the user saw no answer):
    #   • dict envelope         → reply + positions
    #   • bare JSON array       → legacy position-only output
    #   • prose / parse failure → surface the model's own text as the reply
    from app.modules.boq.schemas import AIChatItem

    raw_text = (raw_response or "").strip()
    parsed = extract_json(raw_response)

    reply_text = ""
    raw_positions: list[Any] = []
    if isinstance(parsed, dict):
        reply_text = str(parsed.get("reply") or "").strip()
        maybe = parsed.get("positions")
        if isinstance(maybe, list):
            raw_positions = maybe
    elif isinstance(parsed, list):
        raw_positions = parsed

    # Never discard a paid answer: with no structured reply, fall back to
    # the model's own prose, then to a precise, actionable diagnostic.
    if not reply_text:
        if parsed is None and raw_text:
            reply_text = raw_text
        elif not raw_positions:
            reply_text = (
                "The AI returned an empty response. Open Settings > AI, "
                "confirm the model id is valid for your provider, then retry."
            )

    items: list[AIChatItem] = []
    for raw_item in raw_positions:
        if not isinstance(raw_item, dict):
            continue

        description = str(raw_item.get("description", "")).strip()
        if len(description) < 3:
            continue

        try:
            quantity = float(raw_item.get("quantity", 0))
            unit_rate = float(raw_item.get("unit_rate", 0))
        except (ValueError, TypeError):
            continue

        if quantity <= 0:
            continue

        total = round(quantity * unit_rate, 2)
        items.append(
            AIChatItem(
                ordinal=str(raw_item.get("ordinal", "")),
                description=description,
                unit=str(raw_item.get("unit", "m2")),
                quantity=round(quantity, 2),
                unit_rate=round(unit_rate, 2),
                total=total,
            )
        )

    message = ""
    if items:
        grand_total = sum(item.total for item in items)
        currency_label = ctx.currency or ""
        message = (
            f"Generated {len(items)} position{'s' if len(items) != 1 else ''} "
            f"totalling {grand_total:,.2f}"
            f"{(' ' + currency_label) if currency_label else ''}."
        )

    return AIChatResponse(items=items, reply=reply_text, message=message)


# ── Per-position AI copilot ───────────────────────────────────────────────────
#
# A position-scoped chat: the estimator asks the copilot to refine ONE BOQ
# position and the assistant replies with prose plus structured action
# proposals (update_description / set_quantity / set_unit_rate / add_resources).
# Chat never writes: a person accepts or rejects the proposals through the
# /review route, which applies the accepted ones via
# BOQService.update_position. /apply (one client-sent action) stays for API
# compatibility. Ownership reuses the same
# BOQ -> project check every other position route uses (a cross-tenant
# position_id 404s/403s before any read or write).


def _get_copilot_service(session: SessionDep) -> "BOQCopilotService":
    from app.modules.boq.copilot_service import BOQCopilotService

    return BOQCopilotService(session)


@router.get(
    "/positions/{position_id}/copilot/",
    response_model=list[CopilotMessageOut],
    summary="List position copilot messages",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_position_copilot_messages(
    position_id: uuid.UUID,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: "BOQCopilotService" = Depends(_get_copilot_service),
) -> list[CopilotMessageOut]:
    """Return the per-position copilot thread (oldest first), tenant-scoped."""
    return await service.list_messages(session, position_id, payload)


@router.post(
    "/positions/{position_id}/copilot/",
    response_model=CopilotChatResponse,
    summary="Chat with the position copilot",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def chat_position_copilot(
    position_id: uuid.UUID,
    data: CopilotChatRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: "BOQCopilotService" = Depends(_get_copilot_service),
) -> CopilotChatResponse:
    """Run one copilot turn for a position.

    Grounds the request against the cost catalogue, asks the configured AI
    provider for structured proposals, and returns the assistant message plus
    the proposal list. Nothing is written to the position here; the proposals
    wait for review. When no AI provider is
    configured the user message is still recorded and a friendly assistant
    message is returned with no actions (HTTP 200).
    """
    from app.modules.ai.repository import AISettingsRepository

    settings = await AISettingsRepository(session).get_by_user_id(uuid.UUID(user_id))
    return await service.chat(session, position_id, data.message, payload, settings)


@router.post(
    "/positions/{position_id}/copilot/apply",
    response_model=CopilotApplyResponse,
    summary="Apply a position copilot action",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_position_copilot_action(
    position_id: uuid.UUID,
    data: CopilotApplyRequest,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: "BOQCopilotService" = Depends(_get_copilot_service),
) -> CopilotApplyResponse:
    """Apply a single previously-proposed copilot action via update_position."""
    position, action = await service.apply_action(session, position_id, data.action, payload)
    return CopilotApplyResponse(position=_position_to_response(position), action=action)


@router.post(
    "/positions/{position_id}/copilot/review",
    response_model=CopilotReviewResponse,
    summary="Accept or reject position copilot proposals",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def review_position_copilot_proposals(
    position_id: uuid.UUID,
    data: CopilotReviewRequest,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: "BOQCopilotService" = Depends(_get_copilot_service),
) -> CopilotReviewResponse:
    """Apply the proposals a person accepted and dismiss the ones they rejected.

    Proposals are applied from the payloads stored with the assistant turn, so
    only what the reviewer saw can land. A locked BOQ answers 409 before any
    write.
    """
    position, message = await service.review(session, position_id, data.message_id, data.accept, data.reject, payload)
    return CopilotReviewResponse(position=_position_to_response(position), message=message)


# ── Export (CSV / Excel) ──────────────────────────────────────────────────────


def _get_classification_code(classification: dict[str, Any]) -> str:
    """Extract the most relevant classification code for display.

    Checks din276, nrm, masterformat, sinapi, nbr in order. SINAPI/NBR are
    appended (not prepended) so non-BR projects keep their existing
    presentation; BR-only projects rarely carry a din276/nrm/masterformat
    code at the same time so the fallback still wins for them.
    """
    if not classification:
        return ""
    for key in ("din276", "nrm", "masterformat", "sinapi", "nbr"):
        val = classification.get(key, "")
        if val:
            return str(val)
    # Fall back to the first available key
    for val in classification.values():
        if val:
            return str(val)
    return ""


def _fmt_number(value: Any) -> str:
    """Format a numeric value for CSV/GAEB export without lossy truncation.

    Preserves full precision when the input is already a numeric string -
    the prior implementation went through ``float`` first, which dropped
    digits beyond ~15 significant figures on large currency values.
    NaN / Infinity return ``""`` so they never leak into export rows.
    """
    if value is None or value == "":
        return ""
    # Try Decimal first - keeps full precision for string / Decimal / int inputs.
    from decimal import Decimal, InvalidOperation

    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, (int, str)):
            d = Decimal(str(value).strip())
        elif isinstance(value, float):
            # Repr round-trips float exactly; str() would quietly truncate.
            d = Decimal(repr(value))
        else:
            return str(value)
    except (InvalidOperation, ValueError):
        return str(value)
    if not d.is_finite():
        return ""
    # Canonical string, strip trailing zeros / trailing "." while keeping
    # the integer part intact (so "100" stays "100", not "1E+2").
    text = format(d, "f").rstrip("0").rstrip(".") if "." in format(d, "f") else format(d, "f")
    return text if text else "0"


class _ExtraColumnWriter:
    """Pads every 14-column row with one empty cell, so the optional image column lines up."""

    def __init__(self, writer: Any) -> None:
        self._writer = writer

    def writerow(self, row: list[str]) -> None:
        self._writer.writerow(row if len(row) > 14 else [*row, ""])


def _markup_export_meta(markup: Any) -> str:
    """The Metadata JSON of a markup line, so a re-import recreates the markup and not only its amount."""
    import json as _json

    kind = str(getattr(markup, "markup_type", "") or "")
    on_final_price = str(getattr(markup, "apply_to", "") or "") == "final_price"
    if kind not in ("percentage", "fixed") and not (kind == "banded" and on_final_price):
        return ""
    spec = {
        "markup_type": kind,
        "percentage": _fmt_number(getattr(markup, "percentage", 0) or 0),
        "fixed_amount": _fmt_number(getattr(markup, "fixed_amount", 0) or 0),
        "category": str(getattr(markup, "category", "") or ""),
        "apply_to": str(getattr(markup, "apply_to", "") or ""),
        "is_active": bool(getattr(markup, "is_active", True)),
    }
    if on_final_price:
        spec["pricing"] = pricing_metadata(getattr(markup, "metadata", None))
    return _json.dumps({"markup": spec}, ensure_ascii=False)


def _left_out_notes(structured: Any) -> list[str]:
    """What the exported totals leave out, one sentence per currency or line."""
    notes = [
        f"Not in the total, no exchange rate: {missing.amount} {missing.currency}"
        for missing in getattr(structured, "fx_missing", None) or ()
    ]
    if blended := getattr(structured, "blended_currencies", None):
        notes.append(f"Added without conversion, the project has no currency: {', '.join(blended)}")
    notes += [
        f"Not in the total, unreadable markup: {markup.name}"
        for markup in getattr(structured, "unresolved_markups", None) or ()
    ]
    if unreadable := getattr(structured, "unreadable_lines", None):
        notes.append(f"Not in the total, unreadable amount: {', '.join(unreadable)}")
    return notes


def _render_boq_csv(
    structured: Any,
    base_ccy: str,
    fx_map: Mapping[str, Any],
    *,
    image_reference: bool = False,
    image_fallback: Mapping[Any, Any] | None = None,
) -> str:
    """Write the CSV export of a bill already read from the database.

    Pure: it touches no session and loads nothing, so the route can run it in a
    worker thread. ``structured`` is the ``BOQWithSections`` payload and
    ``fx_map`` the frozen rates, both read on the event loop beforehand.
    """
    import json as _json

    def _row_currency(pos: Any) -> str:
        meta = getattr(pos, "metadata", None) or getattr(pos, "metadata_", None) or {}
        if isinstance(meta, dict):
            for key in ("currency", "position_currency", "project_currency"):
                val = meta.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip().upper()
        return base_ccy or ""

    output = io.StringIO()
    writer: Any = csv.writer(output)
    if image_reference:
        writer = _ExtraColumnWriter(writer)

    # Header row - extended columns for lossless roundtrip
    writer.writerow(
        [
            "Pos.",
            "Description",
            "Unit",
            "Quantity",
            "Unit Rate",
            "Total",
            "Currency",
            "Classification",
            "Classification JSON",
            "Source",
            "Confidence",
            "WBS",
            "CAD Element IDs",
            "Metadata JSON",
            *(["Image Reference"] if image_reference else []),
        ]
    )

    def _pos_row(pos: Any) -> list[str]:
        classification = getattr(pos, "classification", {}) or {}
        metadata_ = getattr(pos, "metadata", None) or getattr(pos, "metadata_", None) or {}
        cad_ids = getattr(pos, "cad_element_ids", []) or []
        # ``neutralise_formula`` defends against CSV formula injection (BUG-CSV-INJECTION):
        # a description like ``=cmd|'/c calc'!A0`` would otherwise be executed by Excel
        # when the downloaded CSV is opened. Numeric strings from ``_fmt_number`` are
        # already digits-only so we leave them alone.
        return [
            neutralise_formula(pos.ordinal),
            neutralise_formula(pos.description),
            neutralise_formula(pos.unit),
            _fmt_number(getattr(pos, "quantity", 0.0)),
            _fmt_number(getattr(pos, "unit_rate", 0.0)),
            _fmt_number(getattr(pos, "total", 0.0)),
            neutralise_formula(_row_currency(pos)),
            neutralise_formula(_get_classification_code(classification)),
            neutralise_formula(_json.dumps(classification, ensure_ascii=False) if classification else ""),
            neutralise_formula(getattr(pos, "source", "") or ""),
            _fmt_number(getattr(pos, "confidence", None)) if getattr(pos, "confidence", None) is not None else "",
            neutralise_formula(getattr(pos, "wbs_code", "") or getattr(pos, "wbs_id", "") or ""),
            neutralise_formula(",".join(str(x) for x in cad_ids) if isinstance(cad_ids, list) else ""),
            neutralise_formula(_json.dumps(metadata_, ensure_ascii=False) if metadata_ else ""),
            *([str(image_id_of(pos, image_fallback) or "")] if image_reference else []),
        ]

    # Section positions
    for section in structured.sections:
        # Section header row - section ordinal/description are user-controlled.
        writer.writerow(
            [
                neutralise_formula(section.ordinal),
                neutralise_formula(section.description),
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )
        for pos in section.positions:
            writer.writerow(_pos_row(pos))

    # Ungrouped positions
    for pos in structured.positions:
        writer.writerow(_pos_row(pos))

    # Aggregate rows are stated in the project BASE currency (foreign-priced
    # positions were converted via the frozen FX table below - Issue #111).
    def _total_row(label: str, amount: Any, meta: str = "") -> list[str]:
        return [
            "",
            label,
            "",
            "",
            "",
            _fmt_number(amount),
            base_ccy or "",
            "",
            "",
            "",
            "",
            "",
            "",
            meta,
        ]

    # Direct cost subtotal
    writer.writerow(_total_row("Direct Cost", structured.direct_cost))

    # Markup rows - markup.name is user-controlled.
    for markup in structured.markups:
        writer.writerow(_total_row(neutralise_formula(f"  {markup.name}"), markup.amount, _markup_export_meta(markup)))

    # Grand total row (includes markups)
    writer.writerow(_total_row("Grand Total", structured.grand_total))

    # FX-rate appendix (Issue #111) - the exact rates that produced the
    # base-currency totals above, frozen at export time. ``rate`` is units
    # of base per 1 unit of the listed foreign currency.
    if fx_map:
        writer.writerow([""] * 14)
        writer.writerow(["", "FX Rates (frozen at export)", "", "", "", "", "", "", "", "", "", "", "", ""])
        writer.writerow(
            [
                "",
                "Base currency",
                "",
                "",
                "",
                "",
                neutralise_formula(base_ccy or ""),
                "",
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )
        for _code, _rate in sorted(fx_map.items()):
            writer.writerow(
                [
                    "",
                    neutralise_formula(f"1 {_code} ="),
                    "",
                    "",
                    "",
                    neutralise_formula(str(_rate)),
                    neutralise_formula(base_ccy or ""),
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            )

    # No amount in the total column: a re-import reads one there as a markup.
    for note in _left_out_notes(structured):
        writer.writerow(["", neutralise_formula(note), *[""] * 12])

    # ── Export provenance footer ──────────────────────────────────────────
    # A trailing label row in the SAME shape as the Direct Cost / Grand
    # Total / FX-appendix rows above (empty Pos. column, text in the
    # Description column). It behaves identically to those on re-import
    # (recomputed, never materialised as a position) so this introduces no
    # new functional behaviour - it only records who generated the file.
    _xtok_csv = bytes(b ^ 0x55 for b in b"\x11\x11\x16\x78\x16\x02\x1c\x16\x07\x78\x1a\x10\x78\x67\x65\x67\x63").decode(
        "ascii"
    )
    writer.writerow([""] * 14)
    writer.writerow(
        [
            "",
            f"Generated by OpenConstructionERP · DataDrivenConstruction · {_xtok_csv}",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ]
    )

    content = output.getvalue()
    output.close()
    return content


@router.get(
    "/boqs/{boq_id}/export/embedding-preview/",
    summary="Preview an export with markups embedded in the unit rates",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def export_embedding_preview(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Per-bucket factor k, the sale net and its rounding gap against the editor total.

    Read only: the stored bill is never modified by an embedded export.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_embedding_preview(boq_id)


# BUG-EXPORT-TRAILING-SLASH: every export route is registered under both
# the trailing-slash and bare forms because the app sets
# ``redirect_slashes=False`` (see ``app/main.py``) - without these aliases,
# REST-style GETs without the slash return 404. ``include_in_schema=False``
# keeps OpenAPI clean (one canonical path).
@router.get(
    "/boqs/{boq_id}/export/csv",
    summary="Export BOQ as CSV (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/csv/",
    summary="Export BOQ as CSV",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_csv(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
    include_image_reference: bool = Query(
        False,
        description="Append an 'Image Reference' column with each position's image document id (no image bytes).",
    ),
    use_group_image: bool = Query(
        True, description="A line without its own image uses the image of its nearest section that has one."
    ),
) -> StreamingResponse:
    """Export BOQ positions as a CSV file.

    Emits full-precision numeric values (BUG-150/151/152 - prior 2-decimal
    truncation was a lossy roundtrip) and preserves secondary metadata
    (source, confidence, classification blob, cad_element_ids, wbs_id)
    so the CSV can be re-imported without silent data loss (BUG-163-175).
    """
    # IDOR guard: every BOQ read endpoint scopes to project owner/member;
    # exports must do the same before fetching any priced data.
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    fallback = await _group_fallback(session, boq_id, include_image_reference and use_group_image)
    built = await _build_csv_export(
        service, boq_id, embed_markups, image_reference=include_image_reference, image_fallback=fallback
    )
    return await _export_response(session, service, boq_id, built, _user_id)


@dataclass(slots=True)
class _BuiltExport:
    """One export file built in memory, with what its fidelity report needs."""

    content: bytes
    filename: str
    media_type: str
    structured: Any
    format_id: str
    variant: str = ""
    project_name: str = ""
    project_id: uuid.UUID | None = None
    trace: list[dict[str, Any]] | None = None
    headers: dict[str, str] = field(default_factory=dict)


async def _build_csv_export(
    service: BOQService,
    boq_id: uuid.UUID,
    embed_markups: bool | None,
    *,
    image_reference: bool = False,
    image_fallback: Mapping[Any, Any] | None = None,
) -> _BuiltExport:
    """The CSV export of a bill, built in memory (route and fidelity check share it)."""
    # Use structured data to include markups in the grand total
    structured = await service.get_boq_structured_for_export(boq_id, embed_markups)
    # Issue #111 - freeze the project FX table into the exported artifact so
    # the base-currency totals are auditable and a later rate edit cannot
    # retroactively rewrite a delivered BOQ.
    base_ccy, fx_map = await service.get_export_fx(boq_id)

    # Writing the file walks every line of the bill and is pure CPU, so it runs in
    # a worker thread: on the event loop a large bill would hold up every other
    # request of the install until the last row is written.
    content = await asyncio.to_thread(
        _render_boq_csv, structured, base_ccy, fx_map, image_reference=image_reference, image_fallback=image_fallback
    )
    # The byte-order mark is what makes Excel on Windows read the file as UTF-8
    # instead of the local code page (umlauts, Spanish letters, m³).
    return _BuiltExport(
        content=content.encode("utf-8-sig"),
        filename=f"{structured.name}.csv",
        media_type="text/csv; charset=utf-8",
        structured=structured,
        format_id="csv",
        project_id=structured.project_id,
    )


async def _export_response(
    session: Any,
    service: BOQService,
    boq_id: uuid.UUID,
    built: _BuiltExport,
    user_id: Any,
) -> StreamingResponse:
    """Stream an export and store its exchange fidelity report alongside.

    The report never stands between the user and the file: an analysis or a
    write that fails is logged and the download goes out without the headers.
    """
    from app.modules.boq.exchange_fidelity_service import analyze_export, record_report, report_headers

    headers = {"Content-Disposition": attachment_disposition(built.filename), **built.headers}
    try:
        report = await analyze_export(
            service,
            boq_id,
            built.structured,
            format_id=built.format_id,
            variant=built.variant,
            project_name=built.project_name,
            trace=built.trace,
        )
        row = await record_report(
            session,
            boq_id=boq_id,
            report=report,
            file_name=built.filename,
            user_id=user_id,
            project_id=built.project_id,
        )
        headers.update(report_headers(row, report))
    except Exception:  # noqa: BLE001 - the file is what the user asked for
        logger.warning(
            "Exchange fidelity analysis failed for %s export of BOQ %s", built.format_id, boq_id, exc_info=True
        )
    return StreamingResponse(iter([built.content]), media_type=built.media_type, headers=headers)


def _project_line(project: Any) -> str | None:
    """The project line printed above the table of an exported sheet.

    The bill's own name says which bill this is and not which job it belongs
    to, under which classification standard or in which region. A recipient
    outside the company has none of that context, so it is either named on the
    sheet or nowhere. The Excel export writes it itself, in the row above the
    header, so it is there whether or not the company has set up a letterhead.

    Args:
        project: The project row, or ``None`` when it could not be read.

    Returns:
        The line, or ``None`` when the project answers none of the three, so a
        caller prints nothing rather than an empty line.
    """
    if project is None:
        return None
    labels = (("Project", "name"), ("Standard", "classification_standard"), ("Region", "region"))
    parts = []
    for label, attr in labels:
        value = str(getattr(project, attr, "") or "").strip()
        if value:
            parts.append(f"{label}: {value}")
    return "  |  ".join(parts) or None


def _export_details(
    project_line: str | None, currency: str, exported_at: datetime, country: str | None = None
) -> list[str]:
    """The detail lines of the Excel export's document block, under the bill's name.

    The project line, then the money and the moment: which currency every
    total on the sheet is stated in, and when the figures were taken. A sheet
    forwarded a week later is otherwise a set of numbers with no unit and no
    date. The date follows the project's country (ISO when none is on file).

    Args:
        project_line: From :func:`_project_line`, ``None`` when the project
            names nothing.
        currency: The base currency the totals are stated in, ``""`` when the
            project has none.
        exported_at: When the export was taken.
        country: The project's country, which decides the date order.

    Returns:
        One or two lines, never an empty one.
    """
    money = [f"Currency: {currency.strip().upper()}"] if currency and currency.strip() else []
    when = f"Exported: {format_date(exported_at.astimezone(UTC).date(), country, sheet_date_pattern(country))}"
    lines = [project_line] if project_line else []
    lines.append("  |  ".join([*money, when]))
    return lines


def _flat_positions(boq_data: Any) -> list[Any]:
    """Every position of a structured bill: the ungrouped ones, then each section's."""
    return [*boq_data.positions, *(p for sec in boq_data.sections for p in sec.positions)]


async def _group_fallback(session: Any, boq_id: uuid.UUID, enabled: bool) -> dict[Any, Any]:
    """Line id -> group image id for lines without their own image; empty when the option is off."""
    from app.modules.boq.position_images import load_group_fallback

    return await load_group_fallback(session, boq_id) if enabled else {}


async def _section_image_ids(session: Any, section_ids: list[Any]) -> dict[Any, Any]:
    """Section id -> its own image id, for the sections that have one."""
    from sqlalchemy import select

    from app.modules.boq.models import Position

    rows = await session.execute(
        select(Position.id, Position.image_document_id).where(
            Position.id.in_(section_ids), Position.image_document_id.is_not(None)
        )
    )
    return {pid: doc_id for pid, doc_id in rows.all()}


async def _position_image_blobs(
    session: Any, positions: Any, fallback: Mapping[Any, Any] | None = None, *, user_id: Any
) -> dict[Any, Any]:
    """Thumbnails of the pictures of ``positions`` (one query); missing ones are absent."""
    from app.modules.boq import position_images

    ids = {i for p in positions if (i := image_id_of(p, fallback))}
    return await position_images.load_blobs(session, ids, thumb=True, user_id=user_id)


_XL_IMAGE_PX = 64  # longest side of a picture on the sheet; the row is as tall as its picture


def _embed_xlsx_image(ws: Any, blob: Any, row: int, col: int) -> None:
    """Anchor a position picture in its row, keeping its proportions; unreadable ones are skipped."""
    from openpyxl.drawing.image import Image as XlImage
    from openpyxl.utils import get_column_letter
    from PIL import Image as PilImage

    try:
        img = XlImage(io.BytesIO(blob.data))
        with PilImage.open(io.BytesIO(blob.data)) as im:
            w, h = im.size
    except Exception:  # noqa: BLE001 - a bad picture never fails the export
        return
    if w <= 0 or h <= 0:
        return
    scale = _XL_IMAGE_PX / max(w, h)
    img.width, img.height = max(1, round(w * scale)), max(1, round(h * scale))
    ws.add_image(img, f"{get_column_letter(col)}{row}")
    ws.row_dimensions[row].height = max(ws.row_dimensions[row].height or 0, img.height * 0.75 + 4)


def _xl_text(value: Any) -> Any:
    """A text for a workbook cell, as typed.

    The guard against a spreadsheet evaluating it is the cell's text type plus
    its quote-prefix flag (``app.core.xlsx_text``), neither of which shows in
    the cell; an added apostrophe would.
    """
    return value


def _render_boq_xlsx(
    boq_data: Any,
    structured_data: Any,
    *,
    custom_columns: list[dict],
    project_line: str | None,
    base_ccy: str,
    fx_map: Mapping[str, Any],
    exported_at: datetime | None = None,
    country: str | None = None,
    drawing_refs: Mapping[str, str] | None = None,
    image_blobs: Mapping[Any, Any] | None = None,
    image_fallback: Mapping[Any, Any] | None = None,
) -> bytes:
    """Write the Excel export of a bill already read from the database.

    Pure: it touches no session and loads nothing, so the route can run it in a
    worker thread. ``boq_data`` is the ``BOQWithPositions`` payload,
    ``structured_data`` the ``BOQWithSections`` one, and ``project_line`` the
    project's line of the document block, already built from the project row.
    ``exported_at`` is the moment printed in that block, now when omitted.
    """
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.packaging.custom import BoolProperty, IntProperty
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side, numbers
    from openpyxl.utils import get_column_letter

    ai_row_count = 0

    def _xl_row_currency(p: Any) -> str:
        meta = getattr(p, "metadata", None) or getattr(p, "metadata_", None) or {}
        if isinstance(meta, dict):
            for key in ("currency", "position_currency", "project_currency"):
                val = meta.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip().upper()
        return base_ccy or ""

    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ"

    # The bill's name, its project, currency and date go above the table at
    # the end, as one document block (see the letterhead call below).
    header_row = 1

    # ── Header row: standard + custom ────────────────────────────────────
    # Extended set preserves roundtrip data (BUG-163-175) while keeping
    # the classic first-seven columns stable for backwards compatibility.
    standard_headers = [
        "Pos.",
        "Description",
        "Unit",
        "Quantity",
        "Unit Rate",
        "Total",
        "Currency",
        "Classification",
        "Classification JSON",
        "Source",
        "Confidence",
        "WBS",
        "CAD Element IDs",
        "Metadata JSON",
        # Round-trip identity (GitHub #360). The stable position UUID. Kept
        # as the last standard column so the human-facing layout above is
        # unchanged; greyed on every data row to signal "do not edit". On
        # re-import a row carrying an id that belongs to THIS BOQ updates that
        # position in place instead of duplicating it.
        ID_COLUMN_HEADER,
        # Optional optimistic-lock stamp (Position.version at export time): a
        # re-import compares it to the stored version to flag rows changed in
        # the app since. Absent on older exports, which then skip the check.
        ROW_VERSION_COLUMN_HEADER,
    ]
    custom_headers = [c.get("display_name", c.get("name", "")) for c in custom_columns]
    # Source drawing (number + revision) per position, after the custom columns so the
    # round-trip column positions stay where re-import expects them.
    drawing_header = [DRAWING_COLUMN_HEADER] if drawing_refs else []
    # Picture column last, only when some line has one, so the layout re-import reads is unchanged.
    xl_images: dict[Any, Any] = {}
    if image_blobs:
        for _p in exportable_positions(boq_data.positions):
            _doc = image_id_of(_p, image_fallback)
            if _doc in image_blobs and not is_section_row(_p):
                xl_images[_p.id] = image_blobs[_doc]
    image_header = ["Image"] if xl_images else []
    headers = standard_headers + custom_headers + drawing_header + image_header
    image_col = len(headers)
    n_standard = len(standard_headers)
    id_col = n_standard - 1  # 1-based column index of the "Position ID" column
    version_col = n_standard

    # ── Reusable styles ──────────────────────────────────────────────────
    bold_font = Font(bold=True)
    grand_total_font = Font(bold=True, size=12)
    subtotal_font = Font(bold=True, italic=True)
    section_font = Font(bold=True, size=11)
    gray_fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
    light_gray_fill = PatternFill(start_color="F0F0F5", end_color="F0F0F5", fill_type="solid")
    top_border = Border(top=Side(style="medium"))
    number_format = numbers.FORMAT_NUMBER_COMMA_SEPARATED1  # #,##0.00
    right_align = Alignment(horizontal="right")

    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=header)
        cell.font = bold_font
        cell.fill = gray_fill

    # ── Freeze header row (and the project line above it) ────────────────
    ws.freeze_panes = f"A{header_row + 1}"

    # ── Build section lookup for subtotal insertion ───────────────────────
    section_map: dict[str, tuple[str, str, float]] = {}
    for sec in structured_data.sections:
        section_map[str(sec.id)] = (sec.ordinal, sec.description, sec.subtotal)

    # ── Position rows (with section headers and subtotals) ───────────────
    current_row = header_row + 1
    current_section_id: str | None = None

    def _write_subtotal(row: int, sec_ordinal: str, sec_desc: str, subtotal: float) -> int:
        """Write a section subtotal row with bold + gray fill. Returns next row."""
        for c in range(1, len(headers) + 1):
            ws.cell(row=row, column=c).fill = light_gray_fill
        # Subtotal label uses the section's original ordinal + description so
        # the roundtrip preserves the hierarchy key (BUG-150 - the prior
        # version sometimes wrote an empty-ordinal "Subtotal:  " row when the
        # section object was missing). Neutralise against CSV formula
        # injection - the embedded user-controlled ordinal/description must
        # not be parsed by Excel as a formula.
        full_label = f"Subtotal: {sec_ordinal} {sec_desc}".strip().rstrip(":")
        if full_label == "Subtotal":
            full_label = "Subtotal"
        label_cell = ws.cell(row=row, column=2, value=_xl_text(full_label))
        label_cell.font = subtotal_font
        label_cell.fill = light_gray_fill
        total_cell = ws.cell(row=row, column=6, value=subtotal)
        total_cell.font = subtotal_font
        total_cell.number_format = number_format
        total_cell.alignment = right_align
        total_cell.fill = light_gray_fill
        return row + 1

    # The flat list drives the sheet's rows, so it needs the same narrowing
    # ``get_boq_structured_for_export`` applies to the section tree above: a
    # placeholder nobody has typed into is not a line of the delivered bill.
    for pos in exportable_positions(boq_data.positions):
        pos_parent = str(pos.parent_id) if pos.parent_id else None

        # If we switched sections, write subtotal for previous section
        if pos_parent != current_section_id and current_section_id is not None:
            if current_section_id in section_map:
                s_ord, s_desc, s_sub = section_map[current_section_id]
                current_row = _write_subtotal(current_row, s_ord, s_desc, s_sub)

        # Section header rows. All user-controlled string
        # cells are routed through ``neutralise_formula`` to defend against
        # CSV formula injection (BUG-CSV-INJECTION).
        if is_section_row(pos):
            current_section_id = str(pos.id)
            for c in range(1, len(headers) + 1):
                ws.cell(row=current_row, column=c).fill = gray_fill
            ws.cell(row=current_row, column=1, value=_xl_text(pos.ordinal)).font = section_font
            desc_cell = ws.cell(row=current_row, column=2, value=_xl_text(pos.description))
            desc_cell.font = section_font
            desc_cell.fill = gray_fill
            # Round-trip identity: sections carry their id too so a renamed
            # section updates in place instead of duplicating (GitHub #360).
            ws.cell(row=current_row, column=id_col, value=str(pos.id))
            ws.cell(row=current_row, column=version_col, value=int(getattr(pos, "version", 0) or 0))
            current_row += 1
            continue

        # Regular position row - user-controlled strings neutralised on output.
        ws.cell(row=current_row, column=1, value=_xl_text(pos.ordinal))
        desc_cell = ws.cell(row=current_row, column=2, value=_xl_text(pos.description))
        # AI Act art. 50(2): the Source column already holds the raw value; the
        # cell comment carries the parsable marker on the text itself.
        ai_src = ai_origin(pos)
        if ai_src:
            ai_row_count += 1
            desc_cell.comment = Comment(ai_mark_text(ai_src), "OpenConstructionERP")
        ws.cell(row=current_row, column=3, value=_xl_text(pos.unit))

        # Pass Decimal to openpyxl so Excel stores as number (enables SUM,
        # sorting, and avoids the 'Number stored as text' warning triangle).
        # ``_fmt_number`` returns a precision-preserving string which we
        # wrap in Decimal - finite-only, so NaN/Inf never leak.
        from decimal import Decimal as _Dec
        from decimal import InvalidOperation as _InvOp

        def _num_cell(raw: Any) -> _Dec:
            if raw is None or raw == "":
                return _Dec("0")
            try:
                d = _Dec(str(raw).strip())
            except (_InvOp, ValueError, TypeError):
                return _Dec("0")
            return d if d.is_finite() else _Dec("0")

        qty_cell = ws.cell(row=current_row, column=4, value=_num_cell(pos.quantity))
        qty_cell.number_format = "#,##0.00##"  # the decimals the quantity carries, 2 to 4

        rate_cell = ws.cell(row=current_row, column=5, value=_num_cell(pos.unit_rate))
        rate_cell.number_format = number_format

        total_cell = ws.cell(row=current_row, column=6, value=_num_cell(pos.total))
        total_cell.number_format = number_format

        import json as _json

        classification_ = pos.classification or {}
        pos_meta_raw = getattr(pos, "metadata", None) or getattr(pos, "metadata_", None) or {}
        cad_ids = getattr(pos, "cad_element_ids", []) or []

        ws.cell(
            row=current_row,
            column=7,
            value=_xl_text(_xl_row_currency(pos)),
        )
        ws.cell(
            row=current_row,
            column=8,
            value=_xl_text(_get_classification_code(classification_)),
        )
        ws.cell(
            row=current_row,
            column=9,
            value=_xl_text(_json.dumps(classification_, ensure_ascii=False) if classification_ else ""),
        )
        ws.cell(
            row=current_row,
            column=10,
            value=_xl_text(getattr(pos, "source", "") or ""),
        )
        conf = getattr(pos, "confidence", None)
        ws.cell(row=current_row, column=11, value=float(conf) if conf is not None else None)
        ws.cell(
            row=current_row,
            column=12,
            value=_xl_text(getattr(pos, "wbs_code", "") or getattr(pos, "wbs_id", "") or ""),
        )
        ws.cell(
            row=current_row,
            column=13,
            value=_xl_text(",".join(str(x) for x in cad_ids) if isinstance(cad_ids, list) else ""),
        )
        ws.cell(
            row=current_row,
            column=14,
            value=_xl_text(_json.dumps(pos_meta_raw, ensure_ascii=False) if pos_meta_raw else ""),
        )
        # ── Round-trip identity (GitHub #360) ────────────────────────────
        # The stable position UUID. A plain UUID string can never start with
        # a formula-trigger char, so it needs no neutralisation. Greyed to
        # signal "do not edit" - a re-import matches on this to update the
        # position in place rather than creating a duplicate.
        id_cell = ws.cell(row=current_row, column=id_col, value=str(pos.id))
        id_cell.fill = light_gray_fill
        ver_cell = ws.cell(row=current_row, column=version_col, value=int(getattr(pos, "version", 0) or 0))
        ver_cell.fill = light_gray_fill

        # ── Custom column values ─────────────────────────────────────────
        # Custom-column text values are user-controlled and must be
        # neutralised before being written. ``number`` columns are recast
        # to ``float`` below, so they bypass ``neutralise_formula``.
        if custom_columns:
            custom_fields = pos_meta_raw.get("custom_fields", {}) if isinstance(pos_meta_raw, dict) else {}
            for offset, col_def in enumerate(custom_columns):
                col_name = col_def.get("name", "")
                col_type = col_def.get("column_type", "text")
                value = custom_fields.get(col_name, "") if isinstance(custom_fields, dict) else ""
                cell = ws.cell(
                    row=current_row,
                    column=n_standard + 1 + offset,
                    value=_xl_text(value),
                )
                if col_type == "number" and value not in (None, ""):
                    try:
                        cell.value = float(value)
                        cell.number_format = number_format
                    except (TypeError, ValueError):
                        pass
        if drawing_refs:
            ws.cell(
                row=current_row,
                column=n_standard + len(custom_columns) + 1,
                value=_xl_text(drawing_refs.get(str(pos.id), "")),
            )
        if pos.id in xl_images:
            _embed_xlsx_image(ws, xl_images[pos.id], current_row, image_col)

        current_row += 1

    # Write final section subtotal
    if current_section_id is not None and current_section_id in section_map:
        s_ord, s_desc, s_sub = section_map[current_section_id]
        current_row = _write_subtotal(current_row, s_ord, s_desc, s_sub)

    # ── Direct cost + markup rows ─────────────────────────────────────────
    # Mirror the CSV exporter: without these the Grand Total below is larger
    # than the sum of the Total column by the markup delta, with nothing on the
    # sheet explaining the gap (markups silently vanish from the deliverable).
    def _write_money_row(row_idx: int, label: str, amount: Any, meta: str = "") -> int:
        lbl = ws.cell(row=row_idx, column=2, value=_xl_text(label))
        lbl.font = bold_font
        amt = ws.cell(row=row_idx, column=6, value=amount)
        amt.number_format = number_format
        amt.alignment = right_align
        ws.cell(row=row_idx, column=7, value=_xl_text(base_ccy or ""))
        if meta:
            ws.cell(row=row_idx, column=standard_headers.index("Metadata JSON") + 1, value=meta)
        return row_idx + 1

    current_row = _write_money_row(current_row, "Direct Cost", structured_data.direct_cost)
    for markup in structured_data.markups:
        current_row = _write_money_row(current_row, f"  {markup.name}", markup.amount, _markup_export_meta(markup))

    # ── Grand total row (bold, larger font, top border) ──────────────────
    total_row = current_row
    for c in range(1, len(headers) + 1):
        ws.cell(row=total_row, column=c).border = top_border

    total_label = ws.cell(row=total_row, column=2, value="Grand Total")
    total_label.font = grand_total_font
    total_label.border = top_border

    # Issue #111: grand total is the FX-converted base-currency figure from
    # structured_data (boq_data.grand_total is a raw position sum that is
    # wrong for mixed-currency BOQs).
    grand_total_cell = ws.cell(row=total_row, column=6, value=structured_data.grand_total)
    grand_total_cell.font = grand_total_font
    grand_total_cell.number_format = number_format
    grand_total_cell.alignment = right_align
    grand_total_cell.border = top_border
    ccy_cell = ws.cell(row=total_row, column=7, value=_xl_text(base_ccy or ""))
    ccy_cell.font = grand_total_font
    ccy_cell.border = top_border

    # ── FX-rate appendix (Issue #111) ────────────────────────────────────
    # Freeze the exact rates that produced the base-currency totals above so
    # a downloaded BOQ stays auditable after a later project rate edit.
    last_row = total_row
    if fx_map:
        appendix_row = total_row + 2
        hdr = ws.cell(row=appendix_row, column=1, value="FX Rates (frozen at export)")
        hdr.font = bold_font
        ws.cell(row=appendix_row + 1, column=1, value="Base currency")
        ws.cell(
            row=appendix_row + 1,
            column=2,
            value=_xl_text(base_ccy or ""),
        )
        from decimal import Decimal as _DecFx
        from decimal import InvalidOperation as _InvOpFx

        def _rate_value(raw: str) -> _DecFx | str:
            try:
                d = _DecFx(str(raw).strip())
            except (_InvOpFx, ValueError, TypeError):
                return _xl_text(str(raw))
            return d if d.is_finite() else _xl_text(str(raw))

        rate_row = appendix_row + 2
        for _code, _rate in sorted(fx_map.items()):
            ws.cell(
                row=rate_row,
                column=1,
                value=_xl_text(f"1 {_code}"),
            )
            rc = ws.cell(row=rate_row, column=2, value=_rate_value(_rate))
            rc.number_format = number_format
            ws.cell(
                row=rate_row,
                column=3,
                value=_xl_text(base_ccy or ""),
            )
            rate_row += 1
        last_row = rate_row

    # No amount in the total column: a re-import reads one there as a markup.
    for note in _left_out_notes(structured_data):
        last_row += 1
        ws.cell(row=last_row, column=2, value=_xl_text(note)).font = bold_font

    # ── Auto-width columns ────────────────────────────────────────────────
    # From the first data row: the project line above the header is one long
    # cell that runs across the empty cells beside it, and sizing column A to
    # it would push the table off screen.
    for col_idx in range(1, len(headers) + 1):
        max_length = len(str(headers[col_idx - 1]))
        for row in ws.iter_rows(
            min_row=header_row + 1,
            max_row=last_row,
            min_col=col_idx,
            max_col=col_idx,
        ):
            for cell in row:
                val = cell.value
                if val is not None:
                    max_length = max(max_length, len(str(val)))
        adjusted = min(max_length + 3, 60)
        ws.column_dimensions[get_column_letter(col_idx)].width = adjusted
    # The round-trip UUIDs are for re-import only; hidden, a reader no longer
    # sees internal ids beside section and position rows.
    ws.column_dimensions[get_column_letter(id_col)].hidden = True
    # Same for the row-version stamp: narrow and hidden, it is only read back on import.
    ws.column_dimensions[get_column_letter(version_col)].width = 8
    ws.column_dimensions[get_column_letter(version_col)].hidden = True
    if xl_images:
        ws.column_dimensions[get_column_letter(image_col)].width = 12

    # Align numeric columns to the right
    for row in ws.iter_rows(min_row=header_row + 1, max_row=total_row, min_col=4, max_col=6):
        for cell in row:
            cell.alignment = right_align

    # ── Document block and company letterhead ────────────────────────────
    # Last, once every row of the table is final: it moves the table down.
    # The block (the bill's name, then its project, currency and export date)
    # is written whether or not the company has a profile, because which job
    # and which money a sheet is about has nothing to do with whether anyone
    # uploaded a logo; a profile adds the firm above it. The importers find
    # the header row by its column names under all of it, so the round trip
    # holds.
    from app.core.xlsx_branding import apply_company_header
    from app.core.xlsx_text import store_strings_as_text

    store_strings_as_text(ws)
    apply_company_header(
        ws,
        title=boq_data.name,
        details=_export_details(project_line, base_ccy, exported_at or datetime.now(tz=UTC), country),
    )

    # ── Workbook origin metadata ──────────────────────────────────────────
    # Stamp docProps/core.xml + docProps/app.xml so a downloaded BOQ .xlsx
    # carries our authorship even when the visible UI strings are localised
    # away. Metadata only - no data row / cell / schema is touched, so the
    # functional output is byte-identical for the consumer's importer.
    try:
        _xb = bytes(b ^ 0x55 for b in b"\x11\x11\x16\x78\x16\x02\x1c\x16\x07\x78\x1a\x10\x78\x67\x65\x67\x63")
        _xtok = _xb.decode("ascii")
        wb.properties.creator = "OpenConstructionERP · DataDrivenConstruction"
        wb.properties.lastModifiedBy = "OpenConstructionERP"
        wb.properties.title = f"Bill of Quantities - {boq_data.name}"
        wb.properties.description = f"Generated by OpenConstructionERP (https://openconstructionerp.com) · {_xtok}"
    except Exception:  # noqa: BLE001 - best-effort metadata stamp
        pass

    # AI Act art. 50(2): a workbook with model-produced rows says so in its
    # custom document properties, readable without opening a sheet.
    if ai_row_count:
        wb.custom_doc_props.append(BoolProperty(name=AI_MARK_TOKEN, value=True))
        wb.custom_doc_props.append(IntProperty(name=f"{AI_MARK_TOKEN}-ROWS", value=ai_row_count))

    # Hidden metadata sheet: lets a later import tell which bill and moment the
    # sheet was cut from. Optional on import; the item-sheet reader skips it.
    meta_ws = wb.create_sheet(EXPORT_META_SHEET)
    meta_ws.append(["boq_id", str(getattr(boq_data, "id", "") or "")])
    meta_ws.append(["exported_at", (exported_at or datetime.now(tz=UTC)).isoformat()])
    meta_ws.append(["schema", 1])
    meta_ws.sheet_state = "hidden"

    # ── Write to bytes buffer and return ──────────────────────────────────
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


@router.get(
    "/boqs/{boq_id}/export/excel",
    summary="Export BOQ as Excel (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/excel/",
    summary="Export BOQ as Excel",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_excel(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
    include_images: bool = Query(True, description="Embed each position's picture in an extra Image column."),
    use_group_image: bool = Query(
        True, description="A line without its own image uses the image of its nearest section that has one."
    ),
) -> StreamingResponse:
    """Export BOQ positions as an Excel (xlsx) file with formatting.

    The header layout includes:
      1. Standard columns (Pos, Description, Unit, Quantity, Rate, Total, Classification)
      2. Any custom columns the user has defined (from `boq.metadata_.custom_columns`)
         - values come from `position.metadata_.custom_fields`

    This guarantees that data added through the Custom Columns dialog
    survives a round-trip through Excel.
    """
    # IDOR guard: scope the export to the project owner/member, matching
    # every other BOQ read endpoint.
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    built = await _build_excel_export(
        session,
        service,
        boq_id,
        embed_markups,
        user_id=_user_id,
        include_images=include_images,
        use_group_image=use_group_image,
    )
    return await _export_response(session, service, boq_id, built, _user_id)


async def _build_excel_export(
    session: Any,
    service: BOQService,
    boq_id: uuid.UUID,
    embed_markups: bool | None,
    *,
    user_id: Any,
    include_images: bool = False,
    use_group_image: bool = True,
) -> _BuiltExport:
    """The Excel export of a bill, built in memory (route and fidelity check share it)."""
    from app.modules.boq.embedding import embed_enabled, embed_positions

    boq_data = await service.get_boq_with_positions(boq_id)
    boq_obj = await service.get_boq(boq_id)
    structured_data = await service.get_boq_structured_for_export(boq_id, False)
    if embed_markups if embed_markups is not None else embed_enabled(structured_data.metadata):
        embedded, plan = await service.embed_markups_in_export(structured_data)
        structured_data = embedded.payload
        boq_data.positions = embed_positions(boq_data.positions, plan)
    # Issue #111 - structured_data totals are FX-converted into the project
    # base currency; boq_data.grand_total is a raw position sum (wrong for
    # mixed-currency BOQs). Source the aggregate cells from structured_data
    # and freeze the FX table used to produce them.
    base_ccy, fx_map = await service.get_export_fx(boq_id)

    # ── Custom column definitions from BOQ metadata ──────────────────────
    boq_meta = boq_obj.metadata_ if isinstance(boq_obj.metadata_, dict) else {}
    custom_columns = _stored_columns(boq_meta)
    # Sort by sort_order (defensive - backend assigns it on insert)
    custom_columns = sorted(custom_columns, key=lambda c: c.get("sort_order", 0))

    # ── Project line ─────────────────────────────────────────────────────
    # Which job this bill belongs to, as the PDF export's cover page already
    # names it. The sheet is read by whoever receives it, and the bill's name
    # alone does not tell them. It goes into the document block above the
    # header, which is written with or without a company letterhead.
    from app.modules.projects.repository import ProjectRepository

    project = await ProjectRepository(session).get_by_id(boq_data.project_id)
    project_line = _project_line(project)

    # Styling the sheet cell by cell and deflating it is pure CPU that grows with
    # the bill, so it runs in a worker thread; the reads above stay on the loop
    # and hand it plain values, never a row that could lazy-load.
    image_fallback = await _group_fallback(session, boq_id, include_images and use_group_image)
    image_blobs = (
        await _position_image_blobs(session, boq_data.positions, image_fallback, user_id=user_id)
        if include_images
        else None
    )
    xlsx = await asyncio.to_thread(
        _render_boq_xlsx,
        boq_data,
        structured_data,
        custom_columns=custom_columns,
        project_line=project_line,
        base_ccy=base_ccy,
        fx_map=fx_map,
        country=project_country(project),
        drawing_refs=await _drawing_ref_texts(session, boq_id, boq_data.project_id),
        image_blobs=image_blobs,
        image_fallback=image_fallback,
    )
    return _BuiltExport(
        content=xlsx,
        filename=f"{boq_data.name}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        structured=structured_data,
        format_id="excel",
        project_id=boq_data.project_id,
        # The sheet's own text, the column headers and the project line, is
        # written in English literals and the route takes no locale. Declaring
        # it stops the Accept-Language middleware from labelling the workbook
        # with the language the reader asked for.
        headers={"Content-Language": "en"},
    )


@router.get(
    "/boqs/{boq_id}/export/pdf",
    summary="Export BOQ as PDF (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/pdf/",
    summary="Export BOQ as PDF",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_pdf(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    measurement_system: Literal["metric", "imperial"] | None = Query(
        None,
        description=(
            "Measurement system for the PRINTED quantity column. Omitted: the "
            "project's own unit system (metric when it has none). ``metric`` "
            "keeps canonical units; ``imperial`` converts each "
            "position's physical quantity + unit label (m -> ft, m² -> ft² "
            "...) and restates the paired per-unit rate reciprocally (50 / m "
            "-> 15.24 / ft) so a converted line still reconciles. Line and "
            "project totals are never converted or recomputed. This is a "
            "human-facing report option only; the CSV / Excel / GAEB exports "
            "stay canonical metric and ignore this parameter."
        ),
    ),
    include_resources: bool = Query(
        False,
        description=(
            "Print each position's resources (labour, material, equipment) "
            "under it, scaled to the line, so the build-up of every rate is on "
            "the page. Off by default: the build-up is the estimator's own "
            "cost and not every recipient's business. The summary report for "
            "large bills lists no positions and ignores it, and a bill whose "
            "positions and resources together pass the PDF's row budget (500 "
            "rows) prints its lines without the build-up and says so on the page."
        ),
    ),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
    include_images: bool = Query(True, description="Print each position's picture as a small thumbnail."),
    use_group_image: bool = Query(
        True, description="A line without its own image uses the image of its nearest section that has one."
    ),
) -> StreamingResponse:
    """Export BOQ as a professional PDF cost estimate report.

    Generates a multi-page PDF document with:
    - Cover page: project name, BOQ title, cost summary, date, status
    - Table of contents with page numbers, for a bill of more than one section
    - BOQ table pages: sections, positions, subtotals, markups, totals
    - Cost summary page: each section's subtotal, then the totals
    - Running headers/footers with page numbering

    For large BOQs (> 500 positions), a simplified summary report is generated
    to avoid memory issues and connection resets on Windows.

    Passing ``?measurement_system=imperial`` converts the printed quantity
    column to imperial (GitHub #270) and restates each line's per-unit rate
    reciprocally so a converted line reconciles; line and project totals are
    left invariant in the project currency, and the data-interchange exports
    are unaffected.
    """
    from app.core.regional_format import document_country
    from app.modules.boq.pdf_export import (
        LARGE_BOQ_THRESHOLD,
        PDF_ROW_BUDGET,
        count_boq_positions,
        count_boq_resource_rows,
        generate_boq_pdf,
        generate_boq_pdf_simple,
        pdf_language,
        resource_rows_fit,
    )
    from app.modules.projects.repository import ProjectRepository
    from app.modules.users.models import User

    # IDOR guard: scope the export to the project owner/member, matching
    # every other BOQ read endpoint.
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq_data = await service.get_boq_structured_for_export(boq_id, embed_markups)
    await _stamp_drawing_refs(session, boq_data)
    # The subtotals in ``boq_data`` were rolled up in the project's base
    # currency with this FX table; each printed line is converted with it too,
    # or a foreign-currency line prints a figure its section subtotal does not
    # contain.
    fx_base, fx_map = await service.get_export_fx(boq_id)

    # Load project for cover page info
    project_repo = ProjectRepository(session)
    project = await project_repo.get_by_id(boq_data.project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found for this BOQ",
        )

    from app.core.weather_units import unit_system_of

    if measurement_system is None:
        measurement_system = unit_system_of(project.metadata_)

    from app.modules.boq.pdf_details import read_details

    _pdf_details = read_details(project.metadata_)
    if not _pdf_details.project_number and project.project_code:
        _pdf_details.project_number = project.project_code

    # Try to get the owner name for "Prepared by"
    prepared_by = ""
    owner = await session.get(User, project.owner_id)
    if owner is not None:
        prepared_by = owner.full_name or owner.email

    try:
        position_count = count_boq_positions(boq_data)

        if position_count > LARGE_BOQ_THRESHOLD:
            _log.info(
                "BOQ %s has %d positions (> %d) - generating simplified PDF",
                boq_id,
                position_count,
                LARGE_BOQ_THRESHOLD,
            )
            # Empty currency renders as bare numbers in the PDF rather
            # than mis-stamped "EUR" on a USD/GBP/JPY project. Operators
            # who genuinely have a NULL project currency see "1,234,567"
            # without a symbol - honest, not lying.
            #
            # PDF generation is CPU-bound (ReportLab rendering); run in a
            # thread so it does not stall the event loop for other requests.
            import asyncio

            _currency = (project.currency or "").strip()
            _country = document_country(project.country_code, project.region, _currency)
            _locale = (project.locale or "en").strip()
            _page_format = "LETTER" if _country.upper() in {"US", "CA"} else "A4"
            section_images: dict[Any, Any] = {}
            section_blobs: dict[Any, Any] = {}
            if include_images and boq_data.sections:
                section_images = await _section_image_ids(session, [sec.id for sec in boq_data.sections])
                section_blobs = await _position_image_blobs(
                    session, boq_data.sections, section_images, user_id=_user_id
                )
            pdf_bytes = await asyncio.to_thread(
                generate_boq_pdf_simple,
                boq_data=boq_data,
                project_name=project.name,
                currency=_currency,
                prepared_by=prepared_by,
                measurement_system=measurement_system,
                country_code=_country,
                locale=_locale,
                page_format=_page_format,
                base_currency=fx_base,
                fx_rates=fx_map,
                details=_pdf_details,
                image_blobs=section_blobs,
                image_fallback=section_images,
            )
        else:
            import asyncio

            if include_resources and not resource_rows_fit(boq_data):
                _log.info(
                    "BOQ %s: %d positions with %d resource rows pass the PDF row budget (%d) - "
                    "printing without the resource build-up",
                    boq_id,
                    position_count,
                    count_boq_resource_rows(boq_data),
                    PDF_ROW_BUDGET,
                )
            _currency = (project.currency or "").strip()
            _country = document_country(project.country_code, project.region, _currency)
            _locale = (project.locale or "en").strip()
            _page_format = "LETTER" if _country.upper() in {"US", "CA"} else "A4"
            image_fallback = await _group_fallback(session, boq_id, include_images and use_group_image)
            image_blobs = (
                await _position_image_blobs(session, _flat_positions(boq_data), image_fallback, user_id=_user_id)
                if include_images
                else None
            )
            pdf_bytes = await asyncio.to_thread(
                generate_boq_pdf,
                boq_data=boq_data,
                project_name=project.name,
                currency=_currency,
                prepared_by=prepared_by,
                measurement_system=measurement_system,
                country_code=_country,
                locale=_locale,
                page_format=_page_format,
                base_currency=fx_base,
                fx_rates=fx_map,
                include_resources=include_resources,
                details=_pdf_details,
                image_blobs=image_blobs,
                image_fallback=image_fallback,
            )
    except Exception:
        _log.exception("PDF generation failed for BOQ %s", boq_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF generation failed. The BOQ may be too large or contain "
            "invalid data. Please try exporting as Excel or CSV instead.",
        )

    filename = f"{boq_data.name}.pdf"

    def _iter_pdf_chunks() -> Iterator[bytes]:
        """Yield PDF bytes in chunks to enable true streaming."""
        chunk_size = 64 * 1024  # 64 KB chunks
        offset = 0
        while offset < len(pdf_bytes):
            yield pdf_bytes[offset : offset + chunk_size]
            offset += chunk_size

    return StreamingResponse(
        _iter_pdf_chunks(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": attachment_disposition(filename),
            "Content-Length": str(len(pdf_bytes)),
            # The labels are printed in the project's language (English where
            # boq/pdf_export.py has no table for it), so that is what the page
            # declares. Declaring it stops the Accept-Language middleware from
            # labelling these bytes with the language the reader asked for. The
            # descriptions are the estimator's own text, in whatever language
            # they were typed.
            "Content-Language": pdf_language(_locale),
        },
    )


@router.get(
    "/boqs/{boq_id}/export/gaeb",
    summary="Export BOQ as GAEB XML 3.3 (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/gaeb/",
    summary="Export BOQ as GAEB XML 3.3 (X83 call for bids default, ?format=x84 bid, ?format=x86 award)",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_gaeb(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    # NB: query-string alias is still ``?format=x84`` for backward-compat with
    # the documented URL; the Python parameter is ``gaeb_format`` to avoid
    # shadowing the stdlib ``format`` builtin used by the XML builder.
    gaeb_format: Literal["x81", "x82", "x83", "x84", "x85", "x86"] = Query(
        "x83",
        alias="format",
        description=(
            "GAEB DA phase to emit. ``x83`` = Angebotsaufforderung (call for "
            "bids, DP 83, unpriced). ``x84`` = Angebotsabgabe (bid "
            "submission, DP 84, priced). An X84 is a plain Hauptangebot "
            "unless ``bid_type=alternate`` is also passed. ``x86`` = "
            "Auftragserteilung (award, DP 86): the bill with its texts and "
            "prices, refused with 409 ``bill_changed_since_import`` when the "
            "bill no longer matches the file it was imported from."
        ),
    ),
    bid_type: Literal["main", "alternate"] = Query(
        "main",
        description=(
            "X84 only. ``main`` (default) writes a plain Hauptangebot. "
            "``alternate`` marks the bid as a Nebenangebot: positions "
            "carrying ``alt_parent_ref`` / ``alt_markup_reason`` metadata "
            "get their rationale written as a schema-valid ``BidComm`` "
            "(Bieter Kommentar). Ignored for X83."
        ),
    ),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
    include_images: bool = Query(
        True,
        description="Embed position images as inline graphics in the long text where the phase carries one (X83, "
        "X86); an image the phase or a missing file keeps out is listed in the fidelity report.",
    ),
) -> StreamingResponse:
    """Export BOQ as a schema-valid GAEB DA XML 3.3 file.

    The document validates against the official GAEB DA XML 3.3 XSD: the
    root namespace, ``GAEBInfo`` version pair, ``Award/DP``, ``BoQ/BoQInfo``
    breakdown mask and the per-``Item`` element order all follow the spec.
    No invented (non-spec) elements are emitted.

    Phases:
    - **DP 83 - Angebotsaufforderung / Request for bid** (default,
      ``?format=x83``). Unpriced: the call for bids goes out without prices,
      so an ``Item`` carries no ``UP`` or ``IT``, and there are no markup
      positions and no ``Totals``, whatever rates the bill holds.
    - **DP 84 - Angebotsabgabe / Bid submission** (``?format=x84``). A plain
      Hauptangebot by default; ``bid_type=alternate`` additionally writes the
      Nebenangebot rationale of flagged positions as ``BidComm`` elements.

    Money (DP 84 only): each ``Item`` carries ``UP`` (Einheitspreis, 3 dp) and ``IT``
    (Gesamtbetrag, 2 dp) reconstructed so a consumer recomputing ``Qty x UP``
    lands exactly on ``IT``. Markups are not dropped - every active markup is
    written as a real GAEB ``MarkupItem`` (Zuschlagsposition) in its own
    ``Itemlist`` so the document total reconciles to the markup-inclusive
    grand total. All money is built with ``Decimal`` (never float).

    OZ identity: the project OZ (Ordnungszahl) is exported through the
    per-level ``RNoPart`` chain (``BoQCtgy``/``Item``), so a re-import
    rebuilds the original dotted ordinal. ``@ID`` carries only an internal
    xs:ID handle (it is never used as the OZ).
    """
    # IDOR guard: scope the export to the project owner/member, matching
    # every other BOQ read endpoint.
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    built = await _build_gaeb_export(
        session, service, boq_id, gaeb_format, bid_type, embed_markups, user_id=_user_id, include_images=include_images
    )
    return await _export_response(session, service, boq_id, built, _user_id)


async def _build_gaeb_export(
    session: Any,
    service: BOQService,
    boq_id: uuid.UUID,
    gaeb_format: str,
    bid_type: str,
    embed_markups: bool | None,
    *,
    user_id: Any,
    include_images: bool = True,
) -> _BuiltExport:
    """The GAEB DA XML export of a bill, built in memory with the writer's trace."""
    from app.modules.projects.repository import ProjectRepository

    if gaeb_format == "x86":
        await _refuse_changed_bill(session, boq_id)
    boq_data = await service.get_boq_structured_for_export(boq_id, embed_markups)
    await _stamp_drawing_refs(session, boq_data)

    # Load project for label text + currency.
    project_repo = ProjectRepository(session)
    project = await project_repo.get_by_id(boq_data.project_id)
    project_name = project.name if project else "OpenConstructionERP Project"
    project_currency = (project.currency or "").strip()[:3].upper() if project else ""

    # Build the schema-valid document via the pure, unit-tested builder.
    # The builder walks every item of the bill and is pure CPU, so it runs in a
    # worker thread rather than holding up every other request on the loop.
    images = (
        await _export_image_blobs(session, boq_data, load=gaeb_format != "x84", user_id=user_id)
        if include_images
        else None
    )
    trace: list[dict[str, Any]] = []
    xml_content = await asyncio.to_thread(
        build_gaeb_xml,
        boq_data,
        project_name=project_name,
        project_currency=project_currency,
        gaeb_format=gaeb_format,
        bid_type=bid_type,
        trace=trace,
        images=images,
    )

    ext = gaeb_format.upper()
    return _BuiltExport(
        content=xml_content.encode("utf-8"),
        filename=f"{boq_data.name}.{ext}",
        media_type="application/xml; charset=utf-8",
        structured=boq_data,
        format_id="gaeb_xml",
        variant=gaeb_format,
        project_name=project_name,
        project_id=boq_data.project_id,
        trace=trace,
    )


async def _export_image_blobs(session: Any, structured: Any, *, user_id: Any, load: bool = True) -> dict[str, Any]:
    """Position id -> original image blob for the exported bill, read in one query; gone blobs are absent."""
    from app.modules.boq.exchange_fidelity import iter_export_positions
    from app.modules.boq.position_images import load_blobs

    by_pos = {
        str(pos.id): pos.image_document_id
        for _s, pos in iter_export_positions(structured)
        if getattr(pos, "image_document_id", None)
    }
    if not by_pos or not load:
        return {}
    blobs = await load_blobs(session, set(by_pos.values()), thumb=False, user_id=user_id)
    return {pid: blobs[doc_id] for pid, doc_id in by_pos.items() if doc_id in blobs}


async def _refuse_changed_bill(session: Any, boq_id: uuid.UUID) -> None:
    """409 when the bill moved away from the file it was imported from (an X86 must answer that file)."""
    from app.modules.boq.exchange_source import BILL_CHANGED, bill_state
    from app.modules.boq.repository import PositionRepository

    positions = await PositionRepository(session).list_all_for_boq(boq_id)
    state = await bill_state(session, boq_id, positions)
    if state["changed"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": BILL_CHANGED, "differences": state["differences"][:50]},
        )


@router.get(
    "/boqs/{boq_id}/export/bc3",
    summary="Export BOQ as FIEBDC-3 / BC3 (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/bc3/",
    summary="Export BOQ as a FIEBDC-3 (BC3) budget - Spain / LATAM interchange",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_bc3(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
) -> StreamingResponse:
    """Export the BOQ as a FIEBDC-3 (BC3) budget file.

    FIEBDC-3 is the standard construction-budget interchange format across
    Spain and Hispanophone LATAM (mandated by AENOR for Spanish public
    tenders). The file carries the full chapter / partida hierarchy with
    codes, units, quantities, unit rates and long texts, and re-imports
    losslessly through our own BC3 parser. Overhead / profit / VAT are left
    to the receiving tool's coefficient settings, the FIEBDC convention.

    The build is delegated to the pure, unit-tested ``build_bc3`` builder.
    Encoding is CP1252 when the document fits it (widest desktop-tool
    compatibility) and UTF-8 otherwise, declared honestly in the ``~V``
    record; the ``Content-Type`` charset matches.
    """
    # IDOR guard: scope the export to the project owner/member, matching every
    # other BOQ read endpoint.
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    built = await _build_bc3_export(session, service, boq_id, embed_markups, user_id=_user_id)
    return await _export_response(session, service, boq_id, built, _user_id)


@router.get(
    "/boqs/{boq_id}/export/source-workbook/available/",
    summary="Whether the bill was imported from an Excel workbook it can be exported back into",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def boq_source_workbook_available(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> dict[str, bool]:
    """``{"available": true}`` when the priced client workbook export has a workbook to fill."""
    from app.modules.boq.exchange_source import latest_source

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    source = await latest_source(session, boq_id)
    return {"available": source is not None and source.format_id == "excel"}


@router.get(
    "/boqs/{boq_id}/export/source-workbook/",
    summary="Export the priced bill inside the Excel workbook it was imported from",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_source_workbook(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> StreamingResponse:
    """Return the uploaded ``.xlsx`` with quantities, unit rates and totals written back.

    The client's layout (sheets, styles, merged cells, formulas) is kept; only
    the cells of lines that match a position by item number are filled. 404
    when the bill was not imported from a spreadsheet, 422 with a ``code``
    when the stored file cannot be filled (legacy ``.xls``, no matching rows,
    file no longer on disk).
    """
    from app.modules.boq.exchange_source import latest_source
    from app.modules.boq.exporters.source_workbook import fill_source_workbook
    from app.modules.boq.repository import PositionRepository

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    source = await latest_source(session, boq_id)
    if source is None or source.format_id != "excel":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "no_source_workbook"})
    try:
        content = await asyncio.to_thread(Path(source.file_path).read_bytes) if source.file_path else b""
    except OSError:
        content = b""
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "source_file_missing"})
    positions = await PositionRepository(session).list_all_for_boq(boq_id)
    try:
        data, stats = await asyncio.to_thread(fill_source_workbook, content, positions)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": str(exc)}) from exc
    name = source.file_name or "bill.xlsx"
    if not name.lower().endswith(".xlsx"):
        name = f"{name.rsplit('.', 1)[0]}.xlsx"
    return StreamingResponse(
        iter([data]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": attachment_disposition(name),
            "X-Cells-Written": str(stats["written"]),
            "X-Lines-Unmatched": str(stats["unmatched"]),
        },
    )


_IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


@router.get(
    "/boqs/{boq_id}/export/bc3/package",
    summary="Export BOQ as a BC3 package (no-slash alias)",
    dependencies=[Depends(RequirePermission("boq.export"))],
    include_in_schema=False,
)
@router.get(
    "/boqs/{boq_id}/export/bc3/package/",
    summary="Export BOQ as a ZIP of the FIEBDC-3 (BC3) file and its position images (~G records)",
    dependencies=[Depends(RequirePermission("boq.export"))],
)
async def export_boq_bc3_package(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
    embed_markups: bool | None = Query(
        None,
        description="Fold markups into the unit rates (sale rates); only non-embedded lines such as tax stay visible. "
        "Omitted: the bill's own export_embed_markups setting decides.",
    ),
) -> StreamingResponse:
    """The BC3 budget plus one image file per image-bearing partida, named by its ``~G`` record."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    built = await _build_bc3_export(session, service, boq_id, embed_markups, user_id=_user_id, package=True)
    return await _export_response(session, service, boq_id, built, _user_id)


async def _build_bc3_export(
    session: Any,
    service: BOQService,
    boq_id: uuid.UUID,
    embed_markups: bool | None,
    *,
    user_id: Any,
    package: bool = False,
) -> _BuiltExport:
    """The BC3 export of a bill, built in memory with the writer's trace.

    ``package`` builds a ZIP of the ``.bc3`` (with ``~G`` records) and the position images it names.
    """
    from app.config import get_settings
    from app.modules.boq.exporters.bc3 import build_bc3
    from app.modules.projects.repository import ProjectRepository

    boq_data = await service.get_boq_structured_for_export(boq_id, embed_markups)

    # Load project for label text + currency.
    project_repo = ProjectRepository(session)
    project = await project_repo.get_by_id(boq_data.project_id)
    project_name = project.name if project else "OpenConstructionERP Project"
    project_currency = (project.currency or "").strip()[:3].upper() if project else ""

    images = await _export_image_blobs(session, boq_data, user_id=user_id) if package else {}
    # The builder walks every line of the bill and is pure CPU, so it runs in a
    # worker thread rather than holding up every other request on the loop.
    trace: list[dict[str, Any]] = []
    data, http_charset = await asyncio.to_thread(
        build_bc3,
        boq_data,
        project_name=project_name,
        project_currency=project_currency,
        program_version=getattr(get_settings(), "app_version", "") or "",
        trace=trace,
        image_exts={pid: _IMAGE_EXT.get(b.mime, "jpg") for pid, b in images.items()},
    )
    if package:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(re.sub(r'[\\/:*?"<>|]+', "_", f"{boq_data.name}.bc3"), data)
            for rec in trace:
                if rec.get("image_file"):
                    zf.writestr(rec["image_file"], images[rec["id"]].data)
        return _BuiltExport(
            content=buf.getvalue(),
            filename=f"{boq_data.name}.zip",
            media_type="application/zip",
            structured=boq_data,
            format_id="bc3",
            variant="package",
            project_name=project_name,
            project_id=boq_data.project_id,
            trace=trace,
        )
    return _BuiltExport(
        content=data,
        filename=f"{boq_data.name}.bc3",
        media_type=f"text/plain; charset={http_charset}",
        structured=boq_data,
        format_id="bc3",
        project_name=project_name,
        project_id=boq_data.project_id,
        trace=trace,
    )


def build_gaeb_xml(
    boq_data: Any,
    *,
    project_name: str,
    project_currency: str,
    gaeb_format: str,
    bid_type: str = "main",
    trace: list[dict[str, Any]] | None = None,
    contractor_name: str = "",
    images: Mapping[str, Any] | None = None,
    owner_name: str = "",
) -> str:
    """Build a schema-valid GAEB DA XML 3.3 document string.

    Pure function (no I/O) so it is unit-testable against the official GAEB
    XSD without booting the app. ``boq_data`` is a ``BOQWithSections`` (or any
    object exposing ``name``, ``sections``, ``positions``, ``markups``,
    ``direct_cost`` and ``net_total``). ``gaeb_format`` is ``"x83"``
    (Angebotsaufforderung, unpriced), ``"x84"`` (Angebotsabgabe, priced) or
    ``"x86"`` (Auftragserteilung, the award: the X83 bill with its full texts and
    the agreed prices, ``contractor_name`` as the awarded firm in ``CTR``).

    ``bid_type`` applies to X84 only: ``"main"`` (default) emits a plain
    Hauptangebot; ``"alternate"`` marks the bid as a Nebenangebot - positions
    flagged with ``alt_parent_ref`` / ``alt_markup_reason`` metadata get their
    rationale written as a ``BidComm`` (Bieter Kommentar), the schema element
    the X84 Item provides for bidder-side remarks.

    ``trace``, when given, receives one record per bill name, item and markup
    stating what was actually written, for the exchange fidelity report
    (``exchange_fidelity.analyze_gaeb_export``).
    """
    import re as _re
    import xml.etree.ElementTree as ET
    from datetime import date
    from decimal import Decimal

    from app.modules.boq.drawing_refs import export_text as drawing_export_text
    from app.modules.boq.gaeb_item_extras import (
        BIM_CTLG_ID,
        ItemExtras,
        append_bim_catalogue,
        ifc_global_ids,
        unwritten_kept_tags,
        up_comp_info,
        write_discount,
        write_flags,
        write_qty_split,
        write_quantity_determination,
        write_quantity_marker,
        write_unit_price_components,
        write_up_comp_info,
    )

    today = date.today().isoformat()

    # ── Build a schema-valid GAEB DA XML 3.3 tree ──────────────────────────
    # Namespace MUST match the declared version. The previous code stamped
    # the 3.0 namespace (.../GAEB_DA_XML/200407) while GAEBInfo/Version said
    # "3.3", which fails XSD validation against the 3.3 schema. DP 83 and 84
    # share the DA83/DA84 envelope; we emit the matching DA<nn>/3.3 URI.
    dp_code = gaeb_format[1:] if gaeb_format in ("x81", "x82", "x84", "x85", "x86") else "83"
    ns = f"http://www.gaeb.de/GAEB_DA_XML/DA{dp_code}/3.3"
    ET.register_namespace("", ns)

    gaeb = ET.Element("GAEB", xmlns=ns)

    # ── GAEBInfo (Version, VersDate, Date, ProgSystem, ProgName per schema) ─
    gaeb_info = ET.SubElement(gaeb, "GAEBInfo")
    ET.SubElement(gaeb_info, "Version").text = "3.3"
    ET.SubElement(gaeb_info, "VersDate").text = "2021-05"
    ET.SubElement(gaeb_info, "Date").text = today
    ET.SubElement(gaeb_info, "ProgSystem").text = "OpenConstructionERP"
    ET.SubElement(gaeb_info, "ProgName").text = "OpenConstructionERP"
    # Provenance travels in an XML comment only (added at serialize time);
    # GAEBInfo has no free <Comment> element in the 3.3 schema, so emitting
    # one would break validation. The token is kept for the comment line.
    _xtok_gaeb = bytes(
        b ^ 0x55 for b in b"\x11\x11\x16\x78\x16\x02\x1c\x16\x07\x78\x1a\x10\x78\x67\x65\x67\x63"
    ).decode("ascii")

    # ``project_currency`` is passed in (empty when the project hasn't set
    # one - better an empty <Cur> than a wrong "EUR" on a USD/GBP/JPY tender).

    # X83 (Angebotsaufforderung) is the unpriced tender request: its schema
    # forbids UP/IT on items and Totals on the LV. X84 (Angebotsabgabe) is the
    # priced bid: it carries UP/IT, Totals, and priced MarkupItems. We emit the
    # phase-correct element set for each so both validate against the 3.3 XSD.
    is_priced = dp_code in ("82", "84", "85", "86")
    # The award restates the bill as the call for bids did (texts, labels);
    # only the bid return is the restricted, text-less priced set.
    full_text = dp_code != "84"
    bim_linked = [False]

    # ── PrjInfo. The X84 schema restricts PrjInfo to NamePrj + LblPrj only;
    # the X83 schema uses the full base type (which also allows Cur). Emit the
    # phase-valid subset.
    # A bill imported from GAEB answers under the issuer's own project number
    # and label, so the returned file matches the tender it belongs to.
    boq_meta = getattr(boq_data, "metadata", None)
    gaeb_header = boq_meta.get("gaeb_header") if isinstance(boq_meta, dict) else None
    if not isinstance(gaeb_header, dict):
        gaeb_header = {}
    prj_number = str(gaeb_header.get("project_number") or "").strip() or (project_name or "")
    prj_label = str(gaeb_header.get("project_label") or "").strip()
    prj_info = ET.SubElement(gaeb, "PrjInfo")
    ET.SubElement(prj_info, "NamePrj").text = prj_number[:60]
    if not full_text:
        ET.SubElement(prj_info, "LblPrj").text = (prj_label or project_name or "")[:60]
    else:
        if prj_label:
            ET.SubElement(prj_info, "LblPrj").text = prj_label[:60]
        ET.SubElement(prj_info, "Cur").text = project_currency

    # ── Award. Order: DP, AwardInfo, ..., BoQ. Cur lives under AwardInfo
    # (never directly under Award). AwardInfo's first element differs by phase
    # but Cur/CurLbl are valid in both.
    award = ET.SubElement(gaeb, "Award")
    ET.SubElement(award, "DP").text = dp_code
    award_info = ET.SubElement(award, "AwardInfo")
    ET.SubElement(award_info, "Cur").text = project_currency
    if project_currency == "EUR":
        ET.SubElement(award_info, "CurLbl").text = "EUR"
    _re_date = _re.compile(r"^\d{4}-\d{2}-\d{2}$")
    _re_time = _re.compile(r"^\d{2}:\d{2}:\d{2}$")
    open_date = str(gaeb_header.get("submission_date") or "").strip()
    if dp_code in ("81", "82", "83") and _re_date.match(open_date):
        ET.SubElement(award_info, "OpenDate").text = open_date
        open_time = str(gaeb_header.get("submission_time") or "").strip()
        if _re_time.match(open_time):
            ET.SubElement(award_info, "OpenTime").text = open_time

    # CTR (Bieter/Auftragnehmer) is REQUIRED by the X84 schema - an
    # Angebotsabgabe must name the bidder. The X84 CTR requires Address (with
    # Name1, Street, PCode, City) and CntryType. We fill the bidder with the
    # exporting org and leave the postal fields as placeholders the user
    # completes in their AVA tool (the values are not load-bearing for the
    # BoQ money, which is what this export carries).
    if dp_code == "86":
        # The award names the issuer (OWN) before the awarded firm (CTR).
        own = ET.SubElement(award, "OWN")
        own_addr = ET.SubElement(own, "Address")
        owner = gaeb_header.get("owner") if isinstance(gaeb_header.get("owner"), dict) else {}
        for tag, fallback in (("Name1", "-"), ("Street", "-"), ("PCode", "-"), ("City", "-")):
            ET.SubElement(own_addr, tag).text = (str(owner.get(tag) or "").strip() or fallback)[:60]
    if dp_code in ("84", "85", "86"):
        ctr = ET.SubElement(award, "CTR")
        addr = ET.SubElement(ctr, "Address")
        ET.SubElement(addr, "Name1").text = (contractor_name.strip() or "OpenConstructionERP")[:40]
        ET.SubElement(addr, "Street").text = "-"
        ET.SubElement(addr, "PCode").text = "-"
        ET.SubElement(addr, "City").text = "-"
        ET.SubElement(ctr, "CntryType").text = "Other"

    # BoQ - @ID is a required xs:ID (NCName: must not start with a digit), so
    # we mint an internal handle. The OZ never goes in @ID.
    boq_el = ET.SubElement(award, "BoQ", ID=f"oeBoQ{uuid.uuid4().hex[:12]}")

    # ── BoQInfo. X84 restricts it to Name, BoQBkdn, Totals, QtyDetermInfo;
    # X83 additionally allows LblBoQ, Date, OutlCompl. Emit the phase subset.
    boq_info = ET.SubElement(boq_el, "BoQInfo")
    ET.SubElement(boq_info, "Name").text = (boq_data.name or "")[:20]
    if trace is not None:
        trace.append(
            {
                "type": "boq",
                "name": (boq_data.name or "")[:20],
                "project_name": (project_name or "")[:60],
                "priced": is_priced,
            }
        )
    if full_text:
        ET.SubElement(boq_info, "LblBoQ").text = (project_name or boq_data.name or "")[:60]
        ET.SubElement(boq_info, "Date").text = today
        # OutlCompl is a closed enum (AllTxt / OutTxt / DetailTxt).
        ET.SubElement(boq_info, "OutlCompl").text = "AllTxt"
    # BoQBkdn (OZ-Maske): two BoQLevel parts + the Item part. Required
    # (minOccurs=1); a reader uses it to render the OZ. Schema order places
    # BoQBkdn before Totals.
    for _bk_type, _bk_len in (("BoQLevel", "2"), ("BoQLevel", "2"), ("Item", "4")):
        bkdn = ET.SubElement(boq_info, "BoQBkdn")
        ET.SubElement(bkdn, "Type").text = _bk_type
        ET.SubElement(bkdn, "Length").text = _bk_len
        ET.SubElement(bkdn, "Num").text = "Yes"

    # ── BoQBody (root level) ───────────────────────────────────────────────
    boq_body = ET.SubElement(boq_el, "BoQBody")

    def _fmt_price(value: Any) -> str:
        """Format a monetary value for GAEB XML (always 2 decimals).

        Uses Decimal throughout so string inputs like "12.345" keep their
        exact representation before rounding, avoiding the float-precision
        drift that ``f"{float(value):.2f}"`` introduces on large totals.
        """
        from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

        if value is None or value == "":
            return "0.00"
        try:
            if isinstance(value, Decimal):
                d = value
            else:
                d = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            return "0.00"
        if not d.is_finite():
            return "0.00"
        return str(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def _to_dec(value: Any) -> "Decimal | None":  # noqa: F821
        """Best-effort Decimal coercion; ``None`` when not finite/parseable."""
        from decimal import Decimal, InvalidOperation

        if value is None or value == "":
            return None
        try:
            d = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            return None
        return d if d.is_finite() else None

    def _gaeb_line_prices(qty: Any, unit_rate: Any, total: Any) -> tuple[str, str, str]:
        """Return schema-valid ``(Qty, UP, IT)`` strings for one Item.

        GAEB DA XML 3.3 types: ``Qty`` is ``tgDecimal_11_3`` (3 dp), ``UP``
        is ``tgDecimal_13_3`` (3 dp), ``IT`` is ``tgDecimal_13_2`` (2 dp).
        The line invariant ``IT = round(Qty x UP, 2)`` must hold at the
        EXPORTED precision so a consumer (or a re-import) recomputing
        ``Qty x UP`` lands exactly on the declared ``IT``.

        Strategy: round ``Qty`` to 3 dp first (the value we actually write),
        write the stored unit rate as ``UP`` at 3 dp, then recompute
        ``IT = round(Qty_3dp x UP_3dp, 2)``. The unit price is the binding
        figure of a bid (VOB/A 16c: it governs when it and the total disagree),
        so a quantity measured to more than 3 dp moves the line total, never
        the rate. ``UP`` is derived from ``IT / Qty`` only when no rate is
        stored. When ``Qty`` is zero/absent we keep the stored unit rate and
        total (no division possible) so no value is invented.
        """
        from decimal import ROUND_HALF_UP, Decimal

        q = _to_dec(qty)
        it_stored = _to_dec(total)
        ur = _to_dec(unit_rate)

        q3 = Decimal("0.001")
        c2 = Decimal("0.01")

        if q is not None and q != 0:
            q_emit = q.quantize(q3, rounding=ROUND_HALF_UP)
            if ur is not None:
                up = ur.quantize(q3, rounding=ROUND_HALF_UP)
            elif q_emit != 0 and it_stored is not None:
                up = (it_stored / q_emit).quantize(q3, rounding=ROUND_HALF_UP)
            else:
                up = Decimal("0.000")
            it = (q_emit * up).quantize(c2, rounding=ROUND_HALF_UP)
            return (str(q_emit), str(up), str(it))

        # No usable quantity → cannot enforce the multiplicative invariant;
        # emit qty 0, the stored unit rate (3 dp) and stored total (2 dp).
        up_fallback = str(ur.quantize(q3, rounding=ROUND_HALF_UP)) if ur is not None else "0.000"
        it_fallback = str(it_stored.quantize(c2, rounding=ROUND_HALF_UP)) if it_stored is not None else "0.00"
        return ("0.000", up_fallback, it_fallback)

    def _mint_id(prefix: str) -> str:
        """Mint a valid xs:ID (NCName) handle - never the OZ.

        xs:ID forbids a leading digit, so the OZ (which usually starts with a
        digit) can never be an ID. We emit an opaque, unique handle instead;
        the importer reads the OZ from RNoPart, not from @ID.
        """
        return f"{prefix}{uuid.uuid4().hex[:16]}"

    _RNOPART_OK = _re.compile(r"^[A-Za-z0-9_]{1,14}$")
    _NCNAME = _re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
    _GAEB_SHORT_TEXT_MAX = 70

    def _rnopart(segment: str, depth: int) -> str:
        """Coerce one OZ segment into a valid ``tgRNoPart`` token.

        ``tgRNoPart`` is ``(_|[0-9]|[A-Z]|[a-z]){1,14}`` - letters, digits,
        underscore, 1..14 chars, no dots. A dotted OZ is carried per-level
        (one segment per BoQCtgy / Item), so a single segment normally fits.
        Any stray character is replaced with ``_`` and the result truncated;
        an empty segment falls back to a depth-stable placeholder so the
        attribute (which is required) is always present and unique per level.
        """
        seg = (segment or "").strip().replace(".", "_")
        seg = _re.sub(r"[^A-Za-z0-9_]", "_", seg)[:14]
        if not seg:
            seg = f"p{depth}"
        return seg

    def _leaf_segment(ordinal: str, parent_ordinal: str) -> str:
        """Return the leaf OZ segment of ``ordinal`` relative to its parent.

        When ``ordinal`` starts with ``parent_ordinal`` + a dot, the leaf is
        the remainder (so the per-level RNoPart chain re-joins to the
        original dotted OZ on import). Otherwise the last dotted component is
        used as a best effort. Pure-dotted ordinals therefore round-trip; a
        flat ordinal stays intact.
        """
        ordinal = (ordinal or "").strip()
        parent_ordinal = (parent_ordinal or "").strip()
        if parent_ordinal and ordinal.startswith(parent_ordinal + "."):
            return ordinal[len(parent_ordinal) + 1 :]
        if "." in ordinal and not parent_ordinal:
            # Top-level item with a dotted ordinal and no section parent:
            # keep the whole ordinal as the segment so it is not silently
            # split (RNoPart allows no dots, so collapse them to underscore
            # via _rnopart, preserving uniqueness).
            return ordinal
        return ordinal.rsplit(".", 1)[-1] if "." in ordinal else ordinal

    def _set_ml_text(parent: ET.Element, tag: str, text: str) -> ET.Element:
        """Append a ``tgMLText`` element (``<tag><p><span>text</span></p>``).

        Used for ``LblTx`` (category label). The schema models multi-line
        text as ``p`` paragraphs of ``span`` runs - a bare text child is not
        valid, so we always wrap.
        """
        el = ET.SubElement(parent, tag)
        for line in (text or "").split("\n"):
            p = ET.SubElement(el, "p")
            span = ET.SubElement(p, "span")
            span.text = line
        if not (text or "").strip():
            # Guarantee at least one empty <p><span/> so the element is well
            # formed even for a blank label.
            if len(el) == 0:
                p = ET.SubElement(el, "p")
                ET.SubElement(p, "span")
        return el

    def _set_description(item: ET.Element, text: str, short_text: str = "", image: Any = None) -> None:
        """Append a schema-valid ``Description`` block to an Item / MarkupItem.

        ``Description / CompleteText / DetailTxt``. In X83 the ``DetailTxt``
        carries the long text as ``Text`` (``tgFTextTC``: ``p`` of ``span``),
        one paragraph per source line. In X84 the schema restricts
        ``DetailTxt`` to ``TextComplement`` only (the long text lives in the
        paired X83), so we emit an empty ``DetailTxt`` - valid, and the
        priced phase intentionally does not restate the specification text.
        """
        desc = ET.SubElement(item, "Description")
        complete = ET.SubElement(desc, "CompleteText")
        detail = ET.SubElement(complete, "DetailTxt")
        if full_text:
            text_el = ET.SubElement(detail, "Text")
            for line in (text or "").split("\n"):
                p = ET.SubElement(text_el, "p")
                span = ET.SubElement(p, "span")
                span.text = line
            if image is not None:
                ET.SubElement(
                    ET.SubElement(text_el, "p"),
                    "image",
                    Name=image[0],
                    Type=image[1].mime.split("/")[-1].upper(),
                ).text = base64.b64encode(image[1].data).decode("ascii")
        # The Kurztext travels in both phases, so a returned bid keeps its names.
        short = " ".join((short_text or "").split())[:_GAEB_SHORT_TEXT_MAX]
        if short:
            outline = ET.SubElement(complete, "OutlineText")
            outl_txt = ET.SubElement(outline, "OutlTxt")
            text_outl = ET.SubElement(outl_txt, "TextOutlTxt")
            p = ET.SubElement(text_outl, "p")
            ET.SubElement(p, "span").text = short

    def _unit_was_invented(pos: Any) -> bool:
        """True when this row's unit was guessed at import, not read from a file.

        A GAEB import records the source's own ``<QU>`` in
        ``metadata['gaeb_unit_original']``, writing the empty string when the
        file stated nothing - which an X84 item always does, since the unit
        lives on the paired X83. The importer then guesses a unit so the row
        can be stored at all, and that guess is indistinguishable from a
        stated unit everywhere downstream. Writing it into an outgoing file
        would turn our guess into somebody else's fact, so a row whose
        original was empty is exported with no ``QU`` at all, which is what
        the source actually said.

        The distinction is membership, not truthiness, and an absent key is
        not a claim about where the row came from. It says only that no file
        statement stands behind the unit this row carries now, which happens
        two ways: nothing was ever imported (manual entry, Excel, an older
        row), or a GAEB row was imported and somebody has since changed the
        unit to a different one, at which point ``update_position`` retires
        the recorded ``<QU>`` because it no longer describes the value being
        exported. Re-submitting the same unit changes nothing and keeps the
        claim. Both shapes export their unit, which is right for both, and
        row origin is carried by ``Position.source`` rather than by this key.
        Testing with ``.get()`` would conflate absent with empty and start
        stripping the unit from every hand-built BOQ we export.
        """
        meta = getattr(pos, "metadata_", None)
        if not isinstance(meta, dict):
            meta = getattr(pos, "metadata", None)
        if not isinstance(meta, dict) or "gaeb_unit_original" not in meta:
            return False
        return not str(meta["gaeb_unit_original"] or "").strip()

    # ── X84 Nebenangebot (alternate-bid) rationale ─────────────────────────
    # The GAEB 3.3 schema has no <BoQBkUp>/<Recommendation> elements - the
    # previous code invented them, which fails XSD validation and silently
    # drops the data on any conformant re-import. A plain X84 is a
    # Hauptangebot (Angebotsabgabe per GAEB DA84) and carries NO alternate
    # markers; only an explicit ``bid_type="alternate"`` writes the rationale
    # of flagged positions, as a schema-valid <BidComm> (Bieter Kommentar) -
    # the element the X84 Item provides for bidder-side remarks, so the
    # information survives a round-trip in a real GAEB field.
    is_alternate_bid = is_priced and bid_type == "alternate"

    def _alt_rationale_lines(pos: Any) -> list[str]:
        meta = getattr(pos, "metadata", None) or {}
        if not isinstance(meta, dict):
            return []
        reason = str(meta.get("alt_markup_reason") or "").strip()
        parent_ref = str(meta.get("alt_parent_ref") or "").strip()
        lines: list[str] = []
        if parent_ref:
            lines.append(f"Nebenangebot zu Position {parent_ref}")
        if reason:
            lines.append(reason)
        return lines

    def _pos_meta(pos: Any) -> dict[str, Any]:
        meta = getattr(pos, "metadata_", None)
        if not isinstance(meta, dict):
            meta = getattr(pos, "metadata", None)
        return meta if isinstance(meta, dict) else {}

    used_ids: set[str] = set()
    # Written IT minus the stored total per line: the Totals of the file must add
    # up to the ITs it states, which move when a quantity is rounded to 3 dp.
    it_delta: dict[int, Decimal] = {}

    def _summed_delta(positions: Sequence[Any]) -> Decimal:
        return sum(
            (it_delta.get(id(p), Decimal("0")) for p in positions if not is_excluded_from_total(p)), Decimal("0")
        )

    def _source_id(meta: dict[str, Any], prefix: str) -> str:
        """The element ID the source file used, when still a free valid xs:ID."""
        candidate = str(meta.get("gaeb_id") or "").strip()
        if candidate and _NCNAME.match(candidate) and candidate not in used_ids:
            used_ids.add(candidate)
            return candidate
        minted = _mint_id(prefix)
        used_ids.add(minted)
        return minted

    def _unit_for_export(pos: Any) -> str:
        """The ``QU`` to write: the file's own unit string while it still holds."""
        original = str(_pos_meta(pos).get("gaeb_unit_original") or "").strip()
        if original:
            return original[:GAEB_QU_MAX_CHARS]
        return to_gaeb_qu(pos.unit)

    def _emit_item(
        parent_list: ET.Element,
        pos: Any,
        parent_ordinal: str,
        ctgy_part: str = "",
        *,
        leaf_override: str | None = None,
        oz_override: str | None = None,
    ) -> None:
        """Write one schema-valid ``Item`` into an ``Itemlist``.

        Phase-correct element set:
        - X83 (unpriced): ``Provis``, ``Qty``, ``QU``, ``Description`` (UP/IT
          are forbidden by the X83 schema - it is the tender request).
        - X84 (priced): ``Provis``, ``Qty``, ``QU``, ``UP``, ``IT``,
          ``Description`` with the Kurztext, so the returned bid keeps units
          and names on any re-import.

        ``QU`` is the source file's own unit string while it still holds, and
        is left out when the unit was only guessed at import.

        The OZ leaf goes in ``@RNoPart``; ``@ID`` is an opaque xs:ID handle.
        """
        meta = _pos_meta(pos)
        leaf = (
            leaf_override
            if leaf_override is not None
            else _leaf_segment(str(getattr(pos, "ordinal", "") or ""), parent_ordinal)
        )
        item = ET.SubElement(
            parent_list,
            "Item",
            ID=_source_id(meta, "oeItem"),
            RNoPart=_rnopart(leaf, 9),
        )
        provis = str(meta.get("gaeb_provis") or "").strip()
        extras = ItemExtras()
        write_flags(item, meta, dp_code, extras, provis=provis if provis in ("WithTotal", "WithoutTotal") else "")
        qty_s, up_s, it_s = _gaeb_line_prices(pos.quantity, pos.unit_rate, pos.total)
        it_delta[id(pos)] = Decimal(it_s) - (_to_dec(pos.total) or Decimal("0"))
        qty_open = write_quantity_marker(item, meta, dp_code, extras)
        if not (qty_open and dp_code == "83"):
            ET.SubElement(item, "Qty").text = qty_s
        write_qty_split(item, meta, dp_code, qty_s, extras)
        qu_written: str | None = None
        if not _unit_was_invented(pos):
            unit_text = _unit_for_export(pos) or None
            if unit_text and dp_code == "84":
                # The published bid schema has no QU: the unit lives in the call for bids.
                extras.dropped.append(("QU", "not_in_phase"))
            elif unit_text:
                qu_written = unit_text
                ET.SubElement(item, "QU").text = qu_written
        if qu_written is None and dp_code != "84":
            # Every phase but the bid requires QU; an empty one is valid and states no unit.
            ET.SubElement(item, "QU")
        if dp_code != "84":
            # GAEB 3.3 links an item to model elements through a catalogue of type BIM.
            for guid in ifc_global_ids(getattr(pos, "cad_element_ids", None)):
                assign = ET.SubElement(item, "CtlgAssign")
                ET.SubElement(assign, "CtlgID").text = BIM_CTLG_ID
                ET.SubElement(assign, "CtlgCode").text = guid
                bim_linked[0] = True
        if is_priced:
            ET.SubElement(item, "UP").text = up_s
            write_unit_price_components(item, meta, up_s, extras)
            write_discount(item, meta, up_s, it_s, extras)
            ET.SubElement(item, "IT").text = it_s
        pos_id = str(getattr(pos, "id", "") or "")
        image, image_status = None, None
        if getattr(pos, "image_document_id", None):
            blob = images.get(pos_id) if images is not None else None
            if images is None:
                image_status = "not_requested"
            elif not full_text:
                image_status = "phase_not_allowed"
            elif blob is None:
                image_status = "missing"
            else:
                image, image_status = (f"{pos.image_document_id}", blob), "written"
        if trace is not None:
            trace.append(
                {
                    "type": "item",
                    "id": pos_id,
                    **({"image": image_status} if image_status else {}),
                    "oz": oz_override
                    if oz_override is not None
                    else ".".join(p for p in (ctgy_part, item.get("RNoPart") or "") if p),
                    "qty": qty_s,
                    "up": up_s if is_priced else None,
                    "it": it_s if is_priced else None,
                    "qu": qu_written,
                    "text_written": full_text,
                }
            )
        # AI Act art. 50(2): a row a model produced carries a parsable
        # ``[AI-GENERATED source=...]`` line. X83 has room for it in the long
        # text; X84 restricts DetailTxt, so it goes into the optional BidComm.
        ai_src = ai_origin(pos)
        ai_line = ai_mark_text(ai_src) if ai_src else None
        drawing_text = drawing_export_text(pos)
        drawing_line = f"Drawing: {drawing_text}" if drawing_text else None
        short_text = str(getattr(pos, "description", "") or "")
        long_text = str(meta.get("gaeb_long_text") or "").strip()
        description = long_text or short_text
        if ai_line and full_text:
            description = f"{description}\n{ai_line}"
        if drawing_line and full_text:
            description = f"{description}\n{drawing_line}"
        _set_description(item, description, short_text if (full_text and long_text) else "", image)
        if not full_text and short_text.strip():
            # The bid's Description holds only DetailTxt; the Kurztext stays in the X83.
            extras.dropped.append(("OutlineText", "not_in_phase"))
        # Schema order: BidComm follows Description in the X84 Item.
        comm_lines = _alt_rationale_lines(pos) if is_alternate_bid else []
        if ai_line and not full_text:
            comm_lines = [*comm_lines, ai_line]
        if drawing_line and not full_text:
            comm_lines = [*comm_lines, drawing_line]
        if comm_lines:
            _set_ml_text(item, "BidComm", "\n".join(comm_lines))
        write_quantity_determination(item, meta, qty_s, extras)
        extras.dropped.extend(unwritten_kept_tags(meta, extras, dp_code))
        if trace is not None and (extras.written or extras.dropped):
            trace[-1]["extras_written"] = list(extras.written)
            trace[-1]["extras_dropped"] = [list(d) for d in extras.dropped]

    def _emit_markup_item(parent_list: ET.Element, m: Any, idx: int, base: Decimal) -> None:
        """Write one priced ``MarkupItem`` (Zuschlagsposition) into an Itemlist.

        Order per ``tgMarkupItem`` (X84): ITMarkup (base), Markup (percent),
        IT (amount), Description. Carries the surcharge money so it is never
        silently lost on export (the FA "silent money loss on export"
        finding).

        ``base`` is the REAL base this markup was computed on, supplied by the
        caller per the markup's ``apply_to`` (direct cost only, or direct cost
        plus preceding markups for cumulative/subtotal lines). Emitting
        ``direct_cost`` for every markup misrepresented a tax-on-subtotal line
        so a GAEB import -> export round-trip no longer reproduced the file
        (the markup base fidelity finding); the per-markup base fixes that.
        """
        from decimal import ROUND_HALF_UP

        mk = ET.SubElement(
            parent_list,
            "MarkupItem",
            ID=_mint_id("oeMarkup"),
            RNoPart=_rnopart(f"Z{idx}", 9),
        )
        if dp_code != "84":
            # The base is stated in ITMarkup, so the surcharge applies to what it names.
            ET.SubElement(mk, "MarkupType").text = "AllInCat"
        ET.SubElement(mk, "ITMarkup").text = _fmt_price(base)
        pct = getattr(m, "percentage", 0) or 0
        if pct or dp_code == "86":
            pct_dec = _to_dec(pct)
            ET.SubElement(mk, "Markup").text = str(
                pct_dec.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP) if pct_dec is not None else Decimal("0")
            )
        ET.SubElement(mk, "IT").text = _fmt_price(getattr(m, "amount", 0))
        _set_description(mk, str(getattr(m, "name", "") or "Markup"))
        if trace is not None:
            pct_el = mk.find("Markup")
            trace.append(
                {
                    "type": "markup",
                    "id": str(getattr(m, "id", "") or ""),
                    "name": str(getattr(m, "name", "") or ""),
                    "pct": pct_el.text if pct_el is not None else None,
                    "it": _fmt_price(getattr(m, "amount", 0)),
                }
            )

    def _markup_base_for(m: Any, running_subtotal: Decimal) -> Decimal:
        """Resolve a markup's real base, mirroring ``_calculate_markup_amounts``.

        ``cumulative`` / ``subtotal`` markups base on direct cost plus the sum
        of preceding markup amounts (``running_subtotal`` already carries
        ``direct_cost`` as its seed); ``direct_cost`` markups base on the
        direct-cost subtotal alone.
        """
        # A bill with charges on the final price states the base of every line.
        stated = _to_dec(getattr(m, "base", None))
        if stated is not None:
            return stated
        apply_to = str(getattr(m, "apply_to", "") or "direct_cost").lower()
        direct = _to_dec(boq_data.direct_cost) or Decimal("0")
        if apply_to in ("cumulative", "subtotal"):
            return running_subtotal
        return direct

    def _emit_category_totals(ctgy: ET.Element, subtotal: Any) -> None:
        """Append the per-category ``Totals`` (REQUIRED by the X84 BoQCtgy)."""
        sec_totals = ET.SubElement(ctgy, "Totals")
        ET.SubElement(sec_totals, "Total").text = _fmt_price(subtotal)

    active_markups = [m for m in boq_data.markups if getattr(m, "is_active", True)]

    # ── Body layout. ``tgBoQBody`` is a CHOICE: a BoQBody holds EITHER a list
    # of categories (BoQCtgy) OR a single Itemlist - never both. So when the
    # LV has sections we keep the root a pure category list and route ungrouped
    # positions / markups into their own categories; when it is flat we use a
    # single root Itemlist.
    use_categories = bool(boq_data.sections)

    from app.modules.boq.gaeb_common import append_bkdn, is_excluded_from_total, plan_oz_layout, write_oz_body

    all_items = [p for sec in boq_data.sections for p in sec.positions] + list(boq_data.positions)
    # An Indexposition (01.0010.A) goes out as RNoPart 0010 + RNoIndex A, so the
    # bid answers the OZ of the call for bids instead of a rewritten 0010_A.
    pos_key: dict[int, str] = {}
    index_of = {
        str(getattr(p, "ordinal", "") or ""): str(_pos_meta(p).get("gaeb_rno_index") or "")
        for p in all_items
        if _pos_meta(p).get("gaeb_rno_index")
    }
    tree_layout = (
        plan_oz_layout((str(getattr(p, "ordinal", "") or "") for p in all_items), index_of=index_of)
        if all_items
        else None
    )
    use_tree = use_categories and tree_layout is not None and tree_layout.depth >= 2 and bool(tree_layout.accepted)
    # Lines whose OZ the mask cannot hold (another depth, a duplicate, punctuation)
    # go into one extra category at the bill's depth: the sections stay nested and
    # the fidelity report names every rewritten OZ (changed_identifier).
    rest_oz: dict[str, str] = {}
    rest_top = ""
    if use_tree and tree_layout.rejected:
        rest_items = [p for p in all_items if str(getattr(p, "ordinal", "") or "").strip() not in tree_layout.accepted]
        depth = tree_layout.depth
        tops = {segs[0] for segs in tree_layout.accepted.values()}
        if tree_layout.numeric[0]:
            rest_top = str(max((int(t) for t in tops), default=0) + 1).zfill(tree_layout.lengths[0])
        else:
            rest_top = next(c for c in ("U", "X", "Y", "Z", "UU", "XX") if c not in tops)
        tree_layout.lengths[0] = min(14, max(tree_layout.lengths[0], len(rest_top)))
        prefix = [rest_top] + [
            "1".zfill(tree_layout.lengths[lvl]) if tree_layout.numeric[lvl] else "A" for lvl in range(1, depth - 1)
        ]
        used_leaves: set[str] = set()
        for n, pos in enumerate(rest_items, start=1):
            raw = str(getattr(pos, "ordinal", "") or "").strip()
            leaf = _rnopart(raw.rsplit(".", 1)[-1], depth) if raw else ""
            if not leaf or leaf in used_leaves or (tree_layout.numeric[-1] and not leaf.isdigit()):
                seq = n
                while (leaf := str(seq).zfill(tree_layout.lengths[-1])) in used_leaves:
                    seq += 1
            used_leaves.add(leaf)
            tree_layout.lengths[-1] = min(14, max(tree_layout.lengths[-1], len(leaf)))
            key = f"\x00rest{n}"
            tree_layout.accepted[key] = [*prefix, leaf]
            rest_oz[key] = ".".join([*prefix, leaf])
            pos_key[id(pos)] = key
    if use_tree:
        # The mask widths the source file declared (when known) win over narrower ones.
        source_mask: list[int] = []
        for pos in all_items:
            mask = _pos_meta(pos).get("gaeb_oz_mask")
            if isinstance(mask, list) and len(mask) >= tree_layout.depth:
                source_mask = [int(w) for w in mask if str(w).isdigit()]
                break
        for level in range(tree_layout.depth):
            width = tree_layout.lengths[level]
            if level < len(source_mask):
                width = max(width, source_mask[level])
            tree_layout.lengths[level] = width
        # GAEB DA XML 3.3 (rules for BoQBkdn / BoQInfo): every part of the OZ
        # together at most 14 characters, an index exactly 1, at most 5 levels
        # above the item. A mask that breaks them is not written; the bill goes
        # out in flat categories and the fidelity report says why.
        mask_total = sum(tree_layout.lengths) + tree_layout.index_length
        mask_problem: dict[str, Any] | None = None
        if tree_layout.index and tree_layout.index_length != 1:
            mask_problem = {"rule": "index_length", "limit": "1", "written": str(tree_layout.index_length)}
        elif mask_total > 14:
            mask_problem = {"rule": "total_length", "limit": "14", "written": str(mask_total)}
        elif tree_layout.depth - 1 > 5:
            mask_problem = {"rule": "levels", "limit": "5", "written": str(tree_layout.depth - 1)}
        if mask_problem is not None:
            use_tree = False
            rest_oz.clear()
            if trace is not None:
                trace.append({"type": "oz_mask", **mask_problem})
    if use_tree:
        # Mirror the source LV: one BoQCtgy per OZ level, labels and IDs from
        # the section rows.
        sections_by_oz = {str(getattr(sec, "ordinal", "") or ""): sec for sec in boq_data.sections}
        for old in boq_info.findall("BoQBkdn"):
            boq_info.remove(old)
        append_bkdn(boq_info, tree_layout)

        def _open_ctgy(ctgy: ET.Element, path: list[str], _under: list[Any]) -> None:
            sec = sections_by_oz.get(".".join(path))
            if sec is not None:
                ctgy.set("ID", _source_id(_pos_meta(sec), "oeCtgy"))
            if full_text:
                label = str(getattr(sec, "description", "") or "") if sec is not None else ""
                if not label and rest_oz and path == [rest_top]:
                    label = "Ungrouped Positions"
                _set_ml_text(ctgy, "LblTx", label or ".".join(path))

        def _close_ctgy(ctgy: ET.Element, _path: list[str], under: list[Any]) -> None:
            if is_priced:
                # A Bedarfsposition ohne Gesamtbetrag is priced but never summed.
                subtotal = sum(
                    (_to_dec(getattr(p, "total", 0)) or Decimal("0") for p in under if not is_excluded_from_total(p)),
                    Decimal("0"),
                )
                _emit_category_totals(ctgy, subtotal + _summed_delta(under))

        def _tree_item(itemlist: ET.Element, leaf: str, ordinal: str, pos: Any) -> None:
            _emit_item(itemlist, pos, "", leaf_override=leaf, oz_override=rest_oz.get(ordinal, ordinal))

        placed = [(pos_key.get(id(p)) or str(getattr(p, "ordinal", "") or "").strip(), p) for p in all_items]
        write_oz_body(
            boq_body,
            tree_layout,
            [pair for pair in placed if pair[0] not in rest_oz] + [pair for pair in placed if pair[0] in rest_oz],
            emit_item=_tree_item,
            open_category=_open_ctgy,
            close_category=_close_ctgy,
        )
        if is_priced and active_markups:
            mk_ctgy = ET.SubElement(boq_body, "BoQCtgy", ID=_mint_id("oeCtgy"), RNoPart=_rnopart("Z", 0))
            if full_text:
                _set_ml_text(mk_ctgy, "LblTx", "Markups")
            mk_body = ET.SubElement(mk_ctgy, "BoQBody")
            mk_list = ET.SubElement(mk_body, "Itemlist")
            running_subtotal = _to_dec(boq_data.direct_cost) or Decimal("0")
            for idx, m in enumerate(active_markups, start=1):
                base = _markup_base_for(m, running_subtotal)
                _emit_markup_item(mk_list, m, idx, base)
                running_subtotal += _to_dec(getattr(m, "amount", 0)) or Decimal("0")
            _emit_category_totals(
                mk_ctgy,
                sum((_to_dec(getattr(m, "amount", 0)) or Decimal("0") for m in active_markups), Decimal("0")),
            )
    elif use_categories:
        # Sections → BoQCtgy (nested BoQBody / Itemlist). X84 BoQCtgy has no
        # LblTx (label only exists in X83) but REQUIRES a Totals child.
        for section in boq_data.sections:
            sec_ordinal = str(getattr(section, "ordinal", "") or "")
            ctgy = ET.SubElement(
                boq_body,
                "BoQCtgy",
                ID=_mint_id("oeCtgy"),
                RNoPart=_rnopart(_leaf_segment(sec_ordinal, ""), 0),
            )
            if full_text:
                _set_ml_text(ctgy, "LblTx", section.description or sec_ordinal)
            ctgy_body = ET.SubElement(ctgy, "BoQBody")
            if section.positions:
                itemlist = ET.SubElement(ctgy_body, "Itemlist")
                for pos in section.positions:
                    _emit_item(itemlist, pos, sec_ordinal, ctgy.get("RNoPart") or "")
            if is_priced:
                subtotal = _to_dec(getattr(section, "subtotal", None))
                if subtotal is None:
                    subtotal = sum(
                        (
                            _to_dec(getattr(p, "total", 0)) or Decimal("0")
                            for p in section.positions
                            if not is_excluded_from_total(p)
                        ),
                        Decimal("0"),
                    )
                _emit_category_totals(ctgy, subtotal + _summed_delta(section.positions))

        # Ungrouped positions → their own category (so the root stays a pure
        # category list). Kept distinct from sections; no label needed.
        if boq_data.positions:
            ung = ET.SubElement(boq_body, "BoQCtgy", ID=_mint_id("oeCtgy"), RNoPart=_rnopart("U", 0))
            if full_text:
                _set_ml_text(ung, "LblTx", "Ungrouped Positions")
            ung_body = ET.SubElement(ung, "BoQBody")
            ung_list = ET.SubElement(ung_body, "Itemlist")
            for pos in boq_data.positions:
                _emit_item(ung_list, pos, "", "U")
            if is_priced:
                ung_sub = sum(
                    (
                        _to_dec(getattr(p, "total", 0)) or Decimal("0")
                        for p in boq_data.positions
                        if not is_excluded_from_total(p)
                    ),
                    Decimal("0"),
                ) + _summed_delta(boq_data.positions)
                _emit_category_totals(ung, ung_sub)

        # Markups → their own category (priced phase only).
        if is_priced and active_markups:
            mk_ctgy = ET.SubElement(boq_body, "BoQCtgy", ID=_mint_id("oeCtgy"), RNoPart=_rnopart("Z", 0))
            if full_text:
                _set_ml_text(mk_ctgy, "LblTx", "Markups")
            mk_body = ET.SubElement(mk_ctgy, "BoQBody")
            mk_list = ET.SubElement(mk_body, "Itemlist")
            running_subtotal = _to_dec(boq_data.direct_cost) or Decimal("0")
            for idx, m in enumerate(active_markups, start=1):
                base = _markup_base_for(m, running_subtotal)
                _emit_markup_item(mk_list, m, idx, base)
                running_subtotal += _to_dec(getattr(m, "amount", 0)) or Decimal("0")
            mk_total = sum(
                (_to_dec(getattr(m, "amount", 0)) or Decimal("0") for m in active_markups),
                Decimal("0"),
            )
            _emit_category_totals(mk_ctgy, mk_total)
    else:
        # Flat LV: a single root Itemlist holding the items, then any priced
        # MarkupItems (both are valid Itemlist children).
        root_itemlist = ET.SubElement(boq_body, "Itemlist")
        for pos in boq_data.positions:
            _emit_item(root_itemlist, pos, "")
        if is_priced and active_markups:
            running_subtotal = _to_dec(boq_data.direct_cost) or Decimal("0")
            for idx, m in enumerate(active_markups, start=1):
                base = _markup_base_for(m, running_subtotal)
                _emit_markup_item(root_itemlist, m, idx, base)
                running_subtotal += _to_dec(getattr(m, "amount", 0)) or Decimal("0")

    # The price-component declaration of the source bill (X83 / X86), after the OZ mask.
    if full_text:
        bkdn_at = max((i for i, el in enumerate(boq_info) if el.tag == "BoQBkdn"), default=-1) + 1
        write_up_comp_info(boq_info, up_comp_info(gaeb_header), dp_code, bkdn_at)

    # ── BoQInfo / Totals (reconciliation), priced phase only ───────────────
    # The X84 schema places <Totals> as the last child of <BoQInfo> (the X83
    # schema forbids it - the request is unpriced). Total = sum of item ITs
    # (direct cost); TotalNet = the same total with the tax taken back out.
    #
    # TotalNet used to carry ``net_total`` unchanged, and this comment called
    # that "the markup-inclusive net total" as though it were a choice. It is
    # not one. ``net_total`` is the direct cost plus every active markup, and a
    # VAT line is one markup among the others, so the figure is tax-inclusive:
    # the field docstring in schemas.py says so, the editor screen says so by
    # computing its own Net Total with the tax markups filtered out, and
    # 906bd78cc already took the tax back out of the PDF exports for exactly
    # this reason. GAEB is a German exchange format, Netto there excludes VAT,
    # so a reader who trusted the label read a bill short by the whole tax.
    # This is that same decision applied to the site the PDF fix did not reach,
    # through the same helper rather than a second copy of the arithmetic,
    # because it was two copies that disagreed which produced the defect.
    if is_priced:
        from app.modules.boq.pdf_export import _tax_split

        _, _, subtotal_excluding_tax, _ = _tax_split(boq_data)
        line_delta = _summed_delta(all_items)
        totals_el = ET.SubElement(boq_info, "Totals")
        ET.SubElement(totals_el, "Total").text = _fmt_price(
            (_to_dec(boq_data.direct_cost) or Decimal("0")) + line_delta
        )
        ET.SubElement(totals_el, "TotalNet").text = _fmt_price(subtotal_excluding_tax + line_delta)

    if bim_linked[0]:
        append_bim_catalogue(boq_info)

    # ── Serialize to XML string ───────────────────────────────────────────
    # The provenance line is an XML COMMENT - every conformant parser (and
    # our own defusedxml import path, and the XSD validator) discards it, so
    # it never reaches the data model or breaks validation; it only travels
    # with the file at rest.
    xml_declaration = '<?xml version="1.0" encoding="UTF-8"?>\n'
    xml_provenance = f"<!-- OpenConstructionERP · DataDrivenConstruction · {_xtok_gaeb} -->\n"
    # A control character pasted into a description (a vertical tab from a
    # spreadsheet) is illegal in XML 1.0 even escaped, and ElementTree writes
    # it raw: the file would not parse anywhere, our own import included.
    from app.modules.boq.gaeb_common import strip_xml_control_chars

    strip_xml_control_chars(gaeb)
    xml_body = ET.tostring(gaeb, encoding="unicode", xml_declaration=False)
    return xml_declaration + xml_provenance + xml_body


# ── Import (CSV / Excel) ──────────────────────────────────────────────────────

logger = logging.getLogger(__name__)

# Column headers are read through the Excel importer's language-tagged table
# (``importers/excel.py``), so the legacy ``/import/excel/`` and the smart
# import's direct path read the same headers ``/import/auto/`` does. This file
# used to keep its own English and German list, so a bill headed in any other
# language imported through ``/import/auto/`` and was refused here.


def _detect_file_format(content_head: bytes) -> Literal["xlsx", "csv", "parquet", "unknown"]:
    """Identify an upload by its magic bytes (BUG-UPLOAD01).

    File extensions are attacker-controlled - a ``.exe`` renamed to ``.xlsx``
    would otherwise be handed to ``openpyxl`` (best case: a parse exception;
    worst case: the bytes get persisted alongside trusted attachments).
    Stdlib only - uses the existing ``app.core.file_signature.detect`` for
    container types and a UTF-8 round-trip to confirm CSV is readable text.

    Returns one of: ``"xlsx"``, ``"csv"``, ``"parquet"``, ``"unknown"``.
    """
    if not content_head:
        return "unknown"
    sig = detect_signature(content_head)
    # XLSX is an OOXML zip: starts with the standard PK\x03\x04 local-file
    # header. ``file_signature.detect`` returns ``"zip"`` for any zip
    # container; we treat that as XLSX here because it's the only zip
    # format the BOQ importer accepts.
    if sig == "zip":
        return "xlsx"
    # Apache Parquet files begin (and end) with the ``PAR1`` magic.
    if content_head[:4] == b"PAR1":
        return "parquet"
    # CSV has no magic - fall back to "is this valid UTF-8 / UTF-8-BOM /
    # latin-1 text?". Reject anything that contains a NUL byte (binary
    # garbage) or fails every common text codec. A short head is enough:
    # a 512-byte sample misclassifies astoundingly rarely on real CSVs.
    if b"\x00" in content_head:
        return "unknown"
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            decoded = content_head.decode(encoding)
        except UnicodeDecodeError:
            continue
        # A CSV header row usually contains at least one ASCII separator
        # (``,;\t|``) within the first kilobyte. A pure binary blob that
        # happens to decode as latin-1 would lack any of those.
        if any(sep in decoded for sep in (",", ";", "\t", "|", "\n")):
            return "csv"
    return "unknown"


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Parse a value to float, returning *default* on failure.

    Handles strings with comma decimal separators (e.g. "1.234,56" → 1234.56).
    """
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return default
    # Handle European-style numbers: "1.234,56" → "1234.56"
    if "," in text and "." in text:
        # Determine which is the decimal separator (last one wins)
        last_comma = text.rfind(",")
        last_dot = text.rfind(".")
        if last_comma > last_dot:
            # Comma is decimal separator: "1.234,56"
            text = text.replace(".", "").replace(",", ".")
        else:
            # Dot is decimal separator: "1,234.56"
            text = text.replace(",", "")
    elif "," in text:
        # Only commas - assume comma is decimal separator: "234,56"
        text = text.replace(",", ".")
    try:
        return float(text)
    except (ValueError, TypeError):
        return default


def _parse_numeric_cell(value: Any) -> tuple[float | None, str | None]:
    """Strict numeric parse for BOQ import (BUG-IMPORT02).

    Returns ``(parsed, error)``. ``error`` is ``None`` on success.
    Empty / ``None`` cells parse to ``0.0`` (the column was simply blank);
    non-empty strings that cannot be coerced surface a row-numbered error
    so callers can return a 400 with row + offending text rather than
    silently zero-filling and crashing later in the rollup.
    """
    return parse_numeric_cell(value)


# ── Round-trip apply (GitHub #360) ────────────────────────────────────────────
#
# Shared by every spreadsheet import path (legacy /import/excel/ and the
# /import/auto/ dispatcher). The pure create/update/delete DECISION lives in
# ``app.modules.boq.roundtrip.diff_import_rows``; the helpers below only turn
# a validated row dict into a service call and enforce the safety rules:
#
#   * a row updates an existing position ONLY when its id belongs to THIS BOQ
#     (the id universe is built solely from ``get_boq_with_positions(boq_id)``);
#   * an update touches ONLY the human-facing columns the flat sheet faithfully
#     round-trips (description / unit / ordinal / quantity / unit_rate) and
#     preserves classification, metadata (resources / variants / custom fields),
#     parent_id and sort_order - so a re-import can never silently corrupt them;
#   * missing positions are deleted ONLY when the caller opts in.


def _prepared_row_to_create(
    boq_id: uuid.UUID,
    pr: Mapping[str, Any],
    parent_id: uuid.UUID | None = None,
    after_position_id: uuid.UUID | None = None,
) -> PositionCreate:
    """Map a validated round-trip row to a ``PositionCreate`` (new position).

    ``parent_id`` carries the section link resolved by the create loop -
    without it every imported row landed flat (parent NULL), so an imported
    GAEB LV kept its section rows but they had zero children and every real
    item fell into the ungrouped bucket. ``after_position_id`` places the row
    straight after the one created before it, see the create loop.
    """
    return PositionCreate(
        boq_id=boq_id,
        parent_id=parent_id,
        after_position_id=after_position_id,
        ordinal=pr["ordinal"],
        description=pr.get("description", "") or "",
        unit=pr["unit"],
        quantity=float(pr.get("quantity", 0.0) or 0.0),
        unit_rate=Decimal(str(pr.get("unit_rate", 0) or 0)),
        classification=pr.get("classification") or {},
        source=pr.get("source", "excel_import"),
        confidence=pr.get("confidence"),
        cad_element_ids=list(pr.get("cad_element_ids") or []),
        metadata=dict(pr.get("metadata") or {}),
    )


# Sentinel distinguishing "row carries no section signal at all" (flat Excel /
# BC3 sheets) from "row explicitly says it is top-level" (a GAEB item outside
# any BoQCtgy carries ``gaeb_section: ""``).
_NO_SECTION_SIGNAL: Any = object()


def _resolve_import_parent(
    pr: Mapping[str, Any],
    section_id_by_ordinal: Mapping[str, uuid.UUID],
    last_section_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Pick the parent for a freshly imported row from the sections before it.

    Importers emit hierarchy top-down (a section row precedes its children),
    so by the time a row is created every ancestor it can name already has an
    id. Three rules, most explicit first:

    * a SECTION that names its parent (``import_parent_section``) nests under it; otherwise
      under the deepest previously created section whose
      dotted ordinal is a proper prefix of its own ("01.02" under "01");
      no such ancestor means top-level;
    * an ITEM that names its enclosing section (the GAEB importer stamps
      ``gaeb_section`` into metadata/classification, the XPWE importer the
      neutral ``import_section`` into metadata) attaches to that section's
      row; an explicitly empty name means top-level;
    * an ITEM with no signal at all (flat Excel / BC3 sheets) attaches to
      the nearest section row above it - exactly how the sheet reads. With
      no section rows in the upload this stays ``None``, so flat imports
      keep their historic behaviour.
    """
    if pr.get("is_section"):
        named = (pr.get("metadata") or {}).get("import_parent_section", _NO_SECTION_SIGNAL)
        if named is not _NO_SECTION_SIGNAL:
            # The reader names the parent chapter itself (BC3 codes are not dotted paths).
            key = str(named or "").strip()
            return section_id_by_ordinal.get(key) if key else None
        parts = [p for p in str(pr.get("ordinal") or "").strip().split(".") if p]
        for cut in range(len(parts) - 1, 0, -1):
            parent = section_id_by_ordinal.get(".".join(parts[:cut]))
            if parent is not None:
                return parent
        return None

    meta = pr.get("metadata") or {}
    cls = pr.get("classification") or {}
    explicit = meta.get("gaeb_section", cls.get("gaeb_section", _NO_SECTION_SIGNAL))
    if explicit is _NO_SECTION_SIGNAL:
        explicit = meta.get("import_section", _NO_SECTION_SIGNAL)
    if explicit is not _NO_SECTION_SIGNAL:
        key = str(explicit or "").strip()
        return section_id_by_ordinal.get(key) if key else None
    return last_section_id


def _classification_with_code(stored: Mapping[str, Any] | None, code: str) -> dict[str, Any]:
    """The stored classification with the displayed code replaced by ``code``.

    Writes the key :func:`_get_classification_code` reads for display, so the
    next export shows the new code and the next review sees no difference.
    """
    out = dict(stored or {})
    for key in ("din276", "nrm", "masterformat", "sinapi", "nbr"):
        if out.get(key):
            out[key] = code
            return out
    for key, val in out.items():
        if val:
            out[key] = code
            return out
    out["code"] = code
    return out


def _prepared_row_to_update(
    pr: Mapping[str, Any],
    stored: Any,
    *,
    version: int | None = None,
) -> PositionUpdate | None:
    """Build a partial update carrying ONLY the changed human-facing fields.

    The changed fields come from :func:`app.modules.boq.roundtrip.field_changes`,
    the same function the review preview lists, so a row shown as unchanged is
    never written. Returns ``None`` when nothing the sheet carries changed, so a
    re-import of an unedited export is idempotent (no version bump / audit
    noise). Metadata, parent_id and sort_order are never written here - the flat
    sheet does not round-trip them losslessly. ``version`` is the optimistic-lock
    token the service checks.
    """
    changes = field_changes(stored, pr, code_of=_get_classification_code)
    if not changes:
        return None
    changed: dict[str, Any] = {}
    for change in changes:
        if change.field == "quantity":
            changed["quantity"] = float(Decimal(change.new))
        elif change.field == "unit_rate":
            changed["unit_rate"] = Decimal(change.new)
        elif change.field == "classification":
            changed["classification"] = _classification_with_code(getattr(stored, "classification", None), change.new)
        else:
            changed[change.field] = change.new
    if version is not None:
        changed["version"] = version
    return PositionUpdate(**changed)


def _plan_round_trip(
    prepared_rows: list[dict[str, Any]],
    positions: Sequence[Any],
    *,
    delete_missing: bool = False,
) -> tuple[Any, dict[str, Any], bool]:
    """Resolve prepared sheet rows against the bill's stored positions.

    Shared by the review preview and the apply, so both see the same updates,
    creates, deletes and stale rows. ``positions`` must be THIS bill's only.

    Returns:
        ``(plan, stored_by_id, round_trip)``. ``round_trip`` is true only when
        the sheet carries at least one Position ID; without it nothing may be
        reported missing or deleted.
    """
    stored_by_id: dict[str, Any] = {str(p.id): p for p in positions}
    rt_rows = [
        RoundTripRow(
            row_index=int(pr.get("row_index", 0) or 0),
            position_id=pr.get("position_id"),
            payload=pr,
            row_version=pr.get("row_version"),
        )
        for pr in prepared_rows
    ]
    round_trip = any(normalise_id(pr.get("position_id")) for pr in prepared_rows)
    plan = diff_import_rows(
        rt_rows,
        stored_by_id.keys(),
        delete_missing=delete_missing and round_trip,
        stored_versions={pid: int(getattr(p, "version", 0) or 0) for pid, p in stored_by_id.items()},
        stored=stored_by_id,
        code_of=_get_classification_code,
    )
    return plan, stored_by_id, round_trip


async def _create_in_document_order(
    boq_id: uuid.UUID,
    creates: Sequence[Any],
    *,
    service: BOQService,
    apply_errors: list[dict[str, Any]],
) -> int | None:
    """Write an importer's new rows in one batch; ``None`` when they need the per-row path.

    The rows get the parents, the per-row errors and the stored values the
    loop in :func:`_apply_boq_roundtrip` would give them: parents are resolved
    the same way, against ids assigned up front, and a row ``PositionCreate``
    refuses is reported and left out as it is there. Returns how many rows
    were created. Nothing has been written when it returns ``None``.
    """
    from app.modules.boq.service import BulkCreateNotApplicable

    section_id_by_ordinal: dict[str, uuid.UUID] = {}
    last_section_id: uuid.UUID | None = None
    items: list[tuple[uuid.UUID, PositionCreate]] = []
    row_errors: list[dict[str, Any]] = []
    for action in creates:
        row_payload = action.row.payload
        parent_id = _resolve_import_parent(row_payload, section_id_by_ordinal, last_section_id)
        try:
            data = _prepared_row_to_create(boq_id, row_payload, parent_id=parent_id)
        except Exception as exc:  # noqa: BLE001 - reported per row, as the loop does
            row_errors.append({"row": action.row.row_index, "error": str(exc)})
            continue
        position_id = uuid.uuid4()
        items.append((position_id, data))
        if row_payload.get("is_section"):
            ordinal_key = str(row_payload.get("ordinal") or "").strip()
            if ordinal_key:
                section_id_by_ordinal[ordinal_key] = position_id
            last_section_id = position_id
    from sqlalchemy.exc import SQLAlchemyError

    try:
        # A savepoint, so a statement that fails part way through the batch
        # takes the whole batch back and the rows are written one by one,
        # each with its own error, as before.
        async with service.session.begin_nested():
            created = await service.add_positions_in_document_order(boq_id, items)
    except (BulkCreateNotApplicable, HTTPException):
        return None
    except SQLAlchemyError:
        logger.warning("Batch import into BOQ %s failed; writing the rows one by one", boq_id, exc_info=True)
        return None
    apply_errors.extend(row_errors)
    return len(created)


async def _apply_boq_roundtrip(
    boq_id: uuid.UUID,
    prepared_rows: list[dict[str, Any]],
    *,
    service: BOQService,
    delete_missing: bool = False,
    actor_id: uuid.UUID | None = None,
    document_order: bool = False,
    choices: ApplyChoices | None = None,
) -> dict[str, Any]:
    """Apply validated import rows to a BOQ using the round-trip differ.

    ``choices`` carries what the person decided in the review step. A row
    exported at another version than the stored one (stale) is applied only
    when ``choices.overwrite_conflicts`` is set or its id is in
    ``choices.accept``; otherwise it is reported in ``apply_errors`` with
    ``error="stale_row"`` and left alone. ``choices.skip`` ids are never
    written. When ``choices.delete`` is a list, only those missing ids are
    deleted (and only on a genuine round trip), whatever ``delete_missing`` says.

    ``document_order`` is the importer's word that the rows are in tree order
    (see ``ImportedBOQ.document_order``): a plain append is then written in
    one batch, falling back to one row at a time when the batch cannot take
    the rows.

    ``prepared_rows`` items are dicts with keys ``row_index``,
    ``position_id`` (raw id cell or ``None``), ``ordinal``, ``description``,
    ``unit``, ``quantity`` (float), ``unit_rate`` (float), ``classification``
    (dict), ``metadata`` (dict) and ``source``.

    Returns a summary dict: ``created``, ``updated``, ``unchanged``,
    ``deleted``, ``would_delete``, ``round_trip``, ``problems`` and
    ``apply_errors``.
    """
    # The id universe is scoped to THIS BOQ only - the structural guarantee
    # that a foreign id can never be honoured as an update.
    existing = await service.get_boq_with_positions(boq_id)
    choices = choices or ApplyChoices()
    # Without a stamped Position ID column a delete request could wipe the BOQ
    # (every position would be "missing"), so deletes need a genuine round trip.
    plan, stored_by_id, round_trip = _plan_round_trip(
        prepared_rows,
        existing.positions,
        delete_missing=delete_missing and choices.delete is None,
    )
    if round_trip and choices.delete is not None:
        plan.deletes = [token for token in plan.would_delete if token in choices.delete]

    apply_errors: list[dict[str, Any]] = []
    created = 0
    updated = 0
    unchanged = 0
    deleted = 0
    kept = 0
    stale = 0

    # Deletes first: frees any ordinal a following rename / insert wants to
    # reuse. Sections with children raise 409 (cascade off) - caught + skipped
    # so an opt-in delete never silently orphans a still-present child.
    for pid in plan.deletes:
        try:
            await service.delete_position(uuid.UUID(pid))
            deleted += 1
        except HTTPException as exc:
            apply_errors.append({"position_id": pid, "error": f"delete skipped: {exc.detail}"})
        except Exception as exc:  # noqa: BLE001 - never abort a partial import
            apply_errors.append({"position_id": pid, "error": f"delete skipped: {exc}"})

    for action in plan.updates:
        pid = action.position_id or ""
        stored = stored_by_id.get(pid)
        if pid in choices.skip:
            kept += 1
            continue
        is_stale = pid in plan.stale_ids
        if is_stale and not (choices.overwrite_conflicts or pid in choices.accept):
            stale += 1
            apply_errors.append(
                {
                    "row": action.row.row_index,
                    "position_id": pid,
                    "ordinal": str(getattr(stored, "ordinal", "") or ""),
                    "error": "stale_row",
                    "message": "Changed in the app since the sheet was exported; not overwritten.",
                }
            )
            continue
        try:
            # A stale row the person chose to overwrite is locked against the
            # version read now; any other row against the version it was
            # exported at, so a concurrent edit still ends in the 409.
            lock = int(getattr(stored, "version", 0) or 0) if is_stale else action.row.row_version
            update = _prepared_row_to_update(action.row.payload, stored, version=lock)
            if update is None:
                unchanged += 1
                continue
            await service.update_position(uuid.UUID(pid), update, actor_id=actor_id)
            updated += 1
        except HTTPException as exc:
            reason = exc.detail.get("message") if isinstance(exc.detail, dict) else None
            apply_errors.append({"row": action.row.row_index, "position_id": pid, "error": str(reason or exc.detail)})
        except Exception as exc:  # noqa: BLE001 - surface, never abort
            apply_errors.append({"row": action.row.row_index, "position_id": pid, "error": str(exc)})

    # Section identity threading: ``plan.creates`` preserves document order
    # and importers emit a section row before its children, so each created
    # section is remembered by ordinal and every following row can resolve
    # its parent (see ``_resolve_import_parent``). Without this the entire
    # imported hierarchy flattened to parent_id NULL.
    section_id_by_ordinal: dict[str, uuid.UUID] = {}
    last_section_id: uuid.UUID | None = None

    creates = plan.creates
    if document_order and not round_trip and creates:
        batch_created = await _create_in_document_order(boq_id, creates, service=service, apply_errors=apply_errors)
        if batch_created is not None:
            created += batch_created
            creates = []

    # Each row goes straight after the row created before it, so the rows
    # keep the file's order. Placed by its parent alone, a section went ahead
    # of its parent's earlier sub-sections (the anchoring that keeps a
    # hand-added item above the sub-sections), and a file's sub-sections came
    # out last to first.
    previous_id: uuid.UUID | None = None
    for action in creates:
        row_payload = action.row.payload
        parent_id = _resolve_import_parent(row_payload, section_id_by_ordinal, last_section_id)
        try:
            created_row = await service.add_position(
                _prepared_row_to_create(boq_id, row_payload, parent_id=parent_id, after_position_id=previous_id)
            )
            created += 1
            previous_id = getattr(created_row, "id", None) or previous_id
            if row_payload.get("is_section"):
                created_id = getattr(created_row, "id", None)
                if created_id is not None:
                    ordinal_key = str(row_payload.get("ordinal") or "").strip()
                    if ordinal_key:
                        section_id_by_ordinal[ordinal_key] = created_id
                    last_section_id = created_id
        except HTTPException as exc:
            apply_errors.append({"row": action.row.row_index, "error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001 - surface, never abort
            apply_errors.append({"row": action.row.row_index, "error": str(exc)})

    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "deleted": deleted,
        # Only meaningful for a genuine round-trip; a no-id append reports 0
        # (its existing positions are not "missing", there is just no identity
        # column to diff them against).
        "would_delete": len(plan.would_delete) if round_trip else 0,
        "round_trip": round_trip,
        "kept": kept,
        "stale": stale,
        "problems": plan.problems,
        "apply_errors": apply_errors,
    }


async def _read_excel_upload(file: UploadFile) -> tuple[bytes, list[dict[str, Any]], dict[str, Any], str]:
    """Validate an uploaded Excel/CSV and parse it into raw sheet rows.

    Shared by the apply route and the review preview so both refuse the same
    uploads: extension, magic bytes, zip bombs, unreadable files.

    Returns:
        ``(content, rows, import_meta, lowercased_filename)``.

    Raises:
        HTTPException 400: unsupported, empty, mismatched, corrupt or row-less file.
    """
    # Validate file type
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )

    # Read file content
    content = await read_upload_limited(file, "estimate", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # BUG-UPLOAD01: validate the actual file content, not just the
    # extension. A .exe renamed to .xlsx would otherwise be handed to
    # openpyxl (parse-time crash, but the bytes still hit our buffers and
    # logs first). Stdlib magic-byte sniff against an explicit allow-list.
    detected = _detect_file_format(content[:4096])
    expected = "xlsx" if filename.endswith(".xlsx") else "csv"
    if detected != expected:
        # Special-case: a CSV uploaded with a .xlsx extension (or vice
        # versa) is a user error, not an attack. Reject with a clear hint
        # rather than the generic "format mismatch" string. Anything that
        # detects as ``unknown`` is treated as suspicious.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"File content does not match its extension. Detected "
                f"{detected!r}, expected {expected!r}. "
                "Please upload a real .xlsx or .csv file."
            ),
        )

    # Zip-bomb guard: reject .xlsx whose uncompressed sheets exceed 50 MB.
    reject_if_xlsx_bomb(content)

    # BUG-PERF01: openpyxl's ``load_workbook`` and ``csv.reader`` are
    # synchronous and can spend seconds on a 10K-row import. Running them
    # on the event-loop thread starves every concurrent request. Defer to
    # the default thread executor so the loop stays responsive.
    import_meta: dict[str, Any] = {}
    try:
        if filename.endswith(".xlsx"):
            rows, import_meta = await asyncio.to_thread(_parse_rows_from_excel, content)
        else:
            rows = await asyncio.to_thread(_parse_rows_from_csv, content)
    except ValueError as exc:
        # ValueError covers the curated parse errors raised by our
        # ``_parse_rows_from_*`` helpers (missing header row, undecodable
        # text). Surface the message - it's already user-safe.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not parse file: {exc}",
        )
    except (zipfile.BadZipFile, KeyError) as exc:
        # BUG-UPLOAD02: openpyxl raises ``BadZipFile`` (zip header
        # corruption) and ``KeyError`` (missing sheet xml entries) on
        # malformed xlsx. Without this catch the request returns 500 with
        # a full traceback - a footgun for log-exposed deployments.
        logger.warning("Malformed xlsx upload (%s): %s", type(exc).__name__, exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not parse file: the xlsx archive is corrupt or truncated.",
        )
    except Exception as exc:
        # BUG-UPLOAD02: log the full traceback for ops, return a sanitised
        # message to the client. ``_log.exception`` honours structlog's
        # processor chain when configured.
        logger.exception("Unexpected error parsing import file: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not parse file: unexpected format error.",
        )

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No data rows found in file. Check that the header row names the columns.",
        )

    return content, rows, import_meta, filename


def _prepare_rows(
    rows: list[dict[str, Any]],
    import_meta: dict[str, Any],
    file_name: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Validate and normalise raw sheet rows into the prepared dicts the round trip works on.

    The one row-preparation step behind both the review preview and the apply
    route, so what a person reviews is what gets written.

    Returns:
        ``(prepared, errors, warnings, skipped)``.
    """
    # Validate + normalise each row into a "prepared" dict; persistence is
    # deferred to the round-trip apply step (GitHub #360) so a row carrying a
    # known Position ID updates in place instead of duplicating.
    skipped = 0
    errors: list[dict[str, Any]] = []
    warnings_list: list[dict[str, Any]] = []
    prepared: list[dict[str, Any]] = []
    auto_ordinal = 1

    # Pre-compute a robust median unit-rate across the import set so we can
    # emit a "far above benchmark" warning on outliers (ENH-090). Absent a
    # reference catalog we use the imported file itself as its own baseline.
    _rate_samples: list[float] = []
    for _r in rows:
        try:
            v = _safe_float(_r.get("unit_rate"), default=0.0)
            if v > 0:
                _rate_samples.append(v)
        except Exception:
            pass
    _rate_samples.sort()
    _median_rate = _rate_samples[len(_rate_samples) // 2] if _rate_samples else 0.0

    # Section totals, tax lines and the recap page are not work: leave them
    # out and say so, instead of importing each one as an empty section.
    kept_rows, summary_rows = partition_summary_rows(rows, row_numbers=import_meta.get("row_numbers"))
    skipped += len(summary_rows)
    warnings_list.extend(summary_row_warning(report) for report in summary_rows)

    for row_idx, row in kept_rows:  # the sheet's own row numbers when it is an xlsx
        try:
            description = str(row.get("description", "")).strip()

            # Skip rows without a description (likely empty or total rows)
            if not description:
                skipped += 1
                continue

            # Skip rows that look like summary/total rows
            desc_lower = description.lower()
            if desc_lower in (
                "grand total",
                "total",
                "summe",
                "gesamt",
                "gesamtsumme",
                "subtotal",
                "zwischensumme",
                # Export artifacts of our own workbook - never re-import them
                # as positions on a round-trip (GitHub #360).
                "direct cost",
                "cost summary",
                "net total",
                "gross total",
            ):
                skipped += 1
                continue

            # Skip pure subtotal rows (exported with "Subtotal: <ord> <desc>")
            if desc_lower.startswith("subtotal:") or desc_lower.startswith("zwischensumme:"):
                skipped += 1
                continue

            # Round-trip identity: the stable Position ID an export stamped.
            raw_position_id = row.get("position_id")
            if is_formula_id(raw_position_id):
                errors.append(
                    {
                        "row": row_idx,
                        "error": "Position ID cell starts with a formula character (boq.roundtrip.formula_in_id)",
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue

            # Build ordinal: use from file or auto-generate
            ordinal = str(row.get("ordinal", "")).strip()
            if not ordinal:
                ordinal = str(auto_ordinal)
            auto_ordinal += 1

            # Parse unit
            unit_raw = str(row.get("unit", "")).strip()
            # Parse numeric fields with strict per-row validation
            # (BUG-IMPORT02). A non-empty cell that can't be coerced to a
            # number used to silently default to 0.0 - the bad value would
            # then crash later in the cost rollup. We now surface the
            # offending row + column to the user.
            quantity_raw = row.get("quantity")
            unit_rate_raw = row.get("unit_rate")
            quantity, q_err = _parse_numeric_cell(quantity_raw)
            unit_rate, r_err = _parse_numeric_cell(unit_rate_raw)
            # Text in the quantity or rate column ("PM", "Inclus", "-") keeps
            # the line at 0 with a warning that quotes the cell.
            text_cells: dict[str, str] = {}
            bad_cell = next(
                (
                    (field, err)
                    for field, err, raw in (
                        ("quantity", q_err, quantity_raw),
                        ("unit_rate", r_err, unit_rate_raw),
                    )
                    if err is not None and is_malformed_cell(field, raw)
                ),
                None,
            )
            if bad_cell is not None:
                errors.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "column": bad_cell[0],
                        "error": f"Invalid {bad_cell[0]} at row {row_idx}: {bad_cell[1]}",
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue
            for field, err, raw in (("quantity", q_err, quantity_raw), ("unit_rate", r_err, unit_rate_raw)):
                if err is None:
                    continue
                shown = str(raw).strip()
                text_cells[field] = shown
                warnings_list.append(
                    {
                        "row": row_idx,
                        "ordinal": str(row.get("ordinal", "")).strip() or str(auto_ordinal),
                        "severity": "warning",
                        "message": f"{'Quantity' if field == 'quantity' else 'Unit rate'} '{shown}' is not a number: imported at 0.",
                    }
                )
            if q_err is not None:
                quantity = 0.0
            if r_err is not None:
                unit_rate = 0.0
            assert quantity is not None  # narrowed: q_err was None
            assert unit_rate is not None

            # Section detection (ENH-087): a row with a description but no
            # unit, no quantity, no unit_rate is very likely a section header
            # emitted by our own CSV/Excel exporter. Preserve it as a
            # section-type position so re-import restores the hierarchy.
            is_section_row = (
                not unit_raw and (quantity_raw in (None, "", 0, 0.0)) and (unit_rate_raw in (None, "", 0, 0.0))
            )
            if is_section_row:
                section_meta: dict[str, Any] = {
                    "import_source": file_name or "excel",
                    "import_row_index": row_idx,
                    "section_header": True,
                }
                prepared.append(
                    {
                        "row_index": row_idx,
                        "position_id": raw_position_id,
                        "row_version": parse_row_version(row.get("row_version")),
                        "ordinal": ordinal,
                        "description": description,
                        "unit": "section",
                        "quantity": 0.0,
                        "unit_rate": 0.0,
                        "classification": {},
                        "source": "excel_import",
                        "metadata": section_meta,
                        "is_section": True,
                    }
                )
                continue

            unit = unit_raw or "pcs"

            # Sanity caps: reject obvious tampering / typo errors before the
            # position reaches the DB. Numbers outside these bands are either
            # fat-fingered by the client or - per QA fuzz - a deliberate
            # attempt to inflate the BOQ through an edited export file.
            _IMPORT_MAX_QUANTITY = 1e9
            _IMPORT_MAX_UNIT_RATE = 1e8  # EUR/USD per unit - a steel beam is ~10k
            if not (0 <= quantity <= _IMPORT_MAX_QUANTITY):
                errors.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "error": f"Quantity out of range: {quantity}",
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue
            if not (0 <= unit_rate <= _IMPORT_MAX_UNIT_RATE):
                errors.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "error": f"Unit rate out of range: {unit_rate}",
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                continue

            # Soft checks - imported, but surfaced in the UI so the user
            # can spot tampered-export attacks (ENH-090 / BUG-154) and
            # data-quality issues.
            if _median_rate > 0 and unit_rate > _median_rate * 10 and not is_lump_sum_unit(unit):
                warnings_list.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "severity": "warning",
                        "message": (
                            f"Unit rate {unit_rate:.2f} is >10× the file median "
                            f"({_median_rate:.2f}) - possible typo or tampered export."
                        ),
                    }
                )
            if quantity == 0:
                warnings_list.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "severity": "info",
                        "message": "Quantity is zero - position imported but contributes no cost.",
                    }
                )
            if unit_rate == 0:
                warnings_list.append(
                    {
                        "row": row_idx,
                        "ordinal": ordinal,
                        "severity": "info",
                        "message": "Unit rate is zero - position imported without a rate.",
                    }
                )

            # Build classification from the classification column
            classification: dict[str, Any] = {}
            class_value = str(row.get("classification", "")).strip()
            if class_value:
                classification["code"] = class_value
            # The price bank the line is priced from, which says whose code
            # the code column holds (see the Brazilian ``banco`` header).
            bank = str(row.get("banco") or "").strip()
            if bank:
                classification["banco"] = bank

            # Stamp import provenance for a later round-trip export.
            pos_metadata: dict[str, Any] = {}
            if text_cells:
                pos_metadata["non_numeric_cells"] = text_cells
            if import_meta:
                pos_metadata["import_source"] = file_name or "excel"
                pos_metadata["import_row_index"] = row_idx
                pos_metadata["original_columns"] = import_meta.get("original_columns", [])

            prepared.append(
                {
                    "row_index": row_idx,
                    "position_id": raw_position_id,
                    "row_version": parse_row_version(row.get("row_version")),
                    "ordinal": ordinal,
                    "description": description,
                    "unit": unit,
                    "quantity": quantity,
                    "unit_rate": unit_rate,
                    "classification": classification,
                    "source": "excel_import",
                    "metadata": pos_metadata,
                    "is_section": False,
                }
            )

        except Exception as exc:
            errors.append(
                {
                    "row": row_idx,
                    "error": str(exc),
                    "data": {k: str(v)[:100] for k, v in row.items()},
                }
            )
            logger.warning("Import error at row %d: %s", row_idx, exc)

    return prepared, errors, warnings_list, skipped


_FORM_SKIP_DOC = (
    "Round-trip review. JSON list of Position IDs whose sheet row is NOT applied "
    "(the person kept the value in the app)."
)
_FORM_ACCEPT_DOC = (
    "Round-trip review. JSON list of Position IDs of stale rows (changed in the app after the "
    "export) to overwrite with the sheet value."
)
_FORM_DELETE_DOC = (
    "Round-trip review. JSON list of Position IDs absent from the sheet that the person confirmed "
    "for deletion. When given, only these are deleted and delete_missing is ignored."
)
_FORM_OVERWRITE_DOC = "Apply every stale row too (overwrite what changed in the app). Off by default."


def _read_id_list(raw: str | None, field_name: str) -> frozenset[str] | None:
    """A JSON list form field as normalised id tokens; ``None`` when the field is absent."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} must be a JSON list of position ids.",
        ) from exc
    if not isinstance(data, list):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} must be a JSON list of position ids.",
        )
    return frozenset(token for token in (normalise_id(item) for item in data) if token)


def _read_apply_choices(
    skip: str | None,
    accept: str | None,
    delete: str | None,
    overwrite_conflicts: bool,
) -> ApplyChoices | None:
    """The review step's decisions from the form fields; ``None`` when none were sent."""
    overwrite_conflicts = overwrite_conflicts is True
    skip_ids = _read_id_list(skip, "skip_position_ids")
    accept_ids = _read_id_list(accept, "accept_position_ids")
    delete_ids = _read_id_list(delete, "delete_position_ids")
    if skip_ids is None and accept_ids is None and delete_ids is None and not overwrite_conflicts:
        return None
    return ApplyChoices(
        accept=accept_ids or frozenset(),
        skip=skip_ids or frozenset(),
        delete=delete_ids,
        overwrite_conflicts=overwrite_conflicts,
    )


_REVIEW_LIST_CAP = 500


def _capped(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return items[:_REVIEW_LIST_CAP]


@router.post(
    "/boqs/{boq_id}/import/excel/preview/",
    summary="Review what an edited Excel export would change (writes nothing)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def preview_boq_excel_import(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Dry run of a round-trip import: field-level diff plus stale-row conflicts.

    Reads the sheet exactly as :func:`import_boq_excel` does (same upload
    checks, same row preparation, same planner) and reports what an apply would
    do, without writing anything. A sheet without Position IDs is reported with
    ``round_trip: false`` and every row under ``created``.

    Returns:
        ``created``, ``updated`` (with ``changes``), ``unchanged`` (count),
        ``would_delete``, ``conflicts`` (rows changed in the app since the
        export, with the sheet's changes), ``problems``, ``errors``,
        ``validation`` (rule findings), ``counts`` (always full) and
        ``boq_version_token``. Lists are capped at 500 each; ``truncated``
        says which were cut.
    """
    from app.modules.boq.validators import evaluate_roundtrip

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    # A locked bill takes no changes: say so now rather than after the review.
    await service._ensure_boq_writable(boq_id)

    _content, rows, import_meta, _filename = await _read_excel_upload(file)
    prepared, errors, warnings_list, skipped = _prepare_rows(rows, import_meta, file.filename or "")

    existing = await service.get_boq_with_positions(boq_id)
    plan, stored_by_id, round_trip = _plan_round_trip(prepared, existing.positions, delete_missing=True)

    created = [
        {
            "row": a.row.row_index,
            "ordinal": str(a.row.payload.get("ordinal") or ""),
            "description": str(a.row.payload.get("description") or "")[:200],
        }
        for a in plan.creates
    ]
    updated: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    unchanged = 0
    for a in plan.updates:
        pid = a.position_id or ""
        stored = stored_by_id.get(pid)
        changes = [c.as_dict() for c in field_changes(stored, a.row.payload, code_of=_get_classification_code)]
        if not changes:
            unchanged += 1
            continue
        item = {
            "row": a.row.row_index,
            "position_id": pid,
            "ordinal": str(getattr(stored, "ordinal", "") or ""),
            "changes": changes,
        }
        if pid in plan.stale_ids:
            conflicts.append(
                {**item, "stored_version": int(getattr(stored, "version", 0) or 0), "file_version": a.row.row_version}
            )
        else:
            updated.append(item)
    would_delete = [
        {
            "position_id": pid,
            "ordinal": str(getattr(stored_by_id[pid], "ordinal", "") or ""),
            "description": str(getattr(stored_by_id[pid], "description", "") or "")[:200],
        }
        for pid in (plan.would_delete if round_trip else [])
    ]

    issues: list[dict[str, Any]] = []
    for problem in plan.problems:
        if problem.get("issue") in {"unknown_id", "duplicate_id", "stale_row"}:
            known = stored_by_id.get(normalise_id(problem.get("position_id")) or "")
            issues.append(
                {
                    "kind": problem["issue"],
                    "row": problem.get("row"),
                    "position_id": problem.get("position_id"),
                    "ordinal": str(getattr(known, "ordinal", "") or ""),
                }
            )
    for err in errors:
        if "formula_in_id" in str(err.get("error", "")):
            issues.append({"kind": "formula_in_id", "row": err.get("row")})
    validation = [
        {
            "rule_id": r.rule_id,
            "severity": str(getattr(r.severity, "value", r.severity)),
            "message": r.message,
            "suggestion": r.suggestion,
            "element_ref": r.element_ref,
        }
        for r in await evaluate_roundtrip(issues, get_locale())
    ]

    token_source = "|".join(f"{pid}:{int(getattr(p, 'version', 0) or 0)}" for pid, p in sorted(stored_by_id.items()))
    counts = {
        "created": len(created),
        "updated": len(updated),
        "unchanged": unchanged,
        "would_delete": len(would_delete),
        "conflicts": len(conflicts),
        "problems": len(plan.problems) - len(conflicts),
        "errors": len(errors),
        "skipped": skipped,
    }
    lists = {"created": created, "updated": updated, "would_delete": would_delete, "conflicts": conflicts}
    return {
        "round_trip": round_trip,
        "created": _capped(created),
        "updated": _capped(updated),
        "unchanged": unchanged,
        "would_delete": _capped(would_delete),
        "conflicts": _capped(conflicts),
        # Stale rows are listed under ``conflicts``; the rest of the planner's notes stay here.
        "problems": [p for p in plan.problems if p.get("issue") != "stale_row"],
        "errors": errors,
        "warnings": warnings_list,
        "validation": validation,
        "counts": counts,
        "truncated": {name: len(items) > _REVIEW_LIST_CAP for name, items in lists.items()},
        "boq_version_token": hashlib.sha256(token_source.encode("utf-8")).hexdigest()[:16],
    }


@router.post(
    "/boqs/{boq_id}/import/excel/",
    summary="Import positions from Excel/CSV (deprecated - use /import/auto/)",
    dependencies=[Depends(RequirePermission("boq.import"))],
)
async def import_boq_excel(
    boq_id: uuid.UUID,
    response: Response,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    service: BOQService = Depends(_get_service),
    delete_missing: bool = Query(
        False,
        description=(
            "Round-trip delete (GitHub #360). When true, positions that "
            "currently exist in the BOQ but are absent from the uploaded "
            "sheet are DELETED. Off by default - the response always reports "
            "how many WOULD be deleted so nothing is ever removed silently."
        ),
    ),
    skip_position_ids: str | None = Form(None, description=_FORM_SKIP_DOC),
    accept_position_ids: str | None = Form(None, description=_FORM_ACCEPT_DOC),
    delete_position_ids: str | None = Form(None, description=_FORM_DELETE_DOC),
    overwrite_conflicts: bool = Form(False, description=_FORM_OVERWRITE_DOC),
) -> dict[str, Any]:
    """Import BOQ positions from an Excel or CSV file (round-trip aware).

    .. deprecated::
        Epic I5 - clients should call ``POST /import/auto/`` and let
        the dispatcher pick the importer. This route remains supported
        for backwards compatibility but emits a ``Deprecation: true``
        response header.

    Accepts a multipart file upload. The file must be .xlsx or .csv.

    Expected columns (all optional except Description):
    - **Position ID** - the stable UUID an export stamps. A row carrying an
      id that belongs to THIS BOQ UPDATES that position in place; a blank id
      CREATES a new position (GitHub #360 round-trip fidelity).
    - **Pos / Position / Ordinal / Nr.** - position ordinal number
    - **Description / Beschreibung / Text** - description (required)
    - **Unit / Einheit / ME** - unit of measurement
    - **Quantity / Qty / Menge** - quantity
    - **Unit Rate / Rate / EP / Einheitspreis** - unit rate
    - **Total** (ignored - auto-calculated from quantity x rate)
    - **Classification / DIN 276 / KG / NRM / Code** - classification code

    Returns:
        Summary with counts of created / updated / skipped / deleted (and
        ``would_delete``), plus per-row errors, warnings and round-trip
        problems.
    """
    # Epic I5: deprecation signal - clients should migrate to /import/auto/.
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</api/v1/boq/boqs/{boq_id}/import/auto/>; rel="successor-version"'
    response.headers["Sunset"] = "Wed, 31 Dec 2026 23:59:59 GMT"

    # Verify BOQ exists AND the caller owns its project (IDOR guard).
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    # Refuse a locked bill up front with the lock's own 409. Past this point
    # every row write is caught and collected per row, so a lock found there
    # came back as a row error (or a 200 with nothing imported) instead.
    await service._ensure_boq_writable(boq_id)

    choices = _read_apply_choices(skip_position_ids, accept_position_ids, delete_position_ids, overwrite_conflicts)
    content, rows, import_meta, filename = await _read_excel_upload(file)

    prepared, errors, warnings_list, skipped = _prepare_rows(rows, import_meta, file.filename or "")

    # ── Round-trip apply (GitHub #360) ────────────────────────────────────
    # Update-in-place on known ids, create on blank/unknown ids, optional
    # delete of rows the sheet dropped. Cross-BOQ ids can never update.
    code_key = await _project_national_code_key(boq_id, service)
    for entry in prepared:
        entry["classification"] = _carry_national_code(entry["classification"], code_key, is_section=False)
    apply_summary = await _apply_boq_roundtrip(
        boq_id,
        prepared,
        service=service,
        delete_missing=delete_missing,
        actor_id=_user_id,
        choices=choices,
    )
    created = int(apply_summary["created"])
    updated = int(apply_summary["updated"])
    unchanged = int(apply_summary["unchanged"])
    deleted = int(apply_summary["deleted"])
    # DB-level apply errors join the per-row parse errors.
    errors.extend(apply_summary["apply_errors"])

    # Save import metadata at BOQ level for round-trip export
    if (created + updated) > 0 and import_meta:
        try:
            boq = await service.get_boq(boq_id)
            meta = dict(boq.metadata_) if isinstance(boq.metadata_, dict) else {}
            meta["last_import"] = {
                "source_filename": file.filename,
                "source_format": "xlsx" if filename.endswith(".xlsx") else "csv",
                "original_columns": import_meta.get("original_columns", []),
                "column_mapping": import_meta.get("column_mapping", {}),
                "total_imported": created,
                "total_updated": updated,
                "import_date": datetime.now(UTC).isoformat(),
            }
            boq.metadata_ = meta
            await service.session.flush()
            await service.session.commit()
        except Exception:
            logger.warning("Failed to save import metadata for BOQ %s", boq_id, exc_info=True)

    logger.info(
        "BOQ import complete for %s: created=%d, updated=%d, deleted=%d, skipped=%d, errors=%d",
        boq_id,
        created,
        updated,
        deleted,
        skipped,
        len(errors),
    )

    # BUG-IMPORT02: when nothing was applied (no create / update / delete) but
    # errors were collected, surface a 400 with the first row's diagnostic so
    # the client shows "row 2: invalid quantity" rather than a confusing 200
    # with imported=0. Any successful create/update/delete keeps it a 200 with
    # the per-row error list intact.
    hard_errors = [e for e in errors if e.get("error") != "stale_row"]
    if not created and not updated and not deleted and not apply_summary.get("stale") and hard_errors:
        first = hard_errors[0]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"Import failed at row {first.get('row', '?')}: {first.get('error', 'unknown error')}"),
        )

    # Run validation inline so DIN276 / NRM / GAEB / MasterFormat / DPGF /
    # boq_quality issues surface in the import response instead of only
    # via the later /validate/ call (philosophy: validation is a first-
    # class citizen of the core workflow). Gated by IMPORT_INLINE_VALIDATION.
    fidelity = await _record_legacy_sheet_fidelity(
        boq_id,
        content,
        file_name=file.filename or "import",
        errors=errors,
        warnings=warnings_list,
        skipped=skipped,
        actor_id=_user_id,
        service=service,
    )

    validation_report = None
    if (created + updated) > 0:
        validation_report = await _run_import_validation(boq_id, service, service.session)

    return {
        # ``imported`` == created rows (kept for backwards compatibility).
        "imported": created,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "deleted": deleted,
        "would_delete": int(apply_summary["would_delete"]),
        "round_trip": bool(apply_summary["round_trip"]),
        "kept": int(apply_summary.get("kept", 0)),
        "stale": int(apply_summary.get("stale", 0)),
        "skipped": skipped,
        "errors": errors,
        "warnings": warnings_list,
        "problems": apply_summary["problems"],
        "total_rows": len(rows),
        "source_format": import_meta.get("source_format", "unknown") if import_meta else "unknown",
        "original_columns": import_meta.get("original_columns", []) if import_meta else [],
        "validation_report": validation_report,
        "fidelity": fidelity,
        "summary": {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": skipped,
            "deleted": deleted,
            "would_delete": int(apply_summary["would_delete"]),
            "delete_missing": delete_missing,
            "round_trip": bool(apply_summary["round_trip"]),
        },
    }


# ── GAEB XML import ──────────────────────────────────────────────────────────


@router.post(
    "/boqs/{boq_id}/import/gaeb/",
    summary="Import positions from GAEB XML 3.3 (deprecated - use /import/auto/)",
    dependencies=[Depends(RequirePermission("boq.import"))],
)
async def import_boq_gaeb(
    boq_id: uuid.UUID,
    response: Response,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    file: UploadFile = File(..., description="GAEB XML file (.x83, .x84, .xml)"),
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Import BOQ positions from a GAEB XML 3.3 file (BUG-153).

    .. deprecated::
        Epic I5 - clients should call ``POST /import/auto/`` and let
        the dispatcher pick the importer. This route remains supported
        for backwards compatibility but emits a ``Deprecation: true``
        response header.

    Supports the GAEB DA XML formats used across DACH tendering:
      - **X81 / DP 81** - Leistungsverzeichnis (BOQ skeleton)
      - **X83 / DP 83** - Angebotsaufforderung (call for bids, unpriced)
      - **X84 / DP 84** - Angebotsabgabe (priced bid submission)

    Namespace-agnostic parser - falls back to tag-local-name matching so
    files from different GAEB toolchains (any mainstream GAEB authoring
    tool) all import without pre-normalization.

    Security: the upload is parsed by ``GAEBXMLImporter``, which reads it
    through ``defusedxml`` to harden against XXE, billion-laughs and other
    XML-parser-level attacks on user-uploaded files. Nothing in this module
    parses the bytes any more, so grep for the hardening in the importer.
    """
    # Epic I5: deprecation signal - clients should migrate to /import/auto/.
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</api/v1/boq/boqs/{boq_id}/import/auto/>; rel="successor-version"'
    response.headers["Sunset"] = "Wed, 31 Dec 2026 23:59:59 GMT"

    # Verify BOQ exists AND the caller owns its project (IDOR guard).
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    # Refuse a locked bill up front with the lock's own 409. Past this point
    # every row write is caught and collected per row, so a lock found there
    # came back as a row error (or a 200 with nothing imported) instead.
    await service._ensure_boq_writable(boq_id)

    filename = (file.filename or "").lower()
    if not filename.endswith((".x81", ".x82", ".x83", ".x84", ".x85", ".x86", ".xml")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("api_errors.gaeb_file_type_unsupported"),
        )

    content = await read_upload_limited(file, "estimate", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=translate("api_errors.upload_empty"),
        )
    # ── Epic I5: this route runs the registered GAEB importer ──────────────
    # It used to walk the XML inline instead, and that walker never worked on
    # a conformant GAEB file. GAEB DA XML 3.3 puts an item's wording in
    # Description/CompleteText/DetailTxt/Text/p/span, and every text helper it
    # carried read only an element's own ``.text``: it located <Text>, read the
    # whitespace sitting between <Text> and its <p> child, found nothing, then
    # fell back to <OutlineText>.text, which was whitespace for the same
    # reason. Its ``_extract_description`` therefore returned "" for every
    # Item, and an Item with no description is skipped. Measured over every
    # GAEB fixture in this repo, the walker imported 0 of 27 items from the
    # X84, 0 of 27 from the X83 and 0 of 21 from the Frankfurt X83, and
    # reported the whole file as skipped.
    #
    # The registered importer reads the nested text, threads each BoQCtgy as a
    # parent section row, keeps the real OZ as the ordinal instead of the
    # opaque Item/@ID handle, reconstructs an X84's quantity from IT/UP, and
    # surfaces the Zuschlagsposition as a native markup. It parses through the
    # same defusedxml entry point, so the XXE protection is not lost.
    from app.modules.boq.importers import ImporterParseError
    from app.modules.boq.importers.gaeb_xml import GAEBXMLImporter

    try:
        imported_boq = await GAEBXMLImporter.parse(content, locale=get_locale())
    except ImporterParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.as_detail(),
        ) from exc

    apply_summary = await _persist_imported_boq(
        boq_id,
        imported_boq,
        file_name=file.filename or "gaeb",
        service=service,
        actor_id=_user_id,
    )

    # ``imported`` keeps its historic meaning of line items only. The importer
    # also emits one parent row per BoQCtgy and ``_persist_imported_boq``
    # counts those in ``created`` - 39 rows for a 27-position LV. Returning
    # ``created`` would keep the field name and silently change what it counts,
    # so the section rows are subtracted here and reported under ``sections``,
    # which is where this route has always reported them.
    section_positions = [p for p in imported_boq.positions if p.is_section]
    created = int(apply_summary["created"])
    line_items_created = max(created - len(section_positions), 0)
    sections_seen = [{"ordinal": p.ordinal or "", "label": p.description or ""} for p in section_positions]

    # Persist lightweight import metadata at the BOQ level (unchanged keys).
    if created > 0:
        try:
            boq_obj = await service.get_boq(boq_id)
            meta = dict(boq_obj.metadata_) if isinstance(boq_obj.metadata_, dict) else {}
            meta["last_import"] = {
                "source_filename": file.filename,
                "source_format": imported_boq.source_format,
                "gaeb_currency": imported_boq.currency,
                "total_imported": line_items_created,
                "total_sections": len(sections_seen),
                "import_date": datetime.now(UTC).isoformat(),
            }
            boq_obj.metadata_ = meta
            await service.session.flush()
            await service.session.commit()
        except Exception:
            logger.warning("Failed to persist GAEB import metadata for BOQ %s", boq_id, exc_info=True)

    fidelity = await _record_import_fidelity(
        boq_id,
        GAEBXMLImporter.format_id,
        imported_boq,
        content,
        file_name=file.filename or "gaeb",
        persistence_errors=apply_summary["apply_errors"],
        actor_id=_user_id,
        service=service,
    )

    validation_report = None
    if created > 0:
        validation_report = await _run_import_validation(boq_id, service, service.session)

    logger.info(
        "GAEB import complete for %s: imported=%d, sections=%d, skipped=%d, errors=%d",
        boq_id,
        line_items_created,
        len(sections_seen),
        imported_boq.skipped,
        len(imported_boq.errors) + len(apply_summary["apply_errors"]),
    )

    return {
        "imported": line_items_created,
        "skipped": imported_boq.skipped,
        "errors": imported_boq.errors + apply_summary["apply_errors"],
        "sections": sections_seen,
        "source_format": imported_boq.source_format,
        "currency": imported_boq.currency,
        "validation_report": validation_report,
        "fidelity": fidelity,
    }


# ── Auto-detect dispatcher (Epic I4) ─────────────────────────────────────────


async def _persist_gaeb_header(boq_id: uuid.UUID, imported: Any, *, service: BOQService) -> None:
    """Keep a GAEB file's header (project number, deadline, period, AddText) on the bill.

    The X84 written back to the issuer reuses it, and the editor can show it.
    A best-effort write: a bill without a stored row (test doubles) is left alone.
    """
    meta = getattr(imported, "metadata", None)
    header = meta.get("gaeb_header") if isinstance(meta, dict) else None
    if not isinstance(header, dict) or not header:
        return
    repo = getattr(service, "boq_repo", None)
    if repo is None or not hasattr(repo, "get_by_id"):
        return
    boq = await repo.get_by_id(boq_id)
    if boq is None:
        return
    current = dict(boq.metadata_ or {}) if isinstance(boq.metadata_, dict) else {}
    current["gaeb_header"] = header
    catalogues = meta.get("gaeb_catalogues") if isinstance(meta, dict) else None
    if isinstance(catalogues, dict) and catalogues:
        current["gaeb_catalogues"] = catalogues
    await repo.update_fields(boq_id, metadata_=current)


async def _persist_imported_boq(
    boq_id: uuid.UUID,
    imported: "ImportedBOQ",  # noqa: F821 - imported inside function body at call site
    *,
    file_name: str,
    service: BOQService,
    delete_missing: bool = False,
    actor_id: uuid.UUID | None = None,
    append_on_collision: bool = False,
    choices: ApplyChoices | None = None,
) -> dict[str, Any]:
    """Persist an :class:`ImportedBOQ` via the round-trip differ (GitHub #360).

    A parsed row carrying a Position ID that belongs to THIS BOQ updates that
    position in place; a blank / unknown id creates a new one; and, when
    ``delete_missing`` is set, positions absent from the upload are deleted.
    Every non-Excel importer leaves ``position_id`` unset, so all of its rows
    are creates - behaviour is unchanged for GAEB / BC3.

    Returns the apply summary dict (``created`` / ``updated`` / ``unchanged``
    / ``deleted`` / ``would_delete`` / ``round_trip`` / ``problems`` /
    ``apply_errors``).

    Each new line's raw code is also carried under the classification key the
    project's national code rules read, see :func:`_carry_national_code`. An
    update never writes classification, so a re-import leaves a code the user
    corrected alone.
    """
    code_key = await _project_national_code_key(boq_id, service)
    prepared: list[dict[str, Any]] = []
    for idx, row in enumerate(imported.positions, start=1):
        meta = row.metadata if isinstance(row.metadata, dict) else {}
        is_section = bool(getattr(row, "is_section", False))
        prepared.append(
            {
                "row_index": int(meta.get("import_row_index", idx) or idx),
                "position_id": getattr(row, "position_id", None),
                "row_version": getattr(row, "row_version", None),
                # Blank ordinals are auto-numbered (parity with the historic
                # persistence loop); the Excel importer already numbers them.
                "ordinal": row.ordinal or str(idx),
                "description": row.description,
                "unit": row.unit,
                "quantity": row.quantity,
                "unit_rate": row.unit_rate,
                "classification": _carry_national_code(row.classification, code_key, is_section=is_section),
                "source": row.source,
                "confidence": getattr(row, "confidence", None),
                "cad_element_ids": list(getattr(row, "cad_element_ids", None) or []),
                "metadata": {**meta, "import_source": file_name},
                "is_section": is_section,
            }
        )

    if append_on_collision:
        from app.modules.boq.import_append import append_import_ordinals

        existing = await service.position_repo.list_all_for_boq(boq_id)
        append_import_ordinals(prepared, (position.ordinal for position in existing))

    summary = await _apply_boq_roundtrip(
        boq_id,
        prepared,
        service=service,
        delete_missing=delete_missing,
        actor_id=actor_id,
        document_order=bool(getattr(imported, "document_order", False)),
        choices=choices,
    )

    # Persist parsed markups (GAEB Zuschlagsposition / MarkupItem). The GAEB
    # importer surfaces them as ``metadata['markup_items']`` but they used to
    # be recorded only in metadata and never applied, so an imported tender
    # silently lost its markup and under-stated the cost. Map each one onto a
    # native BOQMarkup row so an imported BOQ carries markup exactly like a
    # natively created one (and a later GAEB export round-trips it).
    await _persist_gaeb_header(boq_id, imported, service=service)

    if (summary["created"] + summary["updated"] + summary["deleted"]) > 0:
        await _persist_imported_markups(boq_id, imported, service=service, errors=summary["apply_errors"])
        await _persist_import_deductions(boq_id, imported, service=service, errors=summary["apply_errors"])

    return summary


# The bill's one deductions line, found again by this role on every import.
_DEDUCTIONS_ROLE = IMPORT_DEDUCTIONS_ROLE
_DEDUCTIONS_NAME = "Detrazioni / minori lavori"


async def _persist_import_deductions(
    boq_id: uuid.UUID,
    imported: "ImportedBOQ",  # noqa: F821 - resolved at call site
    *,
    service: BOQService,
    errors: list[dict[str, Any]],
) -> None:
    """Take the bill's deduction lines off its total with one fixed markup line.

    An importer that met items with a negative amount imports them without a
    price, flagged ``metadata.deduction`` with the signed amount kept, and says
    so in ``imported.metadata['deductions']``. The markup line carries minus
    the sum of every such line on the bill, read from the stored rows, so a
    second import of the same file updates the one line instead of adding
    another, and the line always matches the deductions the bill holds.

    The amount is negative, which ``MarkupCreate`` refuses from a client
    (``fixed_amount >= 0``), so the payload is built without validation; the
    engine adds a fixed amount as it is. Failures never abort the import.
    """
    meta = getattr(imported, "metadata", None)
    try:
        existing = next(
            (
                m
                for m in await service.list_markups(boq_id)
                if isinstance(m.metadata_, dict) and m.metadata_.get("role") == _DEDUCTIONS_ROLE
            ),
            None,
        )
        # A positive replacement file can remove the last deduction position.
        # Reconcile an existing import credit even when this file has none.
        if existing is None and not (isinstance(meta, dict) and meta.get("deductions")):
            return
        positions = await service.position_repo.list_all_for_boq(boq_id)
        lines = [
            p.metadata_ for p in positions if isinstance(p.metadata_, dict) and p.metadata_.get("deduction") is True
        ]
        amount = sum((Decimal(str(m.get("deduction_amount") or "0")) for m in lines), Decimal(0))
        line_meta = {"source": "import", "role": _DEDUCTIONS_ROLE, "lines": len(lines)}
        if existing is not None:
            await service.update_markup(
                existing.id, MarkupUpdate.model_construct(fixed_amount=amount, metadata=line_meta)
            )
        else:
            await service.add_markup(
                boq_id,
                MarkupCreate.model_construct(
                    name=_DEDUCTIONS_NAME,
                    markup_type="fixed",
                    category="other",
                    fixed_amount=amount,
                    apply_to="direct_cost",
                    metadata=line_meta,
                ),
            )
        # First in the stack, so the percentage lines after it are taken on
        # the net amount (works less deductions), not on the works alone.
        await service.seat_import_deductions_first(boq_id)
    except Exception as exc:  # noqa: BLE001 - never abort an import on a markup
        errors.append({"ordinal": "", "code": "import_deductions_failed", "error": f"Deductions line failed: {exc}"})
        logger.warning("Deductions line for BOQ %s failed: %s", boq_id, exc)


async def _persist_imported_markups(
    boq_id: uuid.UUID,
    imported: "ImportedBOQ",  # noqa: F821 - resolved at call site
    *,
    service: BOQService,
    errors: list[dict[str, Any]],
) -> None:
    """Convert an importer's parsed markups into native ``BOQMarkup`` rows.

    Reads ``imported.metadata['markup_items']`` (the GAEB importer's parsed
    Zuschlagspositionen: ``{ordinal, it, it_markup_base, percentage}``) and
    attaches each at BOQ level via the service's ``add_markup`` so the rows
    are indistinguishable from manually entered markups and feed the same
    totals engine.

    Mapping (matches ``BOQMarkup`` / ``MarkupCreate`` semantics):
      * a parseable positive amount (``it``, the GAEB authoritative resulting
        surcharge) -> FIXED markup carrying that exact amount. GAEB computes
        ``<IT>`` against ITMarkup (the partial base = only the surcharged
        positions), so re-deriving it from the percentage against the full
        BOQ direct cost would inflate the total; the engine adds a fixed
        markup verbatim, so the LV reconciles to its declared grand total.
        The source percentage and partial base are kept in metadata.
      * otherwise a parseable positive ``percentage`` -> percentage markup on
        the subtotal (the unpriced X83 fallback where the file carries a
        Zuschlag percent but no ``<IT>``); clamped to the schema's 0..100 range.
      * a markup that maps to neither (no usable percentage or amount) is
        skipped SILENTLY here: an unpriced X83 legitimately ships its
        Zuschlagspositionen as empty placeholders the bidder prices later,
        and the importer already surfaces every parsed markup as a parse-time
        warning - repeating it as an import ERROR made the official
        certification file look broken.

    Failures here never abort the import (positions are already committed);
    each is appended to ``errors`` so the caller surfaces it.
    """
    from decimal import Decimal, InvalidOperation

    from app.modules.boq.schemas import MarkupCreate

    meta = getattr(imported, "metadata", None)
    markup_items = meta.get("markup_items") if isinstance(meta, dict) else None
    if not isinstance(markup_items, list) or not markup_items:
        return
    sheet_items = [mk for mk in markup_items if isinstance(mk, dict) and mk.get("source") == "sheet_export"]
    if sheet_items:
        # Our own CSV / Excel export read back: a new bill gets its markups again,
        # a bill that already has markups keeps them (a re-import is no second stack).
        if not await service.list_markups(boq_id):
            await _persist_sheet_markups(boq_id, sheet_items, service=service, errors=errors)
        markup_items = [mk for mk in markup_items if mk not in sheet_items]

    def _dec_or_none(raw: Any) -> Decimal | None:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            return None
        if not value.is_finite():
            return None
        return value

    for mk in markup_items:
        if not isinstance(mk, dict):
            continue
        ordinal = str(mk.get("ordinal") or "").strip()
        name = f"Zuschlag {ordinal}".strip() if ordinal else "Markup (GAEB)"
        pct = _dec_or_none(mk.get("percentage"))
        amount = _dec_or_none(mk.get("it"))
        try:
            if amount is not None and amount > 0:
                # GAEB authority: the <IT> is the exact resulting surcharge
                # amount, computed by the source against ITMarkup (the partial
                # base = sum of only the surcharged positions), NOT against the
                # full BOQ direct cost. Persist it as a FIXED markup so the
                # totals engine adds it verbatim and the LV reconciles to its
                # declared grand total. Re-deriving it from the percentage
                # against the full direct cost would inflate the total. The
                # original percentage and partial base are kept in metadata.
                data = MarkupCreate(
                    name=name,
                    markup_type="fixed",
                    category="overhead",
                    fixed_amount=amount,
                    apply_to="subtotal",
                    metadata={
                        "source": "gaeb_import",
                        "gaeb_ordinal": ordinal,
                        "gaeb_it": str(amount),
                        "gaeb_it_markup_base": str(mk.get("it_markup_base") or ""),
                        "gaeb_markup_percentage": str(pct) if pct is not None else "",
                    },
                )
            elif pct is not None and pct > 0:
                # Unpriced fallback (e.g. an X83 with a percentage but no <IT>):
                # clamp into the schema's [0, 100] band (a malformed file can
                # carry an out-of-range surcharge) and let the engine derive the
                # amount on the subtotal.
                pct_clamped = min(max(pct, Decimal("0")), Decimal("100"))
                data = MarkupCreate(
                    name=name,
                    markup_type="percentage",
                    category="overhead",
                    percentage=float(pct_clamped),
                    apply_to="subtotal",
                    metadata={
                        "source": "gaeb_import",
                        "gaeb_ordinal": ordinal,
                        "gaeb_it": str(amount) if amount is not None else "",
                        "gaeb_it_markup_base": str(mk.get("it_markup_base") or ""),
                        "gaeb_markup_percentage": str(pct),
                    },
                )
            else:
                # No percentage and no amount: an unpriced placeholder
                # Zuschlagsposition (normal in an X83 Angebotsaufforderung).
                # The importer's parse-time warning already surfaces it; an
                # error entry here would flag a conformant file as broken.
                continue
            await service.add_markup(boq_id, data)
        except Exception as exc:  # noqa: BLE001 - never abort an import on a markup
            errors.append({"ordinal": ordinal, "error": f"Markup persistence failed: {exc}"})
            logger.warning(
                "GAEB markup persistence error (BOQ %s, ord %s): %s",
                boq_id,
                ordinal,
                exc,
            )


async def _persist_sheet_markups(
    boq_id: uuid.UUID,
    items: list[dict[str, Any]],
    *,
    service: BOQService,
    errors: list[dict[str, Any]],
) -> None:
    """Recreate the markups an export of this application wrote under its Direct Cost line.

    A line with its definition (Metadata JSON) comes back as that markup, so a
    percentage keeps following the bill; an older file states only the amount,
    which comes back as a fixed amount so the bill total still agrees.
    """
    from app.modules.boq.schemas import MarkupCreate

    for order, mk in enumerate(items):
        name = str(mk.get("name") or "").strip() or "Markup"
        spec = mk.get("markup") if isinstance(mk.get("markup"), dict) else {}
        try:
            amount = Decimal(str(mk.get("it") or "0"))
            kind = str(spec.get("markup_type") or "")
            common = {
                "name": name,
                "category": str(spec.get("category") or "overhead"),
                "apply_to": str(spec.get("apply_to") or "direct_cost"),
                "is_active": bool(spec.get("is_active", True)),
                "sort_order": order,
                "metadata": {
                    **pricing_metadata(spec.get("pricing")),
                    "source": "sheet_import",
                    "exported_amount": str(amount),
                },
            }
            if kind == "percentage":
                data = MarkupCreate(
                    markup_type="percentage", percentage=float(Decimal(str(spec.get("percentage") or "0"))), **common
                )
            elif kind == "fixed":
                data = MarkupCreate(
                    markup_type="fixed", fixed_amount=Decimal(str(spec.get("fixed_amount") or "0")), **common
                )
            elif kind == "banded":
                data = MarkupCreate(markup_type="banded", **common)
            elif amount >= 0:
                data = MarkupCreate(markup_type="fixed", fixed_amount=amount, **{**common, "apply_to": "direct_cost"})
            else:
                continue
            await service.add_markup(boq_id, data)
        except Exception as exc:  # noqa: BLE001 - never abort an import on a markup
            errors.append({"ordinal": name, "error": f"Markup persistence failed: {exc}"})
            logger.warning("Sheet markup persistence error (BOQ %s, %s): %s", boq_id, name, exc)


@router.post(
    "/boqs/{boq_id}/import/auto/",
    summary="Auto-detect format and import BOQ positions",
    dependencies=[Depends(RequirePermission("boq.import"))],
)
async def import_boq_auto(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    file: UploadFile = File(
        ...,
        description=(
            "Any BOQ file. Dispatcher tries native importers (GAEB XML, "
            "BC3 / FIEBDC-3, Excel/CSV) first; falls back to smart_import "
            "(LLM) only on no match."
        ),
    ),
    service: BOQService = Depends(_get_service),
    session: SessionDep = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
    delete_missing: bool = Query(
        False,
        description=(
            "Round-trip delete (GitHub #360). When true and the upload is an "
            "Excel/CSV carrying a Position ID column, positions absent from "
            "the sheet are DELETED. Off by default; the response always "
            "reports how many WOULD be deleted so nothing is removed silently."
        ),
    ),
    background: bool = Query(
        False,
        description=(
            "Read and write the file in a background job and answer 202 with "
            "its ``job_id`` at once; poll ``GET /boqs/{boq_id}/import/jobs/"
            "{job_id}/`` for progress and, once it succeeded, the response "
            "the synchronous call would have given. The same file posted "
            "again to the same bill with the same options gets the same job "
            "back while it runs, so a retry never imports a bill twice; "
            "posted after it was imported, while what it imported is still "
            "there, it is answered 409 ``import_already_done`` with the date "
            "(see ``force``). A file no native reader claims is still "
            "answered synchronously."
        ),
    ),
    force: bool = Query(
        False,
        description=(
            "With ``background``: import the file again although it was "
            "imported into this bill before. Sent when the person chose "
            '"Import again" after the 409 ``import_already_done``.'
        ),
    ),
    column_mapping: str | None = Form(
        None,
        description=(
            "Spreadsheets only. A JSON object of column index to the field the "
            "column holds, for the columns the user changed in the import "
            'preview: {"3": "quantity", "5": ""}. The indices are those of '
            "metadata.original_columns in the preview; an empty string leaves "
            "the column out; every column not named keeps the importer's own "
            "reading."
        ),
    ),
    skip_position_ids: str | None = Form(None, description=_FORM_SKIP_DOC),
    accept_position_ids: str | None = Form(None, description=_FORM_ACCEPT_DOC),
    delete_position_ids: str | None = Form(None, description=_FORM_DELETE_DOC),
    overwrite_conflicts: bool = Form(False, description=_FORM_OVERWRITE_DOC),
) -> dict[str, Any]:
    """Auto-detect a BOQ upload's format and dispatch to the matching importer.

    Walks :data:`REGISTERED_IMPORTERS` in order, calling ``detect()`` on
    each with the first 4 KB of the upload + the filename. The first
    importer whose ``detect()`` returns ``True`` wins; its ``parse()`` is
    invoked on the full buffer and the resulting positions persisted
    via :func:`_persist_imported_boq`.

    Excel/CSV uploads that carry the exported Position ID column round-trip:
    a row whose id belongs to THIS BOQ updates that position in place
    instead of duplicating it (a foreign id can never update across the
    boundary). Other formats behave exactly as before (all rows created).

    On no match the route delegates to the existing :func:`smart_import`
    (LLM) path so legacy ``smart_import`` behaviour remains the
    last-chance fallback.

    With ``background=true`` and a native reader, the answer is 202
    ``{job_id, status, progress_percent, phase, reused}`` instead.

    Returns:
        ``{imported, skipped, errors, warnings, source_format,
          format_id, currency, validation_report, metadata, method}``.
    """
    # Import here to avoid a circular at module load (importers package
    # depends on ``app.core.file_signature`` which is fine, but the
    # registry is consulted only at request time).
    from app.modules.boq.importers import REGISTERED_IMPORTERS

    # Verify BOQ exists AND the caller owns its project (IDOR guard).
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # Refuse a locked bill up front with the lock's own 409. Past this point
    # every row write is caught and collected per row, so a lock found there
    # came back as a row error (or a 200 with nothing imported) instead.
    await service._ensure_boq_writable(boq_id)

    content = await read_upload_limited(file, "model", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    file_name = file.filename or "upload"
    from app.modules.boq.importers.excel import column_mapping_warning

    overrides = _read_column_mapping(column_mapping)
    choices = _read_apply_choices(skip_position_ids, accept_position_ids, delete_position_ids, overwrite_conflicts)

    head = content[:4096]
    chosen: type | None = None
    for importer in REGISTERED_IMPORTERS:
        try:
            if importer.detect(head, file_name):
                chosen = importer
                break
        except Exception as exc:  # noqa: BLE001 - detect() must never raise
            logger.warning(
                "Importer %s.detect() raised on %s: %s",
                importer.__name__,
                file_name,
                exc,
            )
            continue

    if chosen is None:
        # No native importer claimed the file - fall back to smart_import
        # (LLM). Reset the upload buffer's position so smart_import can
        # re-read it. UploadFile's underlying SpooledTemporaryFile
        # supports seek() on the in-memory and on-disk variants alike.
        try:
            await file.seek(0)
        except Exception:  # noqa: BLE001 - best-effort, smart_import is robust
            pass
        # Smart import owns its own Deprecation header but that is fine -
        # the dispatcher is the path the caller wanted, so we set our own
        # method marker on the response.
        from fastapi import Response as _Response

        fallback_response = _Response()
        result = await smart_import(
            boq_id=boq_id,
            user_id=user_id,
            payload=payload,
            response=fallback_response,
            file=file,
            service=service,
            session=session,
        )
        result["method"] = "smart_fallback"
        result["format_id"] = "smart"
        if overrides:
            result["warnings"] = [*(result.get("warnings") or []), column_mapping_warning("format")]
        return result

    if background:
        from app.modules.boq.import_jobs import enqueue_boq_import

        job = await enqueue_boq_import(
            session,
            boq_id=boq_id,
            actor_id=user_id,
            content=content,
            file_name=file_name,
            format_id=chosen.format_id,
            delete_missing=delete_missing,
            column_mapping=column_mapping,
            force=force,
            choices=choices.to_json() if choices is not None else None,
        )
        response.status_code = status.HTTP_202_ACCEPTED
        return job

    return await _run_native_import(
        boq_id,
        chosen,
        content,
        file_name=file_name,
        overrides=overrides,
        delete_missing=delete_missing,
        actor_id=user_id,
        service=service,
        choices=choices,
    )


@router.get(
    "/boqs/{boq_id}/import/jobs/{job_id}/",
    summary="Progress and result of a background BOQ import",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq_import_job(
    boq_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> dict[str, Any]:
    """The state of an import started with ``POST /import/auto/?background=true``.

    ``{job_id, status, progress_percent, phase}``, plus ``result`` (what the
    synchronous import would have answered) once it succeeded, or ``error``
    (the reason the file was refused, worded for the reader, or null for an
    internal failure) once it failed. A job is found only through the bill it
    imports into, by someone with access to that bill.
    """
    from app.modules.boq.import_jobs import read_boq_import_job

    await _verify_boq_owner(session, boq_id, user_id, payload)
    return await read_boq_import_job(session, boq_id=boq_id, job_id=job_id)


def _unexpected_parse_failure(chosen: type) -> dict[str, Any]:
    """The 400 ``detail`` for an importer that failed in a way it did not word itself.

    Coded like an :class:`ImporterParseError` detail, so the import dialog
    words it in the reader's language; ``format`` is the importer's id.
    """
    return {
        "code": "import_parse_unexpected",
        "params": {"format": chosen.format_id},
        "message": f"Could not read the file as {chosen.display_name}.",
    }


async def _run_native_import(
    boq_id: uuid.UUID,
    chosen: type,
    content: bytes,
    *,
    file_name: str,
    overrides: dict[int, str] | None,
    delete_missing: bool,
    actor_id: uuid.UUID | None,
    service: BOQService,
    on_phase: Callable[[str], Awaitable[None]] | None = None,
    append_on_collision: bool = False,
    choices: ApplyChoices | None = None,
) -> dict[str, Any]:
    """Read ``content`` with the importer ``chosen`` and write it into the bill: the body of ``/import/auto/``.

    The synchronous route and the background import job both run it, so a
    job's result is exactly the response the route would have given.
    ``on_phase`` hears ``"writing"`` once the file is read and
    ``"validating"`` once the rows are committed.

    Raises:
        HTTPException 400: the file could not be read as ``chosen``'s format.
    """
    from app.modules.boq.importers import ImportedBOQ, ImporterParseError

    try:
        imported_boq: ImportedBOQ = await _parse_with_mapping(chosen, content, overrides)
    except ImporterParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.as_detail(),
        ) from exc
    except Exception as exc:  # noqa: BLE001 - log + sanitise
        logger.exception(
            "Importer %s.parse() unexpected failure on BOQ %s: %s",
            chosen.__name__,
            boq_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_unexpected_parse_failure(chosen),
        ) from exc

    if on_phase is not None:
        await on_phase("writing")
    apply_summary = await _persist_imported_boq(
        boq_id,
        imported_boq,
        file_name=file_name,
        service=service,
        delete_missing=delete_missing,
        actor_id=actor_id,
        append_on_collision=append_on_collision,
        choices=choices,
    )
    created = int(apply_summary["created"])
    updated = int(apply_summary["updated"])
    deleted = int(apply_summary["deleted"])
    persistence_errors = apply_summary["apply_errors"]
    errors = imported_boq.errors + persistence_errors
    # A row held back as stale is a reported outcome, not a failed import.
    hard_errors = [e for e in errors if e.get("error") != "stale_row"]
    if (
        not (created + updated + deleted + int(apply_summary["unchanged"]) + int(apply_summary.get("stale", 0)))
        and hard_errors
    ):
        first = hard_errors[0]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "import_persistence_failed",
                "message": f"Import failed: {first.get('error', 'No rows could be imported')}",
            },
        )

    # Persist top-level import metadata so the round-trip exporter can
    # reproduce the original layout.
    if (created + updated) > 0:
        try:
            boq_obj = await service.get_boq(boq_id)
            meta = dict(boq_obj.metadata_) if isinstance(boq_obj.metadata_, dict) else {}
            meta["last_import"] = {
                "source_filename": file_name,
                "source_format": imported_boq.source_format,
                "format_id": chosen.format_id,
                "currency": imported_boq.currency,
                "total_imported": created,
                "total_updated": updated,
                "import_date": datetime.now(UTC).isoformat(),
                **imported_boq.metadata,
            }
            boq_obj.metadata_ = meta
            await service.session.flush()
            await service.session.commit()
        except Exception:
            logger.warning(
                "Failed to persist auto-import metadata for BOQ %s",
                boq_id,
                exc_info=True,
            )

    # What the file held and the bill did not take, stored with the import so
    # the validation below (rule boq_quality.exchange_fidelity) can see it.
    fidelity = await _record_import_fidelity(
        boq_id,
        chosen.format_id,
        imported_boq,
        content,
        file_name=file_name,
        persistence_errors=persistence_errors,
        actor_id=actor_id,
        service=service,
    )

    # Run inline validation using the importer's declared rule packs
    # (philosophy: validation is a first-class citizen of every import).
    validation_report = None
    if (created + updated) > 0:
        if on_phase is not None:
            await on_phase("validating")
        validation_report = await _run_import_validation(boq_id, service, service.session)

    logger.info(
        "Auto-import (%s) for BOQ %s: created=%d, updated=%d, deleted=%d, skipped=%d, errors=%d",
        chosen.format_id,
        boq_id,
        created,
        updated,
        deleted,
        imported_boq.skipped,
        len(imported_boq.errors) + len(persistence_errors),
    )

    return {
        # ``imported`` == created rows (kept for backwards compatibility).
        "imported": created,
        "created": created,
        "updated": updated,
        "unchanged": int(apply_summary["unchanged"]),
        "deleted": deleted,
        "would_delete": int(apply_summary["would_delete"]),
        "round_trip": bool(apply_summary["round_trip"]),
        "kept": int(apply_summary.get("kept", 0)),
        "stale": int(apply_summary.get("stale", 0)),
        "skipped": imported_boq.skipped,
        "errors": imported_boq.errors + persistence_errors,
        "warnings": imported_boq.warnings,
        "problems": apply_summary["problems"],
        "source_format": imported_boq.source_format,
        "format_id": chosen.format_id,
        "currency": imported_boq.currency,
        "validation_report": validation_report,
        "fidelity": fidelity,
        "metadata": imported_boq.metadata,
        "method": "native",
        "summary": {
            "created": created,
            "updated": updated,
            "unchanged": int(apply_summary["unchanged"]),
            "skipped": imported_boq.skipped,
            "deleted": deleted,
            "would_delete": int(apply_summary["would_delete"]),
            "delete_missing": delete_missing,
            "round_trip": bool(apply_summary["round_trip"]),
        },
    }


async def _record_import_fidelity(
    boq_id: uuid.UUID,
    format_id: str,
    imported_boq: "ImportedBOQ",
    content: bytes,
    *,
    file_name: str,
    persistence_errors: list[dict[str, Any]],
    actor_id: uuid.UUID | None,
    service: BOQService,
) -> dict[str, Any] | None:
    """Build and store the import's fidelity report; the report as returned, or ``None``.

    Rows the bill refused on write are added to what the reader itself left
    behind. Never raises: the positions are already committed.
    """
    from app.modules.boq.exchange_fidelity import analyze_import
    from app.modules.boq.exchange_fidelity_service import record_report

    try:
        report = analyze_import(format_id, imported_boq, content)
        for err in persistence_errors:
            report.add(
                "error",
                "rejected_row",
                "row",
                position_ref=str(err.get("ordinal") or ""),
                detail=str(err.get("error") or ""),
            )
        project_id = await service.position_repo.project_id_for_boq(boq_id)
        row = await record_report(
            service.session,
            boq_id=boq_id,
            report=report,
            file_name=file_name,
            user_id=actor_id,
            project_id=project_id,
        )
        out = report.to_dict()
        out["id"] = str(row.id) if row is not None else None
    except Exception:  # noqa: BLE001 - diagnostics, never fail an import
        logger.warning("Import fidelity report failed for BOQ %s", boq_id, exc_info=True)
        return None
    # The file as received, so the bill can later be checked against it and
    # answered in the same exchange format (an X83 is answered by an X86).
    from app.modules.boq.exchange_source import record_source

    await record_source(
        service.session,
        boq_id,
        project_id=project_id,
        format_id=format_id,
        imported=imported_boq,
        content=content,
        file_name=file_name,
        user_id=str(actor_id) if actor_id else None,
    )
    return out


async def _record_legacy_sheet_fidelity(
    boq_id: uuid.UUID,
    content: bytes,
    *,
    file_name: str,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    skipped: int,
    actor_id: uuid.UUID | None,
    service: BOQService,
) -> dict[str, Any] | None:
    """Fidelity report of a spreadsheet import done by the legacy route.

    The registered reader supplies what the sheet held and the bill cannot
    carry; the rows this route rejected, warned about and skipped replace the
    reader's own tallies, so the report states what actually happened.
    """
    from dataclasses import replace

    from app.modules.boq.importers.excel import ExcelImporter

    try:
        parsed = await ExcelImporter.parse(content, locale=get_locale())
        imported = replace(parsed, errors=list(errors), warnings=list(warnings), skipped=skipped)
    except Exception:  # noqa: BLE001 - the unparsable case was already answered by the route
        logger.warning("Spreadsheet fidelity read failed for BOQ %s", boq_id, exc_info=True)
        return None
    return await _record_import_fidelity(
        boq_id,
        ExcelImporter.format_id,
        imported,
        content,
        file_name=file_name,
        persistence_errors=[],
        actor_id=actor_id,
        service=service,
    )


# ── Import preview endpoint ─────────────────────────────────────────────────

_PREVIEW_MAX_POSITIONS = 500


@router.post(
    "/import/preview/",
    summary="Preview a BOQ file without importing",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def import_preview(
    file: UploadFile = File(
        ...,
        description=(
            "Any BOQ file. The dispatcher tries native importers (GAEB XML, "
            "BC3 / FIEBDC-3, Excel/CSV) and returns parsed positions as "
            "JSON without persisting anything."
        ),
    ),
    column_mapping: str | None = Form(
        None,
        description=(
            "Spreadsheets only. A JSON object of column index to the field the "
            "column holds, for the columns the user changed in the import "
            'preview: {"3": "quantity", "5": ""}. The indices are those of '
            "metadata.original_columns in the preview; an empty string leaves "
            "the column out; every column not named keeps the importer's own "
            "reading."
        ),
    ),
) -> dict[str, Any]:
    """Parse a BOQ upload and return positions without persisting to the database.

    Walks :data:`REGISTERED_IMPORTERS` in order, calling ``detect()`` on
    each with the first 4 KB of the upload + the filename. The first
    importer whose ``detect()`` returns ``True`` wins; its ``parse()`` is
    invoked on the full buffer. Unlike ``/import/auto/``, this endpoint
    never writes to the database and never falls back to the LLM path.

    The response is capped at 500 positions. When the parsed file contains
    more, ``truncated`` is set to ``True`` and the aggregate counts still
    reflect the entire file.

    Returns:
        :class:`~app.modules.boq.schemas.ImportPreviewResponse` as a dict.
    """
    from app.modules.boq.importers import REGISTERED_IMPORTERS, ImportedBOQ, ImporterParseError
    from app.modules.boq.schemas import ImportPreviewPosition, ImportPreviewResponse

    content = await read_upload_limited(file, "estimate", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    file_name = file.filename or "upload"
    overrides = _read_column_mapping(column_mapping)

    head = content[:4096]
    chosen: type | None = None
    for importer in REGISTERED_IMPORTERS:
        try:
            if importer.detect(head, file_name):
                chosen = importer
                break
        except Exception as exc:  # noqa: BLE001 - detect() must never raise
            logger.warning(
                "Preview: importer %s.detect() raised on %s: %s",
                importer.__name__,
                file_name,
                exc,
            )
            continue

    if chosen is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No native importer recognised this file format. "
                "Supported formats: GAEB XML, BC3 / FIEBDC-3, XPWE, Excel (.xlsx, .xls), CSV."
            ),
        )

    try:
        imported_boq: ImportedBOQ = await _parse_with_mapping(chosen, content, overrides)
    except ImporterParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.as_detail(),
        ) from exc
    except Exception as exc:  # noqa: BLE001 - log + sanitise
        logger.exception(
            "Preview: importer %s.parse() unexpected failure: %s",
            chosen.__name__,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_unexpected_parse_failure(chosen),
        ) from exc

    all_positions = imported_boq.positions
    total_positions = len(all_positions)
    total_sections = sum(1 for p in all_positions if p.is_section)
    truncated = total_positions > _PREVIEW_MAX_POSITIONS

    preview_positions = [
        ImportPreviewPosition(
            ordinal=p.ordinal,
            description=p.description,
            unit=p.unit,
            quantity=p.quantity,
            unit_rate=p.unit_rate,
            total=p.quantity * p.unit_rate,
            is_section=p.is_section,
            classification=p.classification,
            metadata=p.metadata,
        )
        for p in all_positions[:_PREVIEW_MAX_POSITIONS]
    ]

    response = ImportPreviewResponse(
        source_format=imported_boq.source_format,
        currency=imported_boq.currency,
        total_positions=total_positions,
        total_sections=total_sections,
        skipped=imported_boq.skipped,
        positions=preview_positions,
        warnings=imported_boq.warnings,
        errors=imported_boq.errors,
        metadata=imported_boq.metadata,
        truncated=truncated,
    )

    from app.modules.boq.exchange_fidelity import analyze_import

    out = response.model_dump()
    try:
        out["fidelity"] = analyze_import(chosen.format_id, imported_boq, content).to_dict()
    except Exception:  # noqa: BLE001 - the preview stands without the report
        logger.warning("Import preview fidelity report failed for %s", file_name, exc_info=True)
        out["fidelity"] = None
    return out


def _read_column_mapping(raw: str | None) -> dict[int, str] | None:
    """The ``column_mapping`` form field, or a 422 that says what is wrong with it."""
    from app.modules.boq.importers.excel import parse_column_mapping

    try:
        return parse_column_mapping(raw)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


async def _parse_with_mapping(
    chosen: type,
    content: bytes,
    overrides: dict[int, str] | None,
) -> "ImportedBOQ":
    """Parse with the importer the dispatcher chose, laying the user's column mapping over a spreadsheet.

    Any other format has no columns to map, so the mapping is noted as not
    used rather than dropped without a word.
    """
    from app.modules.boq.importers.excel import ExcelImporter, column_mapping_warning

    if chosen is ExcelImporter:
        return await ExcelImporter.parse(content, locale=get_locale(), column_mapping=overrides)
    imported = await chosen.parse(content, locale=get_locale())
    if overrides:
        imported.warnings.append(column_mapping_warning("format"))
    return imported


# ── Smart import helpers ─────────────────────────────────────────────────────


def _extract_from_pdf(content: bytes) -> dict[str, Any]:
    """Extract text and tables from a PDF file.

    Uses pdfplumber to extract tabular data first, falling back to plain text.

    Args:
        content: Raw PDF file bytes.

    Returns:
        Dict with ``text`` (extracted content) and ``structured`` flag.
    """
    import pdfplumber

    text_parts: list[str] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            if tables:
                for table in tables:
                    for row in table:
                        text_parts.append("\t".join(str(cell or "") for cell in row))
            else:
                page_text = page.extract_text()
                if page_text:
                    text_parts.append(page_text)

    return {"text": "\n".join(text_parts), "structured": False}


def _extract_from_image(content: bytes, ext: str) -> dict[str, Any]:
    """Prepare an image for AI vision analysis.

    Encodes the raw image bytes as base64 and determines the MIME type.

    Args:
        content: Raw image file bytes.
        ext: File extension (e.g. ``jpg``, ``png``).

    Returns:
        Dict with ``image_base64``, ``mime``, empty ``text``, and ``structured`` flag.
    """
    import base64

    mime = f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}"
    b64 = base64.b64encode(content).decode()
    return {"text": "", "image_base64": b64, "mime": mime, "structured": False}


def _extract_from_excel_for_smart(content: bytes) -> dict[str, Any]:
    """Extract data from Excel for smart import.

    Tries to parse as structured rows first. If columns can be detected, returns
    structured data. Otherwise returns the raw cell text for AI processing.

    Args:
        content: Raw Excel file bytes.

    Returns:
        Dict with ``text``, ``structured`` flag, and optionally ``rows``.
    """
    try:
        rows, meta = _parse_rows_from_excel(content)
        if rows:
            # Check if we have enough structure for a direct import
            has_description = any(r.get("description") for r in rows)
            if has_description:
                return {
                    "text": "",
                    "structured": True,
                    "rows": rows,
                    "row_numbers": meta.get("row_numbers"),
                    "header_language": meta.get("header_language"),
                    "sheet_notes": meta.get("sheet_notes"),
                }
    except Exception:
        logger.debug("Smart import: structured Excel parsing failed, using raw text", exc_info=True)

    # Fall back to extracting raw text from all cells
    from app.modules.boq.importers import ImporterParseError
    from app.modules.boq.importers._workbook import open_workbook

    try:
        wb = open_workbook(content)
    except ImporterParseError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.as_detail()) from exc
    except Exception as exc:  # noqa: BLE001 - a broken archive raises whatever openpyxl or zipfile chose
        # A file named .xlsx that is not a readable workbook (truncated, renamed,
        # corrupt) used to escape as a 500 and the editor showed "Internal server
        # error". It is the reader's file, so it is a 400 worded in their language.
        logger.warning("Smart import: workbook could not be opened (%s): %s", type(exc).__name__, exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "spreadsheet_unreadable",
                "params": {},
                "message": "The spreadsheet could not be read. Open it, save it again as .xlsx and import that file.",
            },
        ) from exc
    ws = wb.active
    text_parts: list[str] = []
    if ws is not None:
        for row in ws.iter_rows(values_only=True):
            cells = [str(cell or "") for cell in row]
            line = "\t".join(cells).strip()
            if line:
                text_parts.append(line)
    wb.close()
    return {"text": "\n".join(text_parts), "structured": False}


def _extract_from_csv_for_smart(content: bytes) -> dict[str, Any]:
    """Extract data from CSV for smart import.

    Tries structured parsing first. If column detection fails, falls back to
    raw text extraction for AI processing.

    Args:
        content: Raw CSV file bytes.

    Returns:
        Dict with ``text``, ``structured`` flag, and optionally ``rows``.
    """
    try:
        rows, meta = _parse_csv(content)
        if rows:
            has_description = any(r.get("description") for r in rows)
            if has_description:
                return {
                    "text": "",
                    "structured": True,
                    "rows": rows,
                    "row_numbers": meta.get("row_numbers"),
                    "header_language": meta.get("header_language"),
                }
    except Exception:
        logger.debug("Smart import: structured CSV parsing failed, using raw text", exc_info=True)

    # Fall back to raw text
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = content.decode("latin-1", errors="replace")

    return {"text": text, "structured": False}


async def _extract_from_cad(content: bytes, ext: str, filename: str) -> dict[str, Any]:
    """Extract data from a CAD/BIM file using DDC Community converters.

    Saves the uploaded file to a temp directory, runs the appropriate DDC
    converter (.exe) to produce an Excel file, then parses the Excel output
    into an element summary for AI processing.

    Args:
        content: Raw CAD file bytes.
        ext: Lowercase file extension without dot (e.g. ``"rvt"``).
        filename: Original file name for temp file creation.

    Returns:
        Dict with ``text`` (element summary), ``structured`` flag, and metadata.
        If no converter is installed, returns a helpful message with download link.
    """
    from app.modules.boq.cad_import import (
        ConverterUnavailableError,
        conversion_failed_detail,
        convert_cad_to_excel,
        ensure_converter_async,
        parse_cad_excel,
        summarize_cad_elements,
    )
    from app.modules.boq.dxf_native import is_natively_readable

    # Resolve the converter, auto-downloading it on first use if missing.
    # Only when it genuinely cannot be provisioned (unsupported platform /
    # download failed) do we fall back to the help message + the
    # ``cad_no_converter`` flag the AI summary path branches on.
    #
    # Formats the platform reads in-process skip this entirely. A .dxf needs no
    # binary, so demanding one here would answer "no converter available" for a
    # file the next call reads without difficulty.
    try:
        if not is_natively_readable(ext):
            await ensure_converter_async(ext)
    except ConverterUnavailableError as exc:
        return {
            "text": (
                f"CAD file detected (.{ext}) but no DDC converter is available.\n{exc}\n"
                f"You can also place the converter .exe files in one of:\n"
                f"  - converters/bin/ (project root)\n"
                f"  - ~/.openestimator/converters/\n"
                f"  - Set OPENESTIMATOR_CONVERTERS_DIR environment variable"
            ),
            "structured": False,
            "cad_no_converter": True,
        }

    # Strip any directory components from the uploaded filename before
    # we use it to build a path inside the tempdir. Without this a
    # filename like "../../etc/passwd" would land outside ``tmpdir``.
    safe_name = Path(filename).name
    if not safe_name or safe_name in ("..", "."):
        raise HTTPException(status_code=400, detail="Invalid filename")

    # Save to temp dir, convert, parse
    with tempfile.TemporaryDirectory() as tmpdir:
        input_path = Path(tmpdir) / safe_name
        input_path.write_bytes(content)

        output_dir = Path(tmpdir) / "output"
        output_dir.mkdir()

        excel_path = await convert_cad_to_excel(input_path, output_dir, ext)
        if not excel_path:
            return {
                "text": conversion_failed_detail(ext),
                "structured": False,
            }

        elements = parse_cad_excel(excel_path)
        summary = summarize_cad_elements(elements)

        return {
            "text": summary,
            "structured": False,
            "cad_elements": len(elements),
            "cad_format": ext,
        }


# ── Smart import endpoint ────────────────────────────────────────────────────

# The extensions the smart-import dispatch below really handles, grouped by the
# extractor that reads each one. The refusal message joins the union instead of
# restating it: it used to be a hand-written list that had lost xls, jpeg and
# bmp, so three formats this endpoint happily accepts were named as unsupported
# to whoever uploaded something else.
_SMART_IMPORT_EXCEL_EXTS: tuple[str, ...] = ("xlsx", "xls")
_SMART_IMPORT_IMAGE_EXTS: tuple[str, ...] = ("jpg", "jpeg", "png", "tiff", "bmp")
_SMART_IMPORT_CAD_EXTS: tuple[str, ...] = ("rvt", "ifc", "dwg")
_SMART_IMPORT_EXTS: frozenset[str] = frozenset(
    _SMART_IMPORT_EXCEL_EXTS + ("csv", "pdf") + _SMART_IMPORT_IMAGE_EXTS + _SMART_IMPORT_CAD_EXTS
)


async def _native_spreadsheet_import(content: bytes) -> "ImportedBOQ | None":
    """The spreadsheet importer's reading of an upload, or ``None`` when it has none.

    ``None`` means the file is not a workbook the importer can open at all;
    a reading with no positions still comes back, carrying the errors that
    say why.
    """
    from app.modules.boq.importers import ImporterParseError
    from app.modules.boq.importers.excel import ExcelImporter

    try:
        return await ExcelImporter.parse(content, locale=get_locale())
    except ImporterParseError:
        return None
    except Exception:  # noqa: BLE001 - the text extraction below still gets its chance
        logger.debug("Smart import: native spreadsheet reading failed", exc_info=True)
        return None


async def _smart_native_result(
    boq_id: uuid.UUID,
    imported_boq: "ImportedBOQ",
    file_name: str,
    service: BOQService,
    user_id: str,
) -> dict[str, Any]:
    """Persist a native spreadsheet reading and validate it, in the smart route's shape."""
    apply_summary = await _persist_imported_boq(
        boq_id,
        imported_boq,
        file_name=file_name,
        service=service,
        actor_id=user_id,
    )
    created = int(apply_summary["created"])
    updated = int(apply_summary["updated"])
    validation_report = None
    if (created + updated) > 0:
        validation_report = await _run_import_validation(boq_id, service, service.session)
    logger.info(
        "Smart import (native) for BOQ %s: created=%d, updated=%d, skipped=%d",
        boq_id,
        created,
        updated,
        imported_boq.skipped,
    )
    return {
        "imported": created,
        "updated": updated,
        "unchanged": int(apply_summary["unchanged"]),
        "skipped": imported_boq.skipped,
        "errors": imported_boq.errors + apply_summary["apply_errors"],
        "warnings": imported_boq.warnings,
        "total_items": len(imported_boq.positions) + imported_boq.skipped,
        "source_format": imported_boq.source_format,
        "currency": imported_boq.currency,
        "metadata": imported_boq.metadata,
        "validation_report": validation_report,
        "method": "direct",
        "model_used": None,
    }


@router.post(
    "/boqs/{boq_id}/import/smart/",
    summary="Smart import: any file via AI (deprecated - use /import/auto/)",
    dependencies=[Depends(RequirePermission("boq.import"))],
)
async def smart_import(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    response: Response,
    file: UploadFile = File(
        ...,
        description=(
            "Any document file (Excel, CSV, PDF, image, or CAD/BIM). Accepted extensions: "
            ".xlsx, .xls, .csv, .pdf, .jpg, .jpeg, .png, .tiff, .bmp, .rvt, .ifc, .dwg"
        ),
    ),
    service: BOQService = Depends(_get_service),
    session: SessionDep = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Smart import: parse ANY file into BOQ positions using AI.

    .. deprecated::
        Epic I5 - clients should call ``POST /import/auto/`` instead.
        The dispatcher picks a native importer first (GAEB / BC3 /
        Excel) and only falls back to the LLM smart path on no match,
        which is usually what callers actually want. This route remains
        supported for backwards compatibility but emits a
        ``Deprecation: true`` response header.

    Accepted extensions: .xlsx, .xls, .csv, .pdf, .jpg, .jpeg, .png, .tiff,
    .bmp, .rvt, .ifc, .dwg

    For structured Excel/CSV with
    recognisable column headers, performs a direct import. For CAD/BIM
    files, runs a DDC converter to extract element data. Otherwise,
    sends the extracted text (or image) to the user's configured AI
    provider for intelligent parsing into BOQ positions.

    Returns:
        Summary with imported/error counts, method used, and AI model if applicable.
    """
    # Epic I5: deprecation signal - clients should migrate to /import/auto/.
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</api/v1/boq/boqs/{boq_id}/import/auto/>; rel="successor-version"'
    response.headers["Sunset"] = "Wed, 31 Dec 2026 23:59:59 GMT"

    # Verify BOQ exists AND the caller owns its project (IDOR guard).
    await _verify_boq_owner(session, boq_id, user_id, payload)
    # Refuse a locked bill up front with the lock's own 409. Past this point
    # every row write is caught and collected per row, so a lock found there
    # came back as a row error (or a 200 with nothing imported) instead.
    await service._ensure_boq_writable(boq_id)

    # Capture project currency for downstream LLM prompts.
    boq_obj = await service.get_boq(boq_id)
    _project_currency: str = ""
    try:
        from app.modules.projects.repository import ProjectRepository

        _proj = await ProjectRepository(session).get_by_id(boq_obj.project_id)
        _project_currency = (getattr(_proj, "currency", "") or "").strip()
    except Exception:  # noqa: BLE001 - currency is best-effort, prompt tolerates blank
        _project_currency = ""

    filename = (file.filename or "unknown").lower()
    ext = filename.rsplit(".", 1)[-1] if "." in filename else ""

    content = await read_upload_limited(file, "model", what="File")
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "spreadsheet_empty_file", "params": {}, "message": "Uploaded file is empty."},
        )

    # ── 1. Extract text/data based on file type ────────────────────────
    native: ImportedBOQ | None = None
    if ext in _SMART_IMPORT_EXCEL_EXTS:
        # BUG-UPLOAD01b: smart-import path used to skip the xlsx-bomb
        # guard that import_boq_excel calls - same DoS surface via this
        # endpoint. Apply the same defence here before parsing.
        from app.core.upload_guards import reject_if_xlsx_bomb

        reject_if_xlsx_bomb(content)
        native = await _native_spreadsheet_import(content)
        extracted = (
            {"structured": False} if native is not None and native.positions else _extract_from_excel_for_smart(content)
        )
    elif ext == "csv":
        native = await _native_spreadsheet_import(content)
        extracted = (
            {"structured": False} if native is not None and native.positions else _extract_from_csv_for_smart(content)
        )
    elif ext == "pdf":
        extracted = _extract_from_pdf(content)
    elif ext in _SMART_IMPORT_IMAGE_EXTS:
        extracted = _extract_from_image(content, ext)
    elif ext in _SMART_IMPORT_CAD_EXTS:
        extracted = await _extract_from_cad(content, ext, file.filename or f"model.{ext}")
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"Unsupported file type: .{ext}. Supported: {', '.join(sorted(_SMART_IMPORT_EXTS))}."),
        )

    # ── 1b. Handle missing CAD converter (return early) ────────────────
    if extracted.get("cad_no_converter"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=extracted["text"],
        )

    # ── 2a. The spreadsheet reader /import/auto/ uses ─────────────────
    # A spreadsheet goes through the same importer as /import/auto/, so the
    # Hungarian workbook profiles, every item sheet of a workbook and the
    # import's validation run here too. This route is what the project page's
    # Import button posts to, and it read the item sheet on its own, so a
    # Hungarian chapter workbook lost its item codes and its sections and was
    # never validated.
    if native is not None and native.positions:
        return await _smart_native_result(boq_id, native, file.filename or "upload", service, user_id)

    # ── 2. Direct import for structured Excel/CSV ──────────────────────
    if extracted.get("structured") and extracted.get("rows"):
        # The same row reader ``/import/auto/`` uses: sections stay sections,
        # section totals, tax lines and the recap page are left out and
        # reported, and a row carrying an exported Position ID updates that
        # position instead of duplicating it. This branch used to create every
        # row, headings and totals included, as a priced "pcs" line.
        rows = extracted["rows"]
        imported_boq = _rows_to_positions(
            rows,
            source="smart_import",
            row_numbers=extracted.get("row_numbers"),
            header_language=extracted.get("header_language"),
            sheet_notes=extracted.get("sheet_notes"),
        )
        apply_summary = await _persist_imported_boq(
            boq_id,
            imported_boq,
            file_name=file.filename or "upload",
            service=service,
            actor_id=user_id,
        )
        created = int(apply_summary["created"])
        updated = int(apply_summary["updated"])
        errors = imported_boq.errors + apply_summary["apply_errors"]

        logger.info(
            "Smart import (direct) for BOQ %s: created=%d, updated=%d, skipped=%d, errors=%d",
            boq_id,
            created,
            updated,
            imported_boq.skipped,
            len(errors),
        )

        return {
            "imported": created,
            "updated": updated,
            "skipped": imported_boq.skipped,
            "errors": errors,
            "warnings": imported_boq.warnings,
            "total_items": len(rows),
            "method": "direct",
            "model_used": None,
        }

    # ── 3. AI-powered import ───────────────────────────────────────────
    from app.modules.ai.ai_client import call_ai, extract_json, resolve_provider_key_model
    from app.modules.ai.prompts import (
        CAD_IMPORT_PROMPT,
        SMART_IMPORT_PROMPT,
        SMART_IMPORT_VISION_PROMPT,
        SYSTEM_PROMPT,
    )
    from app.modules.ai.repository import AISettingsRepository

    settings_repo = AISettingsRepository(session)
    user_uuid = uuid.UUID(user_id)
    ai_settings = await settings_repo.get_by_user_id(user_uuid)

    try:
        provider, api_key, model_override = resolve_provider_key_model(ai_settings)
    except ValueError as exc:
        if native is not None:
            # No AI to hand the sheet to, and the spreadsheet reader has
            # already said why it found no lines (a header it could not read,
            # the sheets it left out). That report is what the user can act
            # on; "configure an AI provider" is not.
            return await _smart_native_result(boq_id, native, file.filename or "upload", service, user_id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # Build prompt
    image_b64: str | None = None
    image_mime: str = "image/jpeg"

    if extracted.get("image_base64"):
        # Image-based: use vision prompt
        prompt = SMART_IMPORT_VISION_PROMPT.format(filename=file.filename or "image")
        image_b64 = extracted["image_base64"]
        image_mime = extracted.get("mime", "image/jpeg")
    elif extracted.get("cad_format"):
        # CAD/BIM data: use specialized CAD prompt with larger context
        text_content = extracted.get("text", "")[:12000]
        if not text_content.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CAD conversion produced no element data. The file may be empty or corrupt.",
            )
        prompt = CAD_IMPORT_PROMPT.format(text=text_content, currency=_project_currency)
    else:
        # Text-based: use text prompt (truncate to 8000 chars for context window)
        text_content = extracted.get("text", "")[:8000]
        if not text_content.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not extract any text from the file. Try a different format.",
            )
        prompt = SMART_IMPORT_PROMPT.format(
            text=text_content,
            filename=file.filename or "document",
        )

    # Call AI
    try:
        raw_response, _tokens = await call_ai(
            provider=provider,
            api_key=api_key,
            system=SYSTEM_PROMPT,
            prompt=prompt,
            image_base64=image_b64,
            image_media_type=image_mime,
            max_tokens=4096,
            model=model_override,
        )
    except Exception as exc:
        logger.exception("Smart import AI call failed for BOQ %s: %s", boq_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI service error: {exc}",
        ) from exc

    items = extract_json(raw_response)
    if not isinstance(items, list):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI did not return a valid list of items. Please try again.",
        )

    # ── 4. Create positions from AI response ───────────────────────────
    is_cad_import = bool(extracted.get("cad_format"))
    import_source = "cad_import_ai" if is_cad_import else "smart_import_ai"

    imported = 0
    errors = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        try:
            description = str(item.get("description", "")).strip()
            if len(description) < 2:
                continue

            ordinal = str(item.get("ordinal", "")).strip()
            if not ordinal:
                prefix = "CAD" if is_cad_import else "AI"
                ordinal = f"{prefix}.{imported + 1:04d}"

            unit = str(item.get("unit", "lsum")).strip() or "lsum"

            try:
                quantity = float(item.get("quantity", 0))
            except (ValueError, TypeError):
                quantity = 0.0

            try:
                unit_rate = float(item.get("unit_rate", 0))
            except (ValueError, TypeError):
                unit_rate = 0.0

            classification = item.get("classification", {})
            if not isinstance(classification, dict):
                classification = {}

            position_data = PositionCreate(
                boq_id=boq_id,
                ordinal=ordinal,
                description=description,
                unit=unit,
                quantity=max(quantity, 0.0),
                unit_rate=max(unit_rate, 0.0),
                classification=classification,
                source=import_source,
                confidence=0.7,
            )
            await service.add_position(position_data)
            imported += 1
        except Exception as exc:
            errors.append(
                {
                    "item": str(item.get("description", "?"))[:100],
                    "error": str(exc),
                }
            )
            logger.warning(
                "Smart import AI item error at index %d for BOQ %s: %s",
                idx,
                boq_id,
                exc,
            )

    method = "cad_ai" if is_cad_import else "ai"
    logger.info(
        "Smart import (%s) for BOQ %s: imported=%d, errors=%d, provider=%s",
        method,
        boq_id,
        imported,
        len(errors),
        provider,
    )

    result: dict[str, Any] = {
        "imported": imported,
        "errors": errors,
        "total_items": len(items),
        "method": method,
        "model_used": provider,
    }
    if is_cad_import:
        result["cad_format"] = extracted.get("cad_format")
        result["cad_elements"] = extracted.get("cad_elements", 0)
    return result


# ── Sustainability / CO2 Calculator ──────────────────────────────────────────

from app.modules.boq.epd_materials import (
    EPD_CATEGORIES,
    EPD_INDEX,
    EU_CPR_BENCHMARKS,
    detect_epd_material,
    search_epd_materials,
)


def _co2_rating(benchmark_per_m2: float) -> tuple[str, str]:
    """Determine CO2 rating based on benchmark per m2."""
    if benchmark_per_m2 < 80:
        return "A", "Excellent"
    if benchmark_per_m2 < 150:
        return "B", "Good"
    if benchmark_per_m2 < 250:
        return "C", "Average"
    return "D", "Poor"


def _eu_cpr_compliance(gwp_per_m2_year: float) -> str:
    """Determine EU CPR 2024/3110 compliance level."""
    if gwp_per_m2_year <= EU_CPR_BENCHMARKS["excellent"]:
        return "excellent"
    if gwp_per_m2_year <= EU_CPR_BENCHMARKS["good"]:
        return "good"
    if gwp_per_m2_year <= EU_CPR_BENCHMARKS["acceptable"]:
        return "acceptable"
    return "non-compliant"


def _get_position_co2(pos: Any) -> dict[str, Any] | None:
    """Extract stored CO2 data from position metadata, or auto-detect."""
    meta = pos.metadata_ if hasattr(pos, "metadata_") else (pos.metadata or {})
    if isinstance(meta, dict) and "co2" in meta:
        return meta["co2"]
    return None


# ── Position Pareto / ABC ─────────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/abc-report/",
    response_model=AbcReport,
    summary="Pareto / ABC report of the bill's positions",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_abc_report(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> AbcReport:
    """Rank the bill's priced positions by total; A reaches about 80 % of the cost, B the next 15 %."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    bill = await service.priced_lines(boq_id)
    return build_abc_report(
        [
            {"id": p.id, "ordinal": p.ordinal, "description": p.description, "unit": p.unit, "total": p.total}
            for p in bill.lines
        ],
        bill.currency,
        bill.flags,
    )


# ── Resource Summary ──────────────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/resource-summary/",
    response_model=ResourceSummaryResponse,
    summary="Get resource summary",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_resource_summary(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> ResourceSummaryResponse:
    """Aggregate all resources across a BOQ's positions.

    Loads every position's ``metadata_.resources`` list, combines resources
    that share the same (name, type) key, sums quantities and costs, and
    groups totals by resource type (material, labor, equipment, etc.).

    When a position has no explicit resources in metadata, falls back to
    looking up the matching cost item from the database and using its
    ``components`` list as the resource data.

    Returns:
        ResourceSummaryResponse with per-type counts/totals and a flat
        resource list sorted by total_cost descending.
    """
    from decimal import Decimal as Money

    from app.core.currency_registry import money_quantum

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq_data = await service.get_boq_with_positions(boq_id)

    # Resolve the project's base currency + FX table so resources priced in a
    # foreign currency are converted to the base before they are aggregated.
    # Without this the per-type totals and grand_total would blend currencies
    # (adding raw EUR and USD numbers). Mirrors BOQService.get_cost_breakdown;
    # foreign amounts without usable FX are excluded and reported separately.
    base_currency, fx_map = await service.get_export_fx(boq_id)
    _base_cur = (base_currency or "").strip().upper()

    # Aggregation key: (name_lower, type_lower) → accumulator
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    # Foreign-currency money excluded from ``grand_total`` without conversion,
    # keyed by the currency it is still in. Populated by ``_add_resource``.
    unconverted: dict[str, Money] = {}

    def _add_resource(
        raw: dict[str, Any],
        pos_id: str,
        pos_qty: float = 1.0,
        resource_idx: int | None = None,
    ) -> None:
        """Add a single resource dict to the aggregation map.

        ``resource_idx`` is captured so the frontend can fan a re-pick out
        to every (position, slot) where this aggregated resource lives.
        It is ``None`` only for synthetic resources derived from
        ``position.description`` (no real slot to patch).
        """
        name = str(raw.get("name", raw.get("code", ""))).strip()
        rtype = str(raw.get("type", "other")).strip().lower()
        if not name:
            return

        unit = str(raw.get("unit", "")).strip()
        try:
            qty = float(raw.get("quantity", 1.0))
            rate = float(raw.get("unit_rate", 0))
        except (ValueError, TypeError):
            return

        cost = Money(str(raw.get("quantity", 1.0))) * Money(str(raw.get("unit_rate", 0))) * Money(str(pos_qty))
        if not cost.is_finite():
            return
        # Unconvertible amounts are reported separately, never mixed into
        # base-currency totals or ABC percentages.
        rcur = str(raw.get("currency") or "").strip().upper()
        factor = resource_fx_factor(rcur, _base_cur, fx_map)
        if factor is None:
            unconverted[rcur] = unconverted.get(rcur, Money("0")) + cost
            cost = Money("0")
        else:
            cost *= Money(str(fx_map[rcur])) if rcur and _base_cur and rcur != _base_cur else Money("1")
        key = (name.lower(), rtype, unit.lower())

        if key not in agg:
            agg[key] = {
                "name": name,
                "type": rtype,
                "unit": unit,
                "total_quantity": 0.0,
                "total_cost": Money("0"),
                "rates": [],
                "positions": set(),
                # Variant surface - first-seen wins for the catalog/stats,
                # since variants are intrinsic to the abstract resource.
                "available_variants": None,
                "variant_stats": None,
                "currency": None,
                "resource_code": None,
                # Distinct (label, default) tuples observed across positions:
                # if all entries agree we surface that pick; mixed → "__mixed__".
                "variant_labels": set(),
                "variant_defaults": set(),
                "position_refs": [],
            }

        entry = agg[key]
        entry["total_quantity"] += qty * pos_qty
        entry["total_cost"] += cost
        entry["rates"].append(rate)
        entry["positions"].add(pos_id)

        # Capture variant catalog / stats / currency / code on first sighting.
        avail = raw.get("available_variants")
        if entry["available_variants"] is None and isinstance(avail, list) and len(avail) >= 2:
            entry["available_variants"] = avail
        vstats = raw.get("variant_stats") or raw.get("available_variant_stats")
        if entry["variant_stats"] is None and isinstance(vstats, dict):
            entry["variant_stats"] = vstats
        cur = raw.get("currency")
        if entry["currency"] is None and isinstance(cur, str) and cur:
            entry["currency"] = cur
        rc = raw.get("code")
        if entry["resource_code"] is None and isinstance(rc, str) and rc.strip():
            entry["resource_code"] = rc.strip()

        # Track current pick / default per position so the UI can show a
        # consistent pill (or flag "mixed" when positions disagree).
        variant = raw.get("variant")
        if isinstance(variant, dict):
            label = variant.get("label")
            if isinstance(label, str) and label:
                entry["variant_labels"].add(label)
        else:
            entry["variant_labels"].add("__unset__")
        vdef = raw.get("variant_default")
        if isinstance(vdef, str) and vdef in ("mean", "median"):
            entry["variant_defaults"].add(vdef)

        # Record a pointer back to this exact resource slot for fan-out
        # re-pick. Skip for synthetic rows (resource_idx is None) - they
        # have no slot to patch.
        if resource_idx is not None:
            entry["position_refs"].append(ResourcePositionRef(position_id=pos_id, resource_idx=resource_idx))

    for pos in boq_data.positions:
        # The lines the direct cost adds up, so the two totals describe the same work.
        if not is_priced_leaf(pos):
            continue
        meta = pos.metadata or {}
        resources = meta.get("resources")
        rows = [r for r in resources if isinstance(r, dict)] if isinstance(resources, list) else []
        line_currency = _currency_of_line(meta)
        if any(str(r.get("currency") or "").strip().upper() not in ("", _base_cur) for r in rows):
            line_currency = ""
        pos_qty = float(pos.quantity or 0) if hasattr(pos, "quantity") else 1.0

        if isinstance(resources, list) and len(resources) > 0:
            for idx, raw in enumerate(resources):
                if not isinstance(raw, dict):
                    continue
                own = raw if raw.get("currency") else {**raw, "currency": line_currency}
                _add_resource(own, str(pos.id), pos_qty=pos_qty, resource_idx=idx)
        else:
            # Fast heuristic: classify by description and create a synthetic resource
            desc = pos.description or ""
            if not desc.strip():
                continue
            rate = float(pos.unit_rate or 0) if hasattr(pos, "unit_rate") else 0.0
            total = rate * pos_qty
            if total == 0:
                continue
            cat = BOQService._classify_position_category(desc)
            _add_resource(
                {
                    "name": desc[:80],
                    "type": cat,
                    "unit": str(getattr(pos, "unit", "") or ""),
                    "quantity": pos_qty,
                    "unit_rate": rate,
                    "currency": line_currency,
                },
                str(pos.id),
            )

    # Build flat resource list sorted by total_cost descending
    from decimal import ROUND_HALF_UP as _RHU2
    from decimal import Decimal as _Dec2

    money_step = money_quantum(_base_cur) if _base_cur else _Dec2("0.01")
    resource_items: list[ResourceSummaryItem] = []
    for entry in agg.values():
        rates_list: list[float] = entry["rates"]
        # Quantity-weighted unit rate so avg_unit_rate * total_quantity
        # reconciles with total_cost. Fall back to the unweighted arithmetic
        # mean only when total_quantity is zero (no quantity to weight by).
        total_qty = entry["total_quantity"]
        if total_qty:
            avg_rate = _Dec2(str(entry["total_cost"])) / _Dec2(str(total_qty))
        else:
            avg_rate = _Dec2(str(sum(rates_list) / len(rates_list))) if rates_list else _Dec2("0")
        avg_rate = avg_rate.quantize(money_step, rounding=_RHU2)

        # Resolve consensus pick across positions:
        #   * single non-"__unset__" label  → that pick
        #   * many                          → "__mixed__"
        #   * only "__unset__"              → None (no explicit pick)
        labels: set[str] = entry["variant_labels"]
        explicit_labels = labels - {"__unset__"}
        if len(explicit_labels) == 1 and "__unset__" not in labels:
            current_label = next(iter(explicit_labels))
        elif len(explicit_labels) >= 2:
            current_label = "__mixed__"
        else:
            current_label = None

        defaults: set[str] = entry["variant_defaults"]
        variant_default = next(iter(defaults)) if len(defaults) == 1 else None

        resource_items.append(
            ResourceSummaryItem(
                name=entry["name"],
                type=entry["type"],
                unit=entry["unit"],
                total_quantity=round(entry["total_quantity"], 3),
                avg_unit_rate=avg_rate,
                total_cost=entry["total_cost"].quantize(money_step, rounding=_RHU2),
                positions_used=len(entry["positions"]),
                available_variants=entry["available_variants"],
                variant_stats=entry["variant_stats"],
                current_variant_label=current_label,
                variant_default=variant_default,
                # Totals are now base-currency denominated (foreign resources
                # were converted above), so report the base currency; fall back
                # to the first-seen resource currency when no base is set.
                currency=_base_cur or entry["currency"],
                resource_code=entry["resource_code"],
                position_refs=entry["position_refs"],
            )
        )

    # v3 §10 - item.total_cost is Decimal now; sort key still works.
    resource_items.sort(key=lambda r: r.total_cost, reverse=True)

    # Dedupe variant pickers across summary rows. Two collapse scenarios:
    #   1. Two rows share the same ``resource_code`` (CWICR
    #      KADX_KATO_KAKASA_KATO: two component rows under KALI-RI-KATO-KANE
    #      with identical 3-variant catalogs).
    #   2. Two rows carry the same variant-label set even with different
    #      codes - happens when a position persisted the synthetic top-level
    #      resource alongside a component that mirrors it (BG_SOFIA shape:
    #      "Стоманени конструкции" appears as both the cost item's top
    #      variants and as component[0]).
    # In both cases strip ``available_variants`` / ``variant_stats`` from
    # secondary rows so the UI only renders one ▾N picker per unique
    # catalog. Picker fan-out via ``position_refs`` covers all linked
    # positions already.
    seen_codes: set[str] = set()
    seen_hashes: set[str] = set()
    for it in resource_items:
        if not it.available_variants:
            continue
        label_hash = "|".join((v.get("label") or "").strip() for v in it.available_variants if isinstance(v, dict))
        already = (it.resource_code and it.resource_code in seen_codes) or (label_hash and label_hash in seen_hashes)
        if already:
            it.available_variants = None
            it.variant_stats = None
            it.current_variant_label = None
            it.variant_default = None
        else:
            if it.resource_code:
                seen_codes.add(it.resource_code)
            if label_hash:
                seen_hashes.add(label_hash)

    # v3 §10 - totals stay in Decimal so cents don't drift. ABC percentages
    # are ratios (0-100) and stay float - they index into the response's
    # ``abc_percentage`` field which is still float.
    from decimal import ROUND_HALF_UP as _RHU
    from decimal import Decimal as _Dec

    Decimal = _Dec  # alias for clarity in the rest of this block

    # Build by_type summary
    by_type: dict[str, ResourceTypeSummary] = {}
    for item in resource_items:
        if item.type not in by_type:
            by_type[item.type] = ResourceTypeSummary(count=0, total_cost=Decimal("0"))
        by_type[item.type].count += 1
        by_type[item.type].total_cost = (by_type[item.type].total_cost + item.total_cost).quantize(
            money_step, rounding=_RHU
        )

    # Issue #106 - Pareto / ABC analysis. Items are already sorted by total_cost
    # descending above, so we walk the cumulative percentage and assign the
    # standard 80/15/5 buckets. The thresholds are conventional, not
    # ISO-prescribed; they match the user's "what hurts the budget most" intent
    # (A = ~top 20 % of items that drive ~80 % of cost). When grand_total is 0
    # (e.g. fresh BOQ with no rates yet) we skip ABC entirely so we don't
    # divide by zero.
    grand_total: Decimal = sum((it.total_cost for it in resource_items), start=Decimal("0")).quantize(
        money_step, rounding=_RHU
    )
    if grand_total > 0:
        cumulative = 0.0
        gt_f = float(grand_total)
        for item in resource_items:
            pct = (float(item.total_cost) / gt_f) * 100.0
            item.abc_percentage = round(pct, 2)
            # Classify on the cumulative percentage *before* adding this
            # item, then advance the running total. Standard Pareto: the
            # item that crosses the 80 % boundary still belongs to A (A
            # items are the top run that cumulatively reach ~80 % of cost).
            # The previous code incremented first and compared after, so an
            # item taking the cumulative from 75 % to 85 % was demoted to B
            # even though it is part of the 80 % cohort - contradicting this
            # very comment and under-counting the A bucket.
            if cumulative < 80.0:
                item.abc_class = "A"
            elif cumulative < 95.0:
                item.abc_class = "B"
            else:
                item.abc_class = "C"
            cumulative += pct

    return ResourceSummaryResponse(
        total_resources=len(resource_items),
        by_type=by_type,
        resources=resource_items,
        grand_total=grand_total,
        # Excluded native-currency amounts, independent of the base total.
        unconverted={
            code: Decimal(str(amount)).quantize(money_quantum(code), rounding=_RHU)
            for code, amount in sorted(unconverted.items())
        },
        currency=_base_cur,
        direct_cost=boq_data.direct_cost_total,
        fx_missing=boq_data.fx_missing,
        blended_currencies=boq_data.blended_currencies,
        unreadable_lines=boq_data.unreadable_lines,
        is_total_complete=not (
            unconverted or boq_data.fx_missing or boq_data.blended_currencies or boq_data.unreadable_lines
        ),
    )


@router.post(
    "/boqs/{boq_id}/enrich-resources/",
    summary="Enrich position resources",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def enrich_resources(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Auto-populate metadata.resources for positions that don't have them.

    For each position without explicit resources:
    1. If metadata has cost_item_code → look up cost item → copy components
    2. Else → fuzzy match by description via _lookup_cost_item_components

    Returns count of enriched positions. A locked bill is refused with 409.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await service._ensure_boq_writable(boq_id)
    boq_data = await service.get_boq_with_positions(boq_id)
    cost_repo = CostItemRepository(session)
    enriched_count = 0
    total_positions = 0

    for pos in boq_data.positions:
        if is_section_row(pos):
            continue
        total_positions += 1

        # Pydantic strips the trailing underscore from the SQLAlchemy
        # column name - PositionResponse exposes it as `metadata`.
        raw_meta = getattr(pos, "metadata", None) or getattr(pos, "metadata_", None)
        meta = dict(raw_meta) if raw_meta else {}
        existing_resources = meta.get("resources")
        if isinstance(existing_resources, list) and len(existing_resources) > 0:
            continue  # Already has resources

        # Try lookup by cost_item_code first
        components: list[dict[str, Any]] = []
        cost_item_code = meta.get("cost_item_code")
        if cost_item_code:
            try:
                items, _, _ = await cost_repo.search(q=str(cost_item_code), limit=1)
                if items and items[0].components:
                    raw = items[0].components
                    if isinstance(raw, str):
                        import json as _json

                        raw = _json.loads(raw)
                    if isinstance(raw, list):
                        components = raw
                elif items and items[0].code == str(cost_item_code) and resource_type_of(items[0].classification):
                    # A single-line item (no breakdown) keeps its labour / material /
                    # equipment type: one resource priced at the position's own rate.
                    components = [
                        {
                            "name": pos.description or items[0].description,
                            "code": items[0].code,
                            "type": resource_type_of(items[0].classification),
                            "unit": pos.unit,
                            "quantity": 1,
                            "unit_rate": float(pos.unit_rate or 0),
                        }
                    ]
            except Exception:
                logger.debug("Assembly expand: component lookup by code failed", exc_info=True)

        # Fallback: lookup by description
        if not components:
            components = await BOQService._lookup_cost_item_components(cost_repo, pos.description or "")

        if components:
            resources = []
            for c in components:
                res = {
                    "name": c.get("name", ""),
                    "code": c.get("code", ""),
                    "type": c.get("type", "other"),
                    "unit": c.get("unit", ""),
                    "quantity": float(c.get("quantity", 0)),
                    "unit_rate": float(c.get("unit_rate", 0)),
                    "total": float(c.get("cost", 0)) or float(c.get("quantity", 0)) * float(c.get("unit_rate", 0)),
                }
                resources.append(res)

            meta["resources"] = resources
            await service.position_repo.update_fields(pos.id, metadata_=meta)
            enriched_count += 1

    await session.commit()

    return {
        "enriched_count": enriched_count,
        "total_positions": total_positions,
    }


from app.core.tenant_scope import resolve_tenant_id  # noqa: E402

OWN_EPD_PREFIX = "own:"


def _own_epd_to_material(rec: Any) -> dict[str, Any]:
    """Map a carbon-module EPD record to the picker shape used by the embedded set."""
    return {
        "id": f"{OWN_EPD_PREFIX}{rec.epd_id}",
        "name": rec.product_name,
        "category": rec.material_class,
        "gwp": float(rec.gwp_a1a3 or 0),
        "unit": rec.declared_unit,
        "source": rec.source,
        "stages": "A1-A3",
        "own": True,
    }


async def _own_epd_materials(
    session: Any,
    *,
    tenant_id: str | None,
    category: str | None = None,
    query: str | None = None,
    epd_id: str | None = None,
) -> list[dict[str, Any]]:
    """The caller's own EPD records (source=custom) from the carbon module; empty if it is not installed."""
    if not tenant_id:
        return []
    try:
        from sqlalchemy import select

        from app.modules.carbon.models import EPDRecord
    except ImportError:
        return []
    stmt = select(EPDRecord).where(EPDRecord.source == "custom", EPDRecord.tenant_id == tenant_id)
    if category:
        stmt = stmt.where(EPDRecord.material_class == category)
    if epd_id:
        stmt = stmt.where(EPDRecord.epd_id == epd_id)
    rows = (await session.execute(stmt.order_by(EPDRecord.product_name).limit(500))).scalars().all()
    items = [_own_epd_to_material(r) for r in rows]
    if query:
        q = query.lower()
        items = [m for m in items if q in m["name"].lower() or q in m["id"].lower()]
    return items


@router.get(
    "/epd-materials/",
    summary="List EPD materials",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_epd_materials(
    session: SessionDep,
    payload: CurrentUserPayload,
    category: str | None = Query(default=None, description="Filter by category"),
    search: str | None = Query(default=None, description="Search by name or ID"),
) -> dict[str, Any]:
    """List EPD materials: user-added carbon EPD records first, then the embedded reference set."""
    own = await _own_epd_materials(session, tenant_id=resolve_tenant_id(payload), category=category, query=search)
    materials = own + search_epd_materials(category=category, query=search)
    return {
        "materials": materials,
        "categories": EPD_CATEGORIES,
        "total": len(materials),
    }


@router.post(
    "/boqs/{boq_id}/enrich-co2/",
    response_model=CO2EnrichResponse,
    summary="Enrich BOQ with CO2 data",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def enrich_co2(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> CO2EnrichResponse:
    """Auto-detect EPD materials for all BOQ positions and store CO2 data.

    Loops through positions, matches descriptions to the 77 EPD materials,
    calculates GWP totals, and stores results in position metadata.
    Skips positions that already have manually assigned CO2 data. A locked
    bill is refused with 409.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await service._ensure_boq_writable(boq_id)
    boq_data = await service.get_boq_with_positions(boq_id)
    enriched = 0
    skipped = 0
    total = 0

    for pos in boq_data.positions:
        if is_section_row(pos):
            continue
        total += 1

        # Same Pydantic-vs-ORM duality as enrich-resources above.
        raw_meta = getattr(pos, "metadata", None) or getattr(pos, "metadata_", None)
        meta = dict(raw_meta) if raw_meta else {}
        existing_co2 = meta.get("co2", {})

        # Skip manually assigned (source=manual)
        if existing_co2.get("source") == "manual":
            skipped += 1
            continue

        epd = detect_epd_material(pos.description)
        if epd is None:
            skipped += 1
            continue

        qty = float(pos.quantity) if pos.quantity else 0.0
        gwp_total = qty * epd["gwp"]

        meta["co2"] = {
            "epd_id": epd["id"],
            "epd_name": epd["name"],
            "category": epd["category"],
            "gwp_per_unit": epd["gwp"],
            "gwp_total": round(gwp_total, 2),
            "unit": epd["unit"],
            "source": "auto",
            "stages": epd["stages"],
            "data_source": epd["source"],
        }
        await service.position_repo.update_fields(pos.id, metadata_=meta)
        enriched += 1

    await session.commit()
    return CO2EnrichResponse(enriched=enriched, skipped=skipped, total=total)


@router.put(
    "/positions/{position_id}/co2/",
    summary="Assign CO2 data to position",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def assign_position_co2(
    position_id: uuid.UUID,
    payload: CO2AssignRequest,
    session: SessionDep,
    _user_id: CurrentUserId,
    auth_payload: CurrentUserPayload,
    service: BOQService = Depends(_get_service),
) -> dict[str, Any]:
    """Manually assign an EPD material to a BOQ position.

    Updates the position's metadata with CO2 data from the specified EPD material.
    A position in a locked bill is refused with 409.
    """
    from fastapi import HTTPException

    epd = EPD_INDEX.get(payload.epd_id)
    if not epd and payload.epd_id.startswith(OWN_EPD_PREFIX):
        own = await _own_epd_materials(
            session, tenant_id=resolve_tenant_id(auth_payload), epd_id=payload.epd_id[len(OWN_EPD_PREFIX) :]
        )
        epd = own[0] if own else None
    if not epd:
        raise HTTPException(
            status_code=404,
            detail=f"EPD material '{payload.epd_id}' not found. Use GET /epd-materials to list available materials.",
        )

    pos = await service.position_repo.get_by_id(position_id)
    if not pos:
        raise HTTPException(status_code=404, detail=translate("errors.position_not_found", locale=get_locale()))

    await _verify_boq_owner(session, pos.boq_id, _user_id, auth_payload)
    await service._ensure_boq_writable(pos.boq_id)

    meta = dict(pos.metadata_) if pos.metadata_ else {}
    qty = float(pos.quantity) if pos.quantity else 0.0
    gwp_total = qty * epd["gwp"]

    meta["co2"] = {
        "epd_id": epd["id"],
        "epd_name": epd["name"],
        "category": epd["category"],
        "gwp_per_unit": epd["gwp"],
        "gwp_total": round(gwp_total, 2),
        "unit": epd["unit"],
        "source": "manual",
        "stages": epd["stages"],
        "data_source": epd["source"],
    }
    await service.position_repo.update_fields(position_id, metadata_=meta)
    await session.commit()

    return {"status": "ok", "co2": meta["co2"]}


@router.get(
    "/boqs/{boq_id}/sustainability/",
    response_model=SustainabilityResponse,
    summary="Get sustainability analysis",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_sustainability(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    area_m2: float = Query(default=0.0, ge=0.0, description="Project gross floor area in m2"),
    service: BOQService = Depends(_get_service),
) -> SustainabilityResponse:
    """Calculate CO2 emissions for a BOQ using EPD data.

    Two-pass approach:
    1. Use stored metadata.co2 data (from enrich-co2 or manual assignment)
    2. Fall back to auto-detection for positions without stored CO2

    Returns per-position detail, category breakdown, benchmarks, and EU CPR compliance.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq_data = await service.get_boq_with_positions(boq_id)

    positions_detail: list[PositionCO2Detail] = []
    category_totals: dict[str, dict[str, Any]] = {}  # category -> {co2, qty, count}
    positions_matched = 0
    enriched_count = 0
    total_positions = 0

    for pos in boq_data.positions:
        if is_section_row(pos):
            continue
        total_positions += 1
        qty = float(pos.quantity) if pos.quantity else 0.0

        # Try stored CO2 data first
        stored = _get_position_co2(pos)
        if stored and stored.get("epd_id"):
            epd_id = stored["epd_id"]
            epd_name = stored.get("epd_name", "")
            gwp_per_unit = float(stored.get("gwp_per_unit", 0))
            gwp_total = qty * gwp_per_unit  # Recalculate with current quantity
            category = stored.get("category", "")
            source = "enriched" if stored.get("source") != "manual" else "manual"
            enriched_count += 1
            positions_matched += 1
        else:
            # Auto-detect fallback
            epd = detect_epd_material(pos.description)
            if epd:
                epd_id = epd["id"]
                epd_name = epd["name"]
                gwp_per_unit = epd["gwp"]
                gwp_total = qty * gwp_per_unit
                category = epd["category"]
                source = "auto-detected"
                positions_matched += 1
            else:
                epd_id = None
                epd_name = None
                gwp_per_unit = 0.0
                gwp_total = 0.0
                category = ""
                source = "none"

        positions_detail.append(
            PositionCO2Detail(
                position_id=str(pos.id),
                ordinal=pos.ordinal,
                description=pos.description[:120],
                quantity=qty,
                unit=pos.unit,
                epd_id=epd_id,
                epd_name=epd_name,
                gwp_per_unit=round(gwp_per_unit, 4),
                gwp_total=round(gwp_total, 2),
                category=category,
                source=source,
            )
        )

        # Accumulate by category
        if category and gwp_total != 0:
            if category not in category_totals:
                cat_info = next((c for c in EPD_CATEGORIES if c["id"] == category), {})
                category_totals[category] = {
                    "label": cat_info.get("label", category),
                    "co2": 0.0,
                    "qty": 0.0,
                    "count": 0,
                    "unit": pos.unit,
                }
            category_totals[category]["co2"] += gwp_total
            category_totals[category]["qty"] += qty
            category_totals[category]["count"] += 1

    total_co2_kg = sum(ct["co2"] for ct in category_totals.values())
    total_co2_tons = total_co2_kg / 1000.0
    abs_total = sum(abs(ct["co2"]) for ct in category_totals.values()) or 1.0

    # Build breakdown sorted by absolute CO2 descending
    breakdown: list[CO2MaterialBreakdown] = []
    for cat, info in sorted(category_totals.items(), key=lambda x: abs(x[1]["co2"]), reverse=True):
        breakdown.append(
            CO2MaterialBreakdown(
                material=info["label"],
                category=cat,
                quantity=round(info["qty"], 2),
                unit=info["unit"],
                co2_kg=round(info["co2"], 1),
                percentage=round(abs(info["co2"]) / abs_total * 100, 1),
                positions_count=info["count"],
            )
        )

    # Benchmark per m2 and rating
    benchmark: float | None = None
    rating = ""
    rating_label = ""
    eu_cpr_compliance = ""
    eu_cpr_gwp_per_m2_year: float | None = None

    if area_m2 > 0:
        benchmark = round(total_co2_kg / area_m2, 1)
        rating, rating_label = _co2_rating(benchmark)
        # EU CPR uses annualized value (50-year reference service period)
        eu_cpr_gwp_per_m2_year = round(total_co2_kg / area_m2 / 50, 2)
        eu_cpr_compliance = _eu_cpr_compliance(eu_cpr_gwp_per_m2_year)

    # Data quality
    if enriched_count == positions_matched and enriched_count > 0:
        data_quality = "enriched"
    elif enriched_count > 0:
        data_quality = "mixed"
    else:
        data_quality = "estimated"

    return SustainabilityResponse(
        total_co2_kg=round(total_co2_kg, 1),
        total_co2_tons=round(total_co2_tons, 2),
        breakdown=breakdown,
        benchmark_per_m2=benchmark,
        rating=rating,
        rating_label=rating_label,
        project_area_m2=area_m2 if area_m2 > 0 else None,
        positions_analyzed=total_positions,
        positions_matched=positions_matched,
        lifecycle_stages="A1-A3",
        data_quality=data_quality,
        positions_detail=positions_detail,
        eu_cpr_compliance=eu_cpr_compliance,
        eu_cpr_gwp_per_m2_year=eu_cpr_gwp_per_m2_year,
    )


# ── Cost Breakdown ──────────────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/cost-breakdown/",
    response_model=CostBreakdownResponse,
    summary="Get cost breakdown",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_cost_breakdown(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> CostBreakdownResponse:
    """Get a cost breakdown for a BOQ split by resource category.

    Analyzes all positions in the BOQ and aggregates costs into categories:
    material, labor, machinery, equipment, subcontractor, and other. Each position's
    ``metadata.resources`` list is used when available; otherwise, the position
    description is classified via keyword heuristics.

    Returns:
        CostBreakdownResponse with direct cost categories, markup lines,
        grand total, and top 10 most expensive resources.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_cost_breakdown(boq_id)


@router.get(
    "/price-analysis/presets/",
    summary="Presentation presets a price analysis can be read in",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_model=None,
)
async def list_price_analysis_presets() -> dict[str, Any]:
    """Return every presentation preset, straight from the preset table.

    A price analysis is a document handed to somebody who expects it in their
    own market's shape, so the product offers a switch between those shapes.
    The list behind that switch was written out by hand in the frontend and
    named two of the six presets, the international one and the German EFB
    sheets; the UK, US, Hungarian and cost-plus presets existed, were complete,
    and could not be reached from the interface at all. A hand-kept copy of a
    table that lives in the backend goes stale in exactly that direction, and
    it did.

    Each entry is the preset's own ``to_dict``: its name, its English label,
    the stable i18n key for that label, the market it is written for, and its
    resource kinds in the preset's own display order with a label and an i18n
    key each. The order matters and is not decoration: the Hungarian sheet
    opens with material rather than labour, because that is the column order
    the Hungarian client reads a tender against.
    """
    from app.modules.price_breakdown import PRESETS

    return {"presets": [preset.to_dict() for preset in PRESETS.values()]}


def _sheet_factor(code: str, sheet: str, base: str, fx_map: dict[str, str]) -> Decimal | None:
    """Multiplier from ``code`` to the sheet currency through the project's rates; None without one."""
    if code == sheet or not code:
        return Decimal("1")
    if not base:
        return None
    into_base = resource_fx_factor(code, base, fx_map)
    sheet_rate = resource_fx_factor(sheet, base, fx_map)
    return None if into_base is None or sheet_rate is None else into_base / sheet_rate


@router.get(
    "/positions/{position_id}/price-analysis/",
    summary="Unit-price breakdown for a position",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_model=None,
)
async def get_position_price_analysis(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    fmt: str = Query(default="json", alias="format"),
    preset: str | None = Query(
        default=None,
        description=(
            "Presentation preset, one of: "
            f"{', '.join(sorted(PRICE_BREAKDOWN_PRESETS))}. "
            "Omit it to resolve the preset from the project's own country."
        ),
    ),
    service: BOQService = Depends(_get_service),
) -> StreamingResponse | dict[str, Any]:
    """Return the detailed unit-price breakdown (price analysis) of a position.

    Splits the unit rate into labour, material, machinery, equipment,
    subcontract and other, then stacks the BoQ overhead and profit markups, so
    an estimator can see and justify how the rate is built.
    ``format=markdown`` streams a readable table.

    Omitting ``preset`` means "decide from the project" rather than "use the
    international one". A price analysis is a document an estimator hands to
    somebody who expects it in their own market's shape, and reading a
    Hungarian bill as a single unit rate rather than as anyag and dij is not a
    translation of that bill but a different document. The preset that does
    this has shipped since the Hungarian pack landed and nothing chose it: the
    default was the international preset by name, so a Hungarian estimator got
    the international shape unless they knew the preset's own slug. A market
    with no preset of its own still gets the international one, which is what
    every caller used to get.

    The list of preset names is read from the preset table rather than written
    out here, because it was written out here: the docstring named exactly one
    of the six, the German sheet, and had never mentioned the UK, US, Hungarian
    or cost-plus presets at all.

    Reads the resource split already stored on the position
    (``metadata.resources``); positions without one show the whole rate as a
    single line so the sheet always renders.
    """
    from app.modules.price_breakdown import (
        efb_221_view,
        from_position,
        get_preset,
        preset_for_country,
        render_markdown,
    )

    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)

    markups = await service.markups_on_line(existing)
    base_currency, fx_map = await service.get_export_fx(existing.boq_id)
    # A line whose resources name another currency is rolled up in the project's, any other in its own.
    stored = (existing.metadata_ or {}).get("resources")
    codes = {str(r.get("currency") or "").strip().upper() for r in stored or [] if isinstance(r, dict)}
    converted = bool(codes - {"", base_currency})
    sheet_currency = _position_currency(existing) or base_currency or min(codes - {""}, default="")
    markup_dicts = [{"category": m.category, "markup_type": m.markup_type, "percentage": m.percentage} for m in markups]
    position_dict = {
        "ordinal": existing.ordinal,
        "reference_code": getattr(existing, "reference_code", None),
        "description": existing.description,
        "unit": existing.unit,
        "quantity": existing.quantity,
        "unit_rate": existing.unit_rate,
        "metadata_": existing.metadata_ or {},
    }
    breakdown = from_position(
        position_dict,
        markups=markup_dicts,
        currency=sheet_currency,
        # Only a foreign resource makes the bill convert; otherwise the stored rate stands in the line's currency.
        fx_factor=lambda code: (
            _sheet_factor(code or base_currency, sheet_currency, base_currency, fx_map) if converted else Decimal("1")
        ),
    )

    if preset is None:
        project = await service.project_for_boq(existing.boq_id)
        preset = preset_for_country(getattr(project, "country_code", None))

    if fmt == "markdown":
        text = render_markdown(breakdown, preset=preset)
        safe = str(existing.ordinal or "position").replace("/", "-").replace(" ", "_")
        return StreamingResponse(
            io.BytesIO(text.encode("utf-8")),
            media_type="text/markdown",
            headers={"Content-Disposition": attachment_disposition(f"price_analysis_{safe}.md")},
        )

    result = breakdown.to_dict()
    # Say which preset produced this. The caller may have omitted it and let
    # the project's country decide, and without this the answer is invisible:
    # nothing else in the payload differs between presets except the ``efb``
    # block, so a reader could not tell a Hungarian sheet from an international
    # one. It also carries the preset's own per-kind wording and display order,
    # which is the whole of what a preset is for a JSON reader.
    result["preset"] = get_preset(preset).to_dict()
    if preset == "efb":
        result["efb"] = efb_221_view(breakdown)
    return result


def _measurement_stream(sheet: Any, fmt: str, preset: str, item_ref: str) -> StreamingResponse | None:
    """Return a Markdown or CSV download of a measurement sheet, or None for JSON."""
    from app.modules.measurement import render_csv, render_markdown

    safe = str(item_ref or "measurement").replace("/", "-").replace(" ", "_")
    if fmt == "markdown":
        body = render_markdown(sheet, preset=preset)
        return StreamingResponse(
            io.BytesIO(body.encode("utf-8")),
            media_type="text/markdown",
            headers={"Content-Disposition": attachment_disposition(f"measurement_{safe}.md")},
        )
    if fmt == "csv":
        body = render_csv(sheet, preset=preset)
        return StreamingResponse(
            io.BytesIO(body.encode("utf-8")),
            media_type="text/csv",
            headers={"Content-Disposition": attachment_disposition(f"measurement_{safe}.csv")},
        )
    return None


@router.post(
    "/positions/{position_id}/measurement/compute/",
    summary="Compute a measurement sheet for a position (does not save)",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_model=None,
)
async def compute_position_measurement(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    data: dict = Body(...),
    fmt: str = Query(default="json", alias="format"),
    preset: str | None = Query(
        default=None,
        description=(
            "Measurement preset, one of: "
            f"{', '.join(sorted(MEASUREMENT_PRESETS))}. "
            "Omit it to resolve the preset from the project's own country."
        ),
    ),
    service: BOQService = Depends(_get_service),
) -> StreamingResponse | dict[str, Any]:
    """Compute a quantity from formula-based take-off lines without saving.

    Body: ``{"lines": [{"description", "formula", "variables", "factor",
    "sign"}], "unit"?, "strict"?, "row_decimals"?}``. ``row_decimals`` (0 to
    6) rounds every line to that many decimals before the lines are added,
    the way a sheet imported from a market that rounds partial quantities is
    totalled; it is stored beside the lines under ``metadata.measurement``. Each line's formula (for example
    ``3.50 * 2.40`` or ``L * B * H``) is evaluated safely and the signed
    partial quantities are totalled, so the number is auditable. The UI can then
    persist the accepted quantity and the lines with a normal position update
    (PATCH the position with ``quantity`` and ``metadata.measurement``).

    ``format=markdown`` or ``format=csv`` streams a readable sheet; otherwise
    JSON. ``preset`` labels the output and fixes the rounding convention the
    quantities are written out with.

    Omitting ``preset`` means "decide from the project" rather than "use the
    international one". A measurement sheet is a document an auditor checks
    against their own market's rules: REB 23.003 (DA11/DA12) in Germany and
    OENORM A 2063 in Austria. Both presets have shipped since the module was
    written and nothing selected either one, so a German quantity surveyor got
    the international sheet unless they knew the preset's own slug. A market
    with no preset of its own still gets the international one, which is what
    every caller used to get.
    """
    from app.modules.measurement import build_sheet, preset_for_country, reconcile
    from app.modules.measurement.formula import MeasurementError

    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)

    try:
        sheet = build_sheet(
            item_ref=str(existing.ordinal or ""),
            description=str(existing.description or ""),
            unit=str(data.get("unit") or existing.unit or ""),
            lines=list(data.get("lines") or []),
            strict=bool(data.get("strict", False)),
            row_decimals=data.get("row_decimals"),
        )
    except MeasurementError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"measurement error: {exc}",
        ) from exc

    if preset is None:
        project = await service.project_for_boq(existing.boq_id)
        preset = preset_for_country(getattr(project, "country_code", None))

    streamed = _measurement_stream(sheet, fmt, preset, existing.ordinal or "")
    if streamed is not None:
        return streamed
    result = sheet.to_dict()
    # Show whether the measured total matches the position's current quantity.
    result["reconciliation"] = reconcile(sheet, existing.quantity)
    return result


@router.get(
    "/positions/{position_id}/measurement/",
    summary="Read the saved measurement sheet of a position",
    dependencies=[Depends(RequirePermission("boq.read"))],
    response_model=None,
)
async def get_position_measurement(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    fmt: str = Query(default="json", alias="format"),
    preset: str | None = Query(
        default=None,
        description=(
            "Measurement preset, one of: "
            f"{', '.join(sorted(MEASUREMENT_PRESETS))}. "
            "Omit it to resolve the preset from the project's own country."
        ),
    ),
    service: BOQService = Depends(_get_service),
) -> StreamingResponse | dict[str, Any]:
    """Return the measurement sheet stored on a position (``metadata.measurement``).

    Bad stored formulas are kept as per-line errors (quantity 0) rather than
    failing the whole read, so a saved sheet always renders. A stored
    ``row_decimals`` rounds each line before the total and the reconcile, so
    a sheet imported with its partial quantities rounded reconciles with the
    quantity it was imported with.

    Omitting ``preset`` resolves it from the project's country, exactly as the
    compute endpoint does. The pair has to answer the same way: a sheet
    computed as a REB DA11 take-off and read back as an international one is a
    worse state than either of them applied consistently.
    """
    from app.modules.measurement import build_sheet, preset_for_country, reconcile

    existing = await service.position_repo.get_by_id(position_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=translate("errors.position_not_found", locale=get_locale()),
        )
    await _verify_boq_owner(session, existing.boq_id, user_id, payload)

    meta = existing.metadata_ or {}
    stored = meta.get("measurement") or {}
    lines = list(stored.get("lines") or [])
    if not lines:
        return {
            "item_ref": existing.ordinal or "",
            "description": existing.description or "",
            "unit": existing.unit or "",
            "lines": [],
            "total_quantity": "0.000",
            "line_count": 0,
            "has_errors": False,
            "stored": False,
        }
    sheet = build_sheet(
        item_ref=str(existing.ordinal or ""),
        description=str(existing.description or ""),
        unit=str(stored.get("unit") or existing.unit or ""),
        lines=lines,
        strict=False,
        row_decimals=stored.get("row_decimals"),
    )
    if preset is None:
        project = await service.project_for_boq(existing.boq_id)
        preset = preset_for_country(getattr(project, "country_code", None))

    streamed = _measurement_stream(sheet, fmt, preset, existing.ordinal or "")
    if streamed is not None:
        return streamed
    result = sheet.to_dict()
    result["stored"] = True
    result["reconciliation"] = reconcile(sheet, existing.quantity)
    return result


# ── Statistics ──────────────────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/statistics/",
    response_model=BOQStatisticsResponse,
    summary="Get BOQ statistics",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_boq_statistics(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> BOQStatisticsResponse:
    """Get aggregated statistics for a BOQ.

    Returns position count, section count, direct cost, grand total, average
    unit rate, completion percentage, unit/source breakdowns, and
    classification coverage.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    # Return the model directly so FastAPI serialises money fields
    # (direct_cost / grand_total / avg_unit_rate) as Decimal-as-strings via
    # the schema's ``when_used="json"`` field serializers (v3 §10). The
    # previous ``result.model_dump()`` emitted a plain dict of Decimals,
    # which the JSON encoder rendered as floats - silently dropping
    # precision on large totals and breaking the money-string contract every
    # other BOQ endpoint honours. Declaring ``response_model`` also restores
    # the rich schema in the OpenAPI document (it was an empty object before).
    return await service.get_statistics(boq_id)


# ── Cost-risk simulation helpers (shared by sensitivity + Monte Carlo) ───────


def _risk_seed(boq_id: uuid.UUID) -> int:
    """Deterministic per-BOQ seed so the risk analysis is reproducible across
    renders - the same BOQ always yields the same simulation."""
    return (boq_id.int % 2_000_000_000) or 1


def _positions_for_risk(items: list[PricedLine]) -> list[cre.PositionInput]:
    """Map BOQ positions to the engine's plain-float position inputs.

    The line total is the most-likely value; the engine derives optimistic /
    pessimistic bounds from the global band (a position may later carry an
    explicit three-point estimate).
    """
    return [cre.PositionInput(ordinal=p.ordinal, description=p.description or "", base=float(p.total)) for p in items]


# ── Sensitivity Analysis (Tornado Chart) ─────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/sensitivity/",
    response_model=SensitivityResponse,
    summary="Get sensitivity analysis",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_sensitivity(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    variation_pct: float = Query(default=10.0, gt=0.0, le=100.0, description="Cost variation percentage"),
    top_n: int = Query(default=15, ge=1, le=50, description="Number of top positions to return"),
    service: BOQService = Depends(_get_service),
) -> SensitivityResponse:
    """Compute sensitivity analysis (tornado chart data) for a BOQ.

    For each non-section position, calculates the share of the total cost and
    the impact of a ``variation_pct`` increase or decrease.  Returns the top N
    positions sorted by descending impact.

    Args:
        boq_id: Target BOQ identifier.
        variation_pct: Percentage to vary each position's cost (default 10%).
        top_n: Maximum number of positions to return (default 15).

    Returns:
        SensitivityResponse with base_total, variation_pct, and ranked items.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    bill = await service.priced_lines(boq_id)
    items = bill.lines

    def _step(value: float) -> float:
        return float(_round_currency(value, bill.currency))

    # BUG-B-011: PositionResponse.total is now an exact Decimal. This
    # sensitivity model multiplies by a float factor, so work in float
    # locally (the exact value is preserved in storage / JSON response -
    # a ±10% sensitivity band does not need sub-cent exactness).
    # Shares are of the unrounded sum, or a single 499.5 yen line would be 99.9 percent of 500.
    base_total_dec = bill.direct_cost
    base_total = float(sum((line.total for line in items), Decimal("0")))

    if base_total == 0 or len(items) == 0:
        return SensitivityResponse(
            base_total=Decimal("0"),
            variation_pct=variation_pct,
            method="monte_carlo",
            iterations=0,
            correlation=0.0,
            items=[],
            currency=bill.currency,
            **bill.flags,
        )

    # Probabilistic tornado: run the shared Monte Carlo engine so the ranking
    # reflects each line's real share of total cost variance (under systemic
    # correlation), and the bars can show its true P10..P90 swing - not a flat
    # poke. The deterministic +/- variation_pct band is retained for the table.
    result = cre.simulate(
        _positions_for_risk(items),
        iterations=2000,
        optimistic_pct=variation_pct,
        pessimistic_pct=variation_pct,
        correlation=cre.DEFAULT_CORRELATION,
        seed=_risk_seed(boq_id),
        max_drivers=len(items),
    )
    driver_by_ord = {d.ordinal: d for d in result.drivers}

    factor = variation_pct / 100.0
    sensitivity_items: list[SensitivityItem] = []
    for pos in items:
        pos_total = float(pos.total)
        share_pct = round(pos_total / base_total * 100, 2)
        impact = _step(pos_total * factor)
        d = driver_by_ord.get(pos.ordinal)
        sensitivity_items.append(
            SensitivityItem(
                ordinal=pos.ordinal,
                description=pos.description,
                total=_step(pos_total),
                share_pct=share_pct,
                impact_low=-impact,
                impact_high=impact,
                variance_contribution_pct=round(d.contribution_pct, 2) if d else None,
                rank_correlation=round(d.rank_correlation, 3) if d else None,
                swing_low=_step(d.swing_low) if d else None,
                swing_high=_step(d.swing_high) if d else None,
            )
        )

    # Rank by variance contribution (probabilistic) when available, else by the
    # deterministic absolute impact. Take the top N.
    sensitivity_items.sort(
        key=lambda x: x.variance_contribution_pct if x.variance_contribution_pct is not None else abs(x.impact_high),
        reverse=True,
    )
    sensitivity_items = sensitivity_items[:top_n]

    return SensitivityResponse(
        base_total=base_total_dec,
        variation_pct=variation_pct,
        method="monte_carlo",
        iterations=result.iterations,
        correlation=result.correlation,
        items=sensitivity_items,
        currency=bill.currency,
        **bill.flags,
    )


# ── AACE Estimate Classification ─────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/classification/",
    response_model=EstimateClassificationResponse,
    summary="Get estimate classification",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_estimate_classification(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> EstimateClassificationResponse:
    """Get the estimate classification for a BOQ.

    The classification system is resolved from the project's jurisdiction:
    AACE 18R-97 (classes 1-5) by default, Canadian CCA (classes D/C/B/A)
    for Canadian projects, extensible to other systems via pack registration.

    Returns:
        EstimateClassificationResponse with class, system, accuracy range,
        definition level, methodology description, and underlying metrics.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    return await service.get_estimate_classification(boq_id)


# ── Monte Carlo Cost Risk Analysis ───────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/cost-risk/",
    response_model=CostRiskResponse,
    summary="Monte Carlo cost risk simulation",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_cost_risk(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    iterations: int = Query(
        default=cre.DEFAULT_ITERATIONS,
        ge=100,
        le=cre.MAX_ITERATIONS,
        description="Number of Monte Carlo iterations",
    ),
    optimistic_pct: float = Query(default=15.0, ge=0.0, le=50.0, description="Optimistic cost reduction %"),
    pessimistic_pct: float = Query(default=25.0, ge=0.0, le=100.0, description="Pessimistic cost increase %"),
    correlation: float = Query(
        default=cre.DEFAULT_CORRELATION,
        ge=0.0,
        le=0.95,
        description="Systemic correlation between positions (0 = independent lines)",
    ),
    target_confidence: int = Query(
        default=80,
        ge=50,
        le=95,
        description="Confidence percentile used for the recommended budget",
    ),
    service: BOQService = Depends(_get_service),
) -> CostRiskResponse:
    """Run a correlated Monte Carlo cost risk simulation for a BOQ.

    Every non-section position is sampled from a Beta-PERT distribution; unless a
    position carries an explicit three-point estimate, its band is derived from
    the base total (optimistic = base*(1 - optimistic_pct/100), most-likely =
    base, pessimistic = base*(1 + pessimistic_pct/100)). A one-factor Gaussian
    copula links the positions with strength ``correlation`` so systemic risk
    does not unrealistically cancel between lines.

    The result carries the full distribution: P5..P95 percentiles, mean,
    standard deviation, coefficient of variation, a histogram, a cumulative
    S-curve, the contingency needed to reach ``target_confidence``, the
    probability the deterministic base is even achievable, a reproducible seed,
    a convergence verdict, and the variance drivers (each line's share of total
    variance, rank correlation to the total and P10/P90 swing).

    Args:
        boq_id: Target BOQ identifier.
        iterations: Number of simulation iterations.
        optimistic_pct: Default downside band as a percent of base (default 15).
        pessimistic_pct: Default upside band as a percent of base (default 25).
        correlation: Systemic correlation between positions (0 = independent).
        target_confidence: Percentile used for the recommended budget (default 80).

    Returns:
        CostRiskResponse with the full distribution, contingency and drivers.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    bill = await service.priced_lines(boq_id)
    items = bill.lines

    def _step(value: float) -> float:
        return float(_round_currency(value, bill.currency))

    # BUG-B-011: PositionResponse.total is now an exact Decimal; this
    # Monte-Carlo model runs in float (the exact value is preserved in
    # storage / JSON response - a stochastic risk band does not need
    # sub-cent exactness).
    base_total_dec = bill.direct_cost
    base_total = float(base_total_dec)

    if base_total == 0 or len(items) == 0:
        zero_pct = CostRiskPercentiles(p5=0.0, p10=0.0, p25=0.0, p50=0.0, p75=0.0, p80=0.0, p90=0.0, p95=0.0)
        return CostRiskResponse(
            iterations=iterations,
            base_total=Decimal("0"),
            mean=Decimal("0"),
            std_dev=Decimal("0"),
            cv_pct=0.0,
            percentiles=zero_pct,
            contingency_p80=0.0,
            contingency_pct=0.0,
            recommended_budget=Decimal("0"),
            target_confidence=target_confidence,
            prob_within_base=100.0,
            correlation=correlation,
            seed=0,
            convergence_status="insufficient",
            convergence_margin_pct=0.0,
            histogram=[],
            cdf=[],
            risk_drivers=[],
            currency=bill.currency,
            **bill.flags,
        )

    result = cre.simulate(
        _positions_for_risk(items),
        iterations=iterations,
        optimistic_pct=optimistic_pct,
        pessimistic_pct=pessimistic_pct,
        correlation=correlation,
        seed=_risk_seed(boq_id),
        target_confidence=target_confidence,
    )

    def _money(x: float) -> Decimal:
        return _round_currency(x, bill.currency)

    p = result.percentiles
    percentiles = CostRiskPercentiles(
        p5=_step(p["p5"]),
        p10=_step(p["p10"]),
        p25=_step(p["p25"]),
        p50=_step(p["p50"]),
        p75=_step(p["p75"]),
        p80=_step(p["p80"]),
        p90=_step(p["p90"]),
        p95=_step(p["p95"]),
    )
    histogram = [
        CostRiskHistogramBin(bin_start=_step(b.bin_start), bin_end=_step(b.bin_end), count=b.count)
        for b in result.histogram
    ]
    cdf = [CostRiskCdfPoint(cost=_step(c.cost), cumulative_prob=round(c.cumulative_prob, 4)) for c in result.cdf]
    risk_drivers = [
        CostRiskDriver(
            ordinal=d.ordinal,
            description=d.description,
            contribution_pct=round(d.contribution_pct, 1),
            rank_correlation=round(d.rank_correlation, 3),
            swing_low=_step(d.swing_low),
            swing_high=_step(d.swing_high),
        )
        for d in result.drivers
    ]

    return CostRiskResponse(
        iterations=result.iterations,
        base_total=_money(result.base_total),
        mean=_money(result.mean),
        std_dev=_money(result.std_dev),
        cv_pct=round(result.cv_pct, 1),
        percentiles=percentiles,
        contingency_p80=_step(result.contingency),
        contingency_pct=round(result.contingency_pct, 1),
        recommended_budget=_money(result.recommended_budget),
        target_confidence=result.target_confidence,
        prob_within_base=round(result.prob_within_base, 1),
        correlation=round(result.correlation, 2),
        seed=result.seed,
        convergence_status=result.convergence_status,
        convergence_margin_pct=round(result.convergence_margin_pct, 2),
        histogram=histogram,
        cdf=cdf,
        risk_drivers=risk_drivers,
        currency=bill.currency,
        **bill.flags,
    )


# ── Monte Carlo contingency -> estimate ─────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/cost-risk/contingency/",
    response_model=RiskContingencyStatus,
    summary="Preview a risk contingency and read the applied one",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_risk_contingency(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    percentile: int | None = Query(default=None, ge=50, le=99, description="Percentile to preview"),
    iterations: int = Query(default=cre.DEFAULT_ITERATIONS, ge=100, le=cre.MAX_ITERATIONS),
    optimistic_pct: float = Query(default=15.0, ge=0.0, le=50.0),
    pessimistic_pct: float = Query(default=25.0, ge=0.0, le=100.0),
    correlation: float = Query(default=cre.DEFAULT_CORRELATION, ge=0.0, le=0.95),
    source: Literal["positions", "register"] = Query(default="positions", description="Simulation input"),
    mode: Literal["fixed", "percentage"] = Query(default="fixed", description="How the amount lands"),
    service: BOQService = Depends(_get_service),
) -> RiskContingencyStatus:
    """Suggested contingency at ``percentile`` (when given) plus the applied line.

    The applied line is re-simulated like for like (same percentile, seed,
    iterations and band), so ``drift_amount`` says how far the contingency
    would move if applied again today; ``stale`` says the risk inputs changed.
    """
    from app.modules.boq.risk_contingency import RiskContingencyService, RunParams

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    params = (
        RunParams(percentile, iterations, optimistic_pct, pessimistic_pct, correlation, source, mode)
        if percentile is not None
        else None
    )
    return RiskContingencyStatus(**await RiskContingencyService(service).status(boq_id, params))


@router.post(
    "/boqs/{boq_id}/cost-risk/contingency/",
    response_model=RiskContingencyStatus,
    summary="Apply a risk contingency to the estimate",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def apply_risk_contingency(
    boq_id: uuid.UUID,
    data: ApplyRiskContingencyRequest,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> RiskContingencyStatus:
    """Write (or replace) the bill's risk contingency line from a server-side run.

    The estimator confirmed a percentile in the cost-risk panel; the amount is
    recomputed here and refused with 409 when it no longer matches the
    ``expected_amount`` the estimator saw. The previous application is kept so
    ``DELETE`` can step back to it.
    """
    from app.modules.boq.risk_contingency import RiskContingencyService, RunParams

    await _verify_boq_owner(session, boq_id, user_id, payload)
    params = RunParams(
        data.percentile,
        data.iterations,
        data.optimistic_pct,
        data.pessimistic_pct,
        data.correlation,
        data.source,
        data.mode,
    )
    result = await RiskContingencyService(service).apply(
        boq_id,
        params,
        user_id=str(user_id),
        user_email=(payload or {}).get("email") if isinstance(payload, dict) else None,
        expected_amount=data.expected_amount,
        name=data.name,
    )
    return RiskContingencyStatus(**result)


@router.delete(
    "/boqs/{boq_id}/cost-risk/contingency/",
    response_model=RiskContingencyStatus,
    summary="Undo the last risk contingency application",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def undo_risk_contingency(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> RiskContingencyStatus:
    """Restore the previous risk contingency, or remove the line when it was the first."""
    from app.modules.boq.risk_contingency import RiskContingencyService

    await _verify_boq_owner(session, boq_id, user_id, payload)
    return RiskContingencyStatus(**await RiskContingencyService(service).undo(boq_id))


# ── Custom Column Definitions ────────────────────────────────────────────────


@router.get(
    "/boqs/{boq_id}/columns/",
    summary="List custom columns",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_custom_columns(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[dict]:
    """List custom column definitions for a BOQ."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq = await service.get_boq(boq_id)
    meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
    return _stored_columns(meta)


class CustomColumnCreate(BaseModel):
    """Request body for ``POST /boqs/{boq_id}/columns/``.

    Typed so a typo'd field (e.g. ``column_typ`` instead of ``column_type``)
    is rejected with a clear 422 instead of being silently dropped - the
    previous ``data: dict = Body(...)`` shape happily accepted unknown
    keys, which was a UX trap when the frontend evolved its schema. Using
    ``model_config = ConfigDict(extra='forbid')`` makes any unexpected
    field a validation error the user can act on.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    display_name: str | None = None
    column_type: Literal["text", "number", "date", "select", "calculated"] = "text"
    options: list[str] = Field(default_factory=list)
    sort_order: int | None = None  # Server assigns; accepted but overwritten.
    formula: str | None = None
    decimals: int | None = None
    # v2.9.x - semantic hints for region-specific number columns. Backend
    # stores them verbatim; the frontend's value getter does the maths
    # against ``position.metadata.resources[]`` at render time. Storing
    # the hint (rather than a precomputed value) keeps section subtotals
    # and live-editing of resources working without an invalidation step.
    derived: Literal["resource_sum", "percentage_of_unit_rate"] | None = None
    # `resource_role` filters which `metadata.resources[]` entries a derived
    # column aggregates. Accept either a single role or a list - the GAEB
    # "Sonstiges-EP" preset sweeps everything that isn't labor / material /
    # equipment, so it stores ``["other", "operator", "subcontractor"]`` to
    # keep Lohn + Material + Geräte + Sonstiges = unit_rate.
    resource_role: (
        Literal["material", "labor", "equipment", "operator", "subcontractor", "other"]
        | list[Literal["material", "labor", "equipment", "operator", "subcontractor", "other"]]
        | None
    ) = None


@router.post(
    "/boqs/{boq_id}/columns/",
    summary="Add custom column",
    status_code=201,
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def add_custom_column(
    boq_id: uuid.UUID,
    payload: CustomColumnCreate,
    _user_id: CurrentUserId,
    user_payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> dict:
    """Add a custom column definition to a BOQ.

    Body: {"name": "supplier", "display_name": "Supplier", "column_type": "text", "options": []}
    A locked bill is refused with 409.
    """
    await _verify_boq_owner(session, boq_id, _user_id, user_payload)
    await service._ensure_boq_writable(boq_id)
    name = payload.name.strip().lower().replace(" ", "_")
    if not name or not name.isidentifier():
        raise HTTPException(400, "Invalid column name - use alphanumeric + underscore")

    reserved = {
        "ordinal",
        "description",
        "unit",
        "quantity",
        "unit_rate",
        "total",
        "id",
        "parent_id",
    }
    if name in reserved:
        raise HTTPException(400, f"Column name '{name}' is reserved")

    display_name = payload.display_name or name.replace("_", " ").title()
    column_type = payload.column_type

    options = list(payload.options or [])
    # v2.7.0/E - calculated columns carry a user-authored formula evaluated
    # client-side by the BOQ formula engine. Backend is purely a passthrough:
    # we store the formula string + display decimals and trust the frontend
    # to evaluate (the engine is CSP-safe and lives in the browser anyway).
    formula = (payload.formula or "") if column_type == "calculated" else ""
    decimals: int | None
    if column_type == "calculated":
        try:
            decimals = int(payload.decimals) if payload.decimals is not None else 2
        except (TypeError, ValueError):
            decimals = 2
        decimals = max(0, min(6, decimals))
    else:
        decimals = None

    from sqlalchemy.orm.attributes import flag_modified

    boq = await service.get_boq(boq_id)
    # Build a fresh metadata dict with a fresh list - both via deep copy so
    # SQLAlchemy doesn't see "same identity = no change". We then explicitly
    # flag_modified to defeat the JSON column's value-based dirty detection
    # which otherwise misses nested mutations.
    existing_meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
    existing_columns = _stored_columns(existing_meta)

    # Check uniqueness
    if any(c.get("name") == name for c in existing_columns):
        raise HTTPException(400, f"Column '{name}' already exists")

    col_def: dict = {
        "name": name,
        "display_name": display_name,
        "column_type": column_type,
        "options": list(options),
        "sort_order": len(existing_columns),
    }
    if column_type == "calculated":
        col_def["formula"] = str(formula)
        col_def["decimals"] = decimals
    # Forward semantic-derivation hints when supplied (GAEB Lohn/Material/
    # Geräte EP columns, ÖNORM Lohn-Anteil %). Frontend reads them on
    # render to compute the value from the position's resources.
    if payload.derived is not None:
        col_def["derived"] = payload.derived
    if payload.resource_role is not None:
        col_def["resource_role"] = payload.resource_role
    new_columns = [*existing_columns, col_def]
    new_meta = {**existing_meta, "custom_columns": new_columns}

    boq.metadata_ = new_meta
    flag_modified(boq, "metadata_")
    await service.session.flush()
    await service.session.commit()

    return col_def


@router.delete(
    "/boqs/{boq_id}/columns/{column_name}",
    summary="Delete custom column",
    status_code=204,
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def delete_custom_column(
    boq_id: uuid.UUID,
    column_name: str,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> None:
    """Remove a custom column definition (data in positions preserved).

    A locked bill is refused with 409.
    """
    from sqlalchemy.orm.attributes import flag_modified

    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await service._ensure_boq_writable(boq_id)
    boq = await service.get_boq(boq_id)
    existing_meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
    existing_columns = _stored_columns(existing_meta)
    new_columns = [c for c in existing_columns if c.get("name") != column_name]
    new_meta = {**existing_meta, "custom_columns": new_columns}

    boq.metadata_ = new_meta
    flag_modified(boq, "metadata_")
    await service.session.flush()
    await service.session.commit()


# ── Per-BOQ named variables ($GFA, $LABOR_RATE, …) ───────────────────────────
#
# Variables are scoped to a single BOQ document and live on
# ``boq.metadata_["variables"]`` as a JSON array. Two BOQs in the same
# project can have independent ``$GFA`` values. Used by the formula
# engine - ``=$GFA * 0.15`` resolves to a literal number at evaluation
# time. See plan ``inherited-knitting-dahl.md`` Phase B for design notes.

# Match the spec from the plan: uppercase, alnum + underscore, max 32 chars.
_VARIABLE_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")
_MAX_VARIABLES_PER_BOQ = 50
_VARIABLE_TYPES = ("number", "text", "date")


class BOQVariable(BaseModel):
    """One named variable scoped to a BOQ document."""

    name: str = Field(
        ...,
        description="Uppercase identifier without the leading '$', e.g. 'GFA'.",
    )
    type: Literal["number", "text", "date"]
    value: str | float | int | None = None
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, raw: str) -> str:
        # Strip a stray leading "$" - easier than rejecting it.
        cleaned = raw[1:] if raw.startswith("$") else raw
        cleaned = cleaned.strip()
        if not _VARIABLE_NAME_RE.match(cleaned):
            raise ValueError(
                "Variable name must be UPPER_SNAKE_CASE, 1–32 chars, starting with a letter. Got: " + raw,
            )
        return cleaned


def _coerce_variable_value(var: BOQVariable) -> str | float | int | None:
    """Sanitise a value to match the declared type. Stored values are
    used directly by the formula engine, so it's important that
    ``type=number`` actually means a number - not the string ``"42"``."""
    if var.value is None or var.value == "":
        return None
    if var.type == "number":
        try:
            return float(var.value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                400,
                f"Variable '${var.name}' is type=number but value is not numeric",
            ) from exc
    if var.type == "date":
        # Don't parse - accept any non-empty string. The formula engine
        # treats date variables opaquely (mostly for display in tooltips).
        return str(var.value)
    return str(var.value)


@router.get(
    "/boqs/{boq_id}/variables/",
    summary="List per-BOQ named variables",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def list_boq_variables(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    service: BOQService = Depends(_get_service),
) -> list[dict]:
    """Return the variables registered on this BOQ."""
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    boq = await service.get_boq(boq_id)
    meta = boq.metadata_ if isinstance(boq.metadata_, dict) else {}
    raw = meta.get("variables", [])
    if not isinstance(raw, list):
        return []
    return raw


@router.put(
    "/boqs/{boq_id}/variables/",
    summary="Replace per-BOQ named variables",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def replace_boq_variables(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    variables: list[BOQVariable] = Body(...),
    service: BOQService = Depends(_get_service),
) -> list[dict]:
    """Replace the entire variable list for a BOQ.

    The plan calls for whole-list replacement (vs per-row CRUD) - the
    list is small (≤50) and the editor UI sends the whole table back
    on save, so a single round-trip keeps state simple. A locked bill is
    refused with 409: its formulas resolve through these values.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await service._ensure_boq_writable(boq_id)
    if len(variables) > _MAX_VARIABLES_PER_BOQ:
        raise HTTPException(
            400,
            f"Too many variables ({len(variables)} > {_MAX_VARIABLES_PER_BOQ})",
        )

    seen: set[str] = set()
    sanitised: list[dict] = []
    for var in variables:
        if var.name in seen:
            raise HTTPException(400, f"Duplicate variable name: ${var.name}")
        seen.add(var.name)
        sanitised.append(
            {
                "name": var.name,
                "type": var.type,
                "value": _coerce_variable_value(var),
                "description": (var.description or None),
            },
        )

    from sqlalchemy.orm.attributes import flag_modified

    boq = await service.get_boq(boq_id)
    existing_meta = dict(boq.metadata_) if isinstance(boq.metadata_, dict) else {}
    existing_meta["variables"] = sanitised
    boq.metadata_ = existing_meta
    flag_modified(boq, "metadata_")
    await service.session.flush()
    await service.session.commit()

    return sanitised


# ── Renumber positions (gap-of-10 ordinal scheme) ───────────────────────────


class RenumberRequest(BaseModel):
    """Options for the renumber endpoint.

    All fields are optional - omitting the body keeps the legacy behaviour
    (gap-of-10 scheme, padded ordinals) so existing clients keep working.
    """

    scheme: Literal["gap10", "gap100", "sequential", "dotted", "custom"] = "gap10"
    pad: bool = True
    # ``custom`` scheme only: the first leaf number and the increment between
    # positions, so the user can define any numbering they want (e.g. start=100,
    # step=5 -> 01.100, 01.105, 01.110). Ignored by the fixed schemes above.
    start: int = 10
    step: int = 10


@router.post(
    "/boqs/{boq_id}/renumber/",
    summary="Renumber positions",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def renumber_positions(
    boq_id: uuid.UUID,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
    options: RenumberRequest | None = None,
    service: BOQService = Depends(_get_service),
) -> dict:
    """Renumber every position in a BoQ using one of several professional schemes.

    Supported schemes:

    * ``gap10`` (default) - ``01, 01.10, 01.20, 01.30, 02, 02.10`` - leaves
      room to insert ``01.15`` between two positions later without
      renumbering everything else. Standard German tender output convention.
    * ``gap100`` - ``01, 01.100, 01.200`` - same idea, even more headroom
      for very large BOQs that may grow significantly post-tender.
    * ``sequential`` - ``01, 01.01, 01.02, 01.03`` - compact and traditional;
      good for fixed-scope BOQs that won't get extra positions later.
    * ``dotted`` - ``1, 1.1, 1.2, 1.3`` - short-form decimal numbering
      common in NRM-style measurement.
    * ``custom`` - user-defined ``start`` and ``step`` (e.g. start=100, step=5
      -> ``01.100, 01.105, 01.110``) so any numbering can be dialled in.

    The ``pad`` option controls whether top-level section numbers are
    zero-padded to two digits (``01`` vs ``1``).

    Positions are processed in their current ``sort_order`` so the user's
    drag-and-drop order is preserved. Only the ``ordinal`` field is rewritten.

    A locked bill is refused with 409: its numbers are what the issued
    document and every reference to it quote.
    """
    await _verify_boq_owner(session, boq_id, _user_id, payload)
    await service._ensure_boq_writable(boq_id)
    opts = options or RenumberRequest()

    # Step (gap) per scheme. Sequential and dotted have step=1; gap10/gap100
    # leave room to insert.
    is_custom = opts.scheme == "custom"
    step_per_scheme: dict[str, int] = {
        "gap10": 10,
        "gap100": 100,
        "sequential": 1,
        "dotted": 1,
        "custom": max(1, opts.step),
    }
    step = step_per_scheme[opts.scheme]
    custom_start = max(0, opts.start)
    use_dotted = opts.scheme == "dotted"

    def _leaf_value(idx: int) -> int:
        """Numeric value for the idx-th (1-based) leaf within its parent group."""
        if is_custom:
            return custom_start + (idx - 1) * step
        return idx * step

    def _fmt_section(idx: int) -> str:
        if not opts.pad:
            return str(idx)
        return f"{idx:02d}"

    def _fmt_leaf_value(parent_ord: str, value: int) -> str:
        # dotted and custom keep the raw integer; the fixed gap schemes zero-pad.
        if use_dotted or is_custom:
            return f"{parent_ord}.{value}"
        # Width: 2 digits for gap10/sequential, 3 digits for gap100
        width = 3 if opts.scheme == "gap100" else 2
        return f"{parent_ord}.{value:0{width}d}"

    def _fmt_top_leaf(value: int) -> str:
        # Top-level leaves without a parent section.
        if use_dotted or is_custom:
            return str(value)
        width = 4 if opts.scheme in ("gap10", "gap100") else 2
        return f"{value:0{width}d}"

    boq_data = await service.get_boq_with_positions(boq_id)
    positions = list(boq_data.positions)

    def _is_section(pos: object) -> bool:
        """Classify by unit alone, unlike the service predicate of the same name.

        Renumbering runs over response objects, so it takes the spellings from
        ``SECTION_UNITS`` rather than repeating them, but it deliberately drops
        the zero quantity and zero rate the service predicate also requires: a
        header someone typed a quantity into still has to be renumbered as one.
        """
        u = (getattr(pos, "unit", "") or "").strip().lower()
        return u in SECTION_UNITS

    # Build hierarchy by parent_id. Top-level positions have parent_id=None.
    by_parent: dict[str | None, list] = {}
    for p in positions:
        key = str(p.parent_id) if p.parent_id else None
        by_parent.setdefault(key, []).append(p)

    # Sort each group by sort_order so renumber matches the on-screen order.
    for key in by_parent:
        by_parent[key].sort(key=lambda x: (x.sort_order or 0, x.ordinal or ""))

    updates: list[tuple[uuid.UUID, str]] = []  # (id, new_ordinal)
    section_idx = 0

    def _walk(parent_key: str | None, parent_ordinal: str | None) -> None:
        """Walk one branch of the hierarchy and assign ordinals."""
        nonlocal section_idx
        children = by_parent.get(parent_key, [])
        leaf_idx = 0
        for child in children:
            is_section = _is_section(child)
            if is_section:
                if parent_key is None:
                    section_idx += 1
                    new_ord = _fmt_section(section_idx)
                else:
                    leaf_idx += 1
                    new_ord = _fmt_leaf_value(parent_ordinal or "", _leaf_value(leaf_idx))
            else:
                leaf_idx += 1
                if parent_ordinal:
                    new_ord = _fmt_leaf_value(parent_ordinal, _leaf_value(leaf_idx))
                else:
                    new_ord = _fmt_top_leaf(_leaf_value(leaf_idx))
            updates.append((child.id, new_ord))
            _walk(str(child.id), new_ord)

    _walk(None, None)

    # Apply via repository
    n_updated = 0
    for pos_id, new_ordinal in updates:
        await service.position_repo.update_fields(pos_id, ordinal=new_ordinal)
        n_updated += 1

    await service.session.commit()

    return {
        "renumbered": n_updated,
        "scheme": opts.scheme,
    }


# ── Vector / semantic memory endpoints ───────────────────────────────────
#
# These three routes plug the BOQ module into the cross-module semantic
# memory layer (see ``app/core/vector_index.py``).  They are intentionally
# uniform across every module that participates - only the adapter and
# the row loader differ.


@router.get(
    "/vector/status/",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def boq_vector_status() -> dict[str, Any]:
    """Return health + row count for the ``oe_boq_positions`` collection.

    Used by the admin panel and the global search status widget so the
    user can tell at a glance whether semantic search over BOQ positions
    is ready, partially indexed or empty.
    """
    from app.core.vector_index import COLLECTION_BOQ, collection_status

    return collection_status(COLLECTION_BOQ)


@router.post(
    "/vector/reindex/",
    dependencies=[Depends(RequirePermission("boq.update"))],
)
async def boq_vector_reindex(
    session: SessionDep,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    project_id: uuid.UUID | None = Query(default=None),
    boq_id: uuid.UUID | None = Query(default=None),
    purge_first: bool = Query(default=False),
) -> dict[str, Any]:
    """Backfill the BOQ vector collection.

    Optional filters narrow the scope so users can reindex one project or
    even one BOQ at a time without re-embedding the entire tenant.  Set
    ``purge_first=true`` to wipe the matching subset before re-encoding -
    useful when the embedding model has changed.

    Positions are walked in bounded pages and released as they are indexed,
    so the pass holds one page rather than the table.  A scope larger than
    the ceiling is indexed up to it and the response says so: ``scanned``
    next to ``cap`` and ``truncated``.  Narrowing with ``boq_id`` or
    ``project_id`` is how a scope that large gets covered in full.
    """
    # Cross-tenant guard. Reindexing - and especially ``purge_first=true``,
    # which wipes the matching subset before re-encoding - must be scoped to
    # data the caller owns, otherwise any holder of the "boq.update" permission
    # could re-embed or purge another tenant's vectors by guessing ids:
    #   - boq_id     -> must own that BOQ (or be a project member / admin)
    #   - project_id -> must have access to that project
    #   - neither    -> a full-tenant reindex; administrators only
    if boq_id is not None:
        await _verify_boq_owner(session, boq_id, _user_id, payload)
    elif project_id is not None:
        await verify_project_access(project_id, _user_id, session)
    elif not (payload and payload.get("role") == "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A full vector reindex requires an administrator.",
        )

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.core.vector_routes import reindex_statement_in_pages
    from app.modules.boq.models import BOQ as BOQModel  # noqa: N811  -- domain class, not constant
    from app.modules.boq.models import Position
    from app.modules.boq.vector_adapter import boq_position_adapter

    # The adapter only reads ``position.boq.project_id`` (a scalar). Load the
    # parent BOQ but suppress its ``positions``/``markups`` selectin loads -
    # otherwise reindexing a whole project would chain-load every BOQ's full
    # position and markup set just to read one id per row.
    stmt = select(Position).options(
        selectinload(Position.boq).noload(BOQModel.positions),
        selectinload(Position.boq).noload(BOQModel.markups),
    )
    if boq_id is not None:
        stmt = stmt.where(Position.boq_id == boq_id)
    elif project_id is not None:
        stmt = stmt.join(BOQModel, Position.boq_id == BOQModel.id).where(BOQModel.project_id == project_id)

    # The statement, not its rows. This endpoint cannot use
    # ``create_vector_routes`` - the gate above has no equivalent there and the
    # factory knows nothing of ``boq_id`` - but positions are the highest-count
    # rows in the product, so it is the last place that should own a private
    # copy of the read. ``reindex_statement_in_pages`` orders the walk, pages
    # it, flushes each page before releasing it, stops at a ceiling and reports
    # whether it hit one.
    return await reindex_statement_in_pages(session, boq_position_adapter, stmt, purge_first=purge_first)


@router.get(
    "/positions/{position_id}/similar/",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def boq_position_similar(
    position_id: uuid.UUID,
    session: SessionDep,
    _user_id: CurrentUserId,
    payload: CurrentUserPayload,
    limit: int = Query(default=10, ge=1, le=100),
    cross_project: bool = Query(default=True),
) -> dict[str, Any]:
    """Return BOQ positions semantically similar to the given one.

    By default the search is **cross-project** - that's the highest-value
    use case: estimators want to find how a similar position was priced
    in past projects so they can reuse the unit rate.  Pass
    ``cross_project=false`` to limit the search to the same project.

    Returns a list of :class:`VectorHit` dicts plus the original row id
    so the frontend can highlight the source.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.core.vector_index import find_similar
    from app.dependencies import allowed_project_ids_for_similar
    from app.modules.boq.models import BOQ as BOQModel  # noqa: N811  -- domain class, not constant
    from app.modules.boq.models import Position
    from app.modules.boq.vector_adapter import boq_position_adapter

    # Only ``row.boq.project_id`` is read below; load the parent BOQ but skip
    # its positions/markups selectin loads (a full tree load to read one id).
    stmt = (
        select(Position)
        .options(
            selectinload(Position.boq).noload(BOQModel.positions),
            selectinload(Position.boq).noload(BOQModel.markups),
        )
        .where(Position.id == position_id)
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=translate("errors.position_not_found", locale=get_locale()))

    # Cross-tenant guard: you may only seed a similarity search from a
    # position whose BOQ you own (or are a project member of). Without this
    # any caller could probe arbitrary position ids and trigger a search.
    await _verify_boq_owner(session, row.boq_id, _user_id, payload)

    project_id = str(row.boq.project_id) if row.boq is not None and row.boq.project_id is not None else None
    # Restrict cross-project hits to projects the caller may access so a
    # cross-project search never leaks positions from inaccessible projects
    # (None == admin/unrestricted, mirroring verify_project_access).
    allowed = await allowed_project_ids_for_similar(session, str(_user_id), project_id, cross_project)
    hits = await find_similar(
        boq_position_adapter,
        row,
        project_id=project_id,
        cross_project=cross_project,
        limit=limit,
        allowed_project_ids=allowed,
    )
    return {
        "source_id": str(position_id),
        "limit": limit,
        "cross_project": cross_project,
        "hits": [h.to_dict() for h in hits],
    }


# ── Project Intelligence (RFC 25) ───────────────────────────────────────────


@router.get(
    "/line-items/",
    response_model=list[LineItemResponse],
    summary="Top cost drivers by BOQ line (RFC 25)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_line_items(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project scope"),
    group: Literal["cost"] = Query(
        default="cost",
        description="Grouping strategy. Only 'cost' (largest lines first) is supported; any other value is a 422.",
    ),
    top_n: int = Query(default=20, ge=1, le=200),
    service: BOQService = Depends(_get_service),
) -> list[LineItemResponse]:
    """Return the top-N cost drivers across every BOQ in the project."""
    await verify_project_access(project_id, user_id, session)
    rows = await service.get_line_items(project_id, group=group, top_n=top_n)
    return [LineItemResponse(**r) for r in rows]


@router.get(
    "/cost-rollup/",
    response_model=list[CostRollupItem],
    summary="Cost rollup by classification (RFC 25)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_cost_rollup(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project scope"),
    group_by: str = Query(
        default="din276",
        description="Classification key: din276 | nrm | masterformat | cost_code",
    ),
    service: BOQService = Depends(_get_service),
) -> list[CostRollupItem]:
    """Roll up BOQ totals by classification code (DIN 276 by default)."""
    await verify_project_access(project_id, user_id, session)
    rows = await service.get_cost_rollup(project_id, group_by=group_by)
    return [CostRollupItem(**r) for r in rows]


@router.get(
    "/anomalies/",
    response_model=list[AnomalyResponse],
    summary="BOQ anomaly flags (RFC 25, statistical)",
    dependencies=[Depends(RequirePermission("boq.read"))],
)
async def get_anomalies(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project scope"),
    service: BOQService = Depends(_get_service),
) -> list[AnomalyResponse]:
    """Statistical anomaly detection (z-score + IQR + format checks)."""
    await verify_project_access(project_id, user_id, session)
    rows = await service.get_anomalies(project_id)
    return [AnomalyResponse(**r) for r in rows]
