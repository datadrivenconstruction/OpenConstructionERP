# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠5D Cost Model API routes.

Endpoints:
    GET    /projects/{project_id}/5d/dashboard          - aggregated KPIs
    GET    /projects/{project_id}/5d/s-curve             - S-curve time series
    GET    /projects/{project_id}/5d/cash-flow           - cash flow data
    GET    /projects/{project_id}/5d/contract-exposure   - committed vs budget exposure
    GET    /projects/{project_id}/5d/budget              - budget summary by category
    GET    /projects/{project_id}/5d/budget-lines        - detailed budget lines
    POST   /projects/{project_id}/5d/budget-lines        - create budget line
    PATCH  /5d/budget-lines/{line_id}                    - update budget line
    DELETE /5d/budget-lines/{line_id}                    - delete budget line
    POST   /projects/{project_id}/5d/generate-budget     - auto-generate from BOQ
    POST   /projects/{project_id}/5d/snapshots           - create EVM snapshot
    GET    /projects/{project_id}/5d/snapshots           - list snapshots
    PATCH  /5d/snapshots/{snapshot_id}                   - update snapshot (notes, values)
    POST   /projects/{project_id}/5d/generate-cash-flow  - generate from schedule
    GET    /projects/{project_id}/5d/evm                 - full EVM calculation
    POST   /projects/{project_id}/5d/what-if             - create what-if scenario
    GET    /projects/{project_id}/spine/position-actuals/ - per bill position, money and site record
    GET    /projects/{project_id}/spine/commitment-grid/ - per bill line: budget, committed, remaining, received
    GET    /projects/{project_id}/cost-control/          - forecast per cost line or contract
    GET    /projects/{project_id}/cost-control/snapshots/ - saved forecasts
    POST   /projects/{project_id}/cost-control/snapshots/ - save today's forecast
    GET    /cost-control/snapshots/{snapshot_id}/        - one saved forecast
    DELETE /cost-control/snapshots/{snapshot_id}/        - remove a saved forecast
    GET    /projects/{project_id}/cost-control/unassigned/ - lines whose money is on no cost line
    POST   /projects/{project_id}/cost-control/assign/   - put such lines on a cost line
    PUT    /cost-control/lines/{line_id}/forecast/       - manual forecast with a reason
    DELETE /cost-control/lines/{line_id}/forecast/       - back to the automatic forecast
    GET    /cost-control/lines/{line_id}/history/        - why the forecast is what it is
    GET    /projects/{project_id}/cost-control/settings/ - forecast method and evidence threshold
    PUT    /projects/{project_id}/cost-control/settings/ - choose them (managers)
    GET    /projects/{project_id}/cost-control/forecast/ - methods in force, open draft, checks V19 V20 V22
    PUT    /cost-control/lines/{line_id}/method/         - one line read with its own method
    DELETE /cost-control/lines/{line_id}/method/         - back to the project's method
    PUT    /cost-control/snapshots/{snapshot_id}/notes/{row_key}/ - comment and evidence on a draft line
    POST   /cost-control/snapshots/{snapshot_id}/refresh/ - today's figures into a draft
    POST   /cost-control/snapshots/{snapshot_id}/freeze/ - freeze a draft for good
    GET    /projects/{project_id}/cost-control/compare/  - snapshots side by side
    GET    /projects/{project_id}/cost-control/ladder/   - from one total to another, line by line
    GET    /projects/{project_id}/cost-control/phases/   - every cost layer on the account tree
    GET    /projects/{project_id}/cost-control/export/{kind}/ - PDF or workbook of a cost report
    GET    /code-lists/                                  - code lists a structure can be built from
    GET    /code-lists/{key}/                            - one code list with its entries
    POST   /projects/{project_id}/code-lists/import/     - import a CSV or Excel code list
    DELETE /projects/{project_id}/code-lists/{key}/      - remove an imported code list
    GET    /projects/{project_id}/spine/structure/       - account tree with money, suspense, findings
    POST   /projects/{project_id}/spine/structure/apply-code-list/ - create the accounts of a list
    GET    /boqs/{boq_id}/allocations/                   - the vector of every position, coverage
    PUT    /positions/{position_id}/allocation/          - put a position on one or more cost lines
    DELETE /positions/{position_id}/allocation/          - take a position off its cost lines
"""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status

from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    get_current_user_payload,
    verify_project_access,
)
from app.modules.costmodel.company_accounts import CompanyAccountService
from app.modules.costmodel.cost_control_forecast import ForecastDocsService
from app.modules.costmodel.cost_control_schemas import (
    AssignRequest,
    AssignResult,
    ChainReport,
    CostControlReport,
    CostControlSettingsInfo,
    CostControlSettingsRequest,
    DeltaLadder,
    DirectCostRequest,
    DirectCostResult,
    ForecastOverrideInfo,
    ForecastOverrideRequest,
    ForecastPanel,
    InheritResult,
    LineHistory,
    LineMethodChoice,
    LineMethodRequest,
    PhaseComparison,
    SetVectorRequest,
    SetVectorResult,
    SnapshotCreateRequest,
    SnapshotDetail,
    SnapshotLine,
    SnapshotMatrix,
    SnapshotNoteRequest,
    SnapshotPage,
    SnapshotSummary,
    UnassignedPage,
)
from app.modules.costmodel.cost_control_service import CostControlService
from app.modules.costmodel.models import CostForecastSnapshot
from app.modules.costmodel.position_actuals import build_position_actuals
from app.modules.costmodel.schemas import (
    BudgetLineCreate,
    BudgetLineResponse,
    BudgetLineUpdate,
    BudgetSummary,
    BudgetSyncStatus,
    CashFlowData,
    CashFlowResponse,
    CommitmentGridResponse,
    CommitmentGridRow,
    CommitmentSourceRow,
    CommitmentSourcesResponse,
    CompanyAccountComparison,
    CompanyAccountCreate,
    CompanyAccountListResponse,
    CompanyAccountResponse,
    CompanyAccountUpdate,
    ContractExposureResponse,
    ControlAccountCreate,
    ControlAccountResponse,
    ControlAccountUpdate,
    CostLineCreate,
    CostLineResponse,
    CostLineRollupResponse,
    CostLineUpdate,
    DashboardResponse,
    EVMResponse,
    PositionActualsResponse,
    PositionActualsRow,
    SCurveData,
    SnapshotCreate,
    SnapshotResponse,
    SnapshotUpdate,
    SpineGenerationResult,
    SpineLinkRequest,
    SpineRollupResponse,
    VarianceResponse,
    WhatIfAdjustments,
    WhatIfResult,
)
from app.modules.costmodel.service import CostModelService, CostSpineService
from app.modules.costmodel.structure_schemas import (
    ApplyCodeListRequest,
    ApplyCodeListResult,
    BoqAllocations,
    CodeListDetail,
    CodeListImportResult,
    CodeListPage,
    PositionAllocationOut,
    PositionAllocationRequest,
    StructureTree,
)
from app.modules.costmodel.structure_service import MAX_UPLOAD_BYTES, CostStructureService

router = APIRouter(tags=["costmodel"])


def _get_service(session: SessionDep) -> CostModelService:
    return CostModelService(session)


def _get_spine_service(session: SessionDep) -> CostSpineService:
    return CostSpineService(session)


def _str_to_float(value: object) -> float:
    """Convert a string-stored numeric value to float, defaulting to 0.0.

    Mirrors the service-layer helper so the Monte Carlo endpoint can read the
    Decimal-as-string ``planned`` totals returned by the FX-aware aggregator
    without re-importing a private symbol.
    """
    if value is None:
        return 0.0
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0.0


async def _distinct_budget_currencies(
    session: SessionDep,
    project_id: uuid.UUID,
    budget_line_model: type,
    select_fn: object,
) -> set[str]:
    """Return the distinct non-blank ISO currency codes used by a project's budget lines.

    Currency-blending fix: callers use this to decide whether summing across
    lines is safe (one currency) or whether to surface a ``mixed_currency``
    flag (multiple currencies, which may have been blended across missing
    fx_rates). Blank/None currencies are ignored - they are legacy rows
    written before the multi-currency wave and are treated as project base.
    """
    stmt = select_fn(budget_line_model.currency).where(budget_line_model.project_id == project_id).distinct()
    result = await session.execute(stmt)
    return {(row[0] or "").strip().upper() for row in result.all() if (row[0] or "").strip()}


# ── Helper: convert model → response ────────────────────────────────────────


def _snapshot_to_response(snap: object) -> SnapshotResponse:
    """Convert a CostSnapshot ORM model to a SnapshotResponse."""
    return SnapshotResponse(
        id=snap.id,  # type: ignore[attr-defined]
        project_id=snap.project_id,  # type: ignore[attr-defined]
        period=snap.period,  # type: ignore[attr-defined]
        planned_cost=float(snap.planned_cost),  # type: ignore[attr-defined]
        earned_value=float(snap.earned_value),  # type: ignore[attr-defined]
        actual_cost=float(snap.actual_cost),  # type: ignore[attr-defined]
        forecast_eac=float(snap.forecast_eac),  # type: ignore[attr-defined]
        spi=float(snap.spi),  # type: ignore[attr-defined]
        cpi=float(snap.cpi),  # type: ignore[attr-defined]
        notes=snap.notes,  # type: ignore[attr-defined]
        metadata_=snap.metadata_,  # type: ignore[attr-defined]
        created_at=snap.created_at,  # type: ignore[attr-defined]
        updated_at=snap.updated_at,  # type: ignore[attr-defined]
    )


def _budget_line_to_response(
    line: object, *, committed: Decimal | None = None, committed_from_documents: bool = False
) -> BudgetLineResponse:
    """Convert a BudgetLine ORM model to a BudgetLineResponse.

    ``committed`` overrides the stored ``committed_amount`` with the value the
    5D dashboard counts for the line (see ``BudgetLineRepository.effective_committed``).
    """
    return BudgetLineResponse(
        id=line.id,  # type: ignore[attr-defined]
        project_id=line.project_id,  # type: ignore[attr-defined]
        boq_position_id=line.boq_position_id,  # type: ignore[attr-defined]
        activity_id=line.activity_id,  # type: ignore[attr-defined]
        category=line.category,  # type: ignore[attr-defined]
        description=line.description,  # type: ignore[attr-defined]
        planned_amount=float(line.planned_amount),  # type: ignore[attr-defined]
        committed_amount=committed if committed is not None else float(line.committed_amount),  # type: ignore[attr-defined]
        committed_from_documents=committed_from_documents,
        actual_amount=float(line.actual_amount),  # type: ignore[attr-defined]
        forecast_amount=float(line.forecast_amount),  # type: ignore[attr-defined]
        earned_amount=getattr(line, "earned_amount", None),
        period_start=line.period_start,  # type: ignore[attr-defined]
        period_end=line.period_end,  # type: ignore[attr-defined]
        currency=line.currency,  # type: ignore[attr-defined]
        overrun_alert_threshold_pct=getattr(line, "overrun_alert_threshold_pct", "0") or "0",
        overrun_alerted_at=getattr(line, "overrun_alerted_at", None),
        metadata_=line.metadata_,  # type: ignore[attr-defined]
        created_at=line.created_at,  # type: ignore[attr-defined]
        updated_at=line.updated_at,  # type: ignore[attr-defined]
    )


def _cash_flow_to_response(entry: object) -> CashFlowResponse:
    """Convert a CashFlow ORM model to a CashFlowResponse."""
    return CashFlowResponse(
        id=entry.id,  # type: ignore[attr-defined]
        project_id=entry.project_id,  # type: ignore[attr-defined]
        period=entry.period,  # type: ignore[attr-defined]
        category=entry.category,  # type: ignore[attr-defined]
        planned_inflow=float(entry.planned_inflow),  # type: ignore[attr-defined]
        planned_outflow=float(entry.planned_outflow),  # type: ignore[attr-defined]
        actual_inflow=float(entry.actual_inflow),  # type: ignore[attr-defined]
        actual_outflow=float(entry.actual_outflow),  # type: ignore[attr-defined]
        cumulative_planned=float(entry.cumulative_planned),  # type: ignore[attr-defined]
        cumulative_actual=float(entry.cumulative_actual),  # type: ignore[attr-defined]
        metadata_=entry.metadata_,  # type: ignore[attr-defined]
        created_at=entry.created_at,  # type: ignore[attr-defined]
        updated_at=entry.updated_at,  # type: ignore[attr-defined]
    )


# ── Dashboard & Analytics ────────────────────────────────────────────────────


@router.get(
    "/projects/{project_id}/5d/dashboard/",
    response_model=DashboardResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_dashboard(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> DashboardResponse:
    """Get aggregated 5D cost dashboard KPIs for a project."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_dashboard(project_id)


@router.get(
    "/projects/{project_id}/5d/s-curve/",
    response_model=SCurveData,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_s_curve(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> SCurveData:
    """Get S-curve time series data for chart visualisation."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_s_curve(project_id)


@router.get(
    "/projects/{project_id}/5d/cash-flow/",
    response_model=CashFlowData,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cash_flow(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> CashFlowData:
    """Get monthly cash flow data for chart display."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_cash_flow(project_id)


@router.get(
    "/projects/{project_id}/5d/contract-exposure/",
    response_model=ContractExposureResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_contract_exposure(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> ContractExposureResponse:
    """Get the project contract-exposure view (committed vs budget by cost group)."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_contract_exposure(project_id)


# ── Budget ───────────────────────────────────────────────────────────────────


@router.get(
    "/projects/{project_id}/5d/budget/",
    response_model=BudgetSummary,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_budget_summary(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> BudgetSummary:
    """Get budget summary grouped by cost category."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_budget_summary(project_id)


@router.get(
    "/projects/{project_id}/5d/budget-lines/",
    response_model=list[BudgetLineResponse],
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_budget_lines(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    category: str | None = Query(default=None, description="Filter by cost category"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
    service: CostModelService = Depends(_get_service),
) -> list[BudgetLineResponse]:
    """List detailed budget lines for a project."""
    await verify_project_access(project_id, user_id, session)
    lines, _ = await service.list_budget_lines(project_id, category=category, offset=offset, limit=limit)
    # Show the committed the dashboard counts, so the rows add up to it: a
    # line whose cost line has purchase orders or contracts shows its share
    # of them instead of the hand-typed figure.
    effective, _unbudgeted, from_documents = await service.budget_repo.effective_committed(project_id)
    return [
        _budget_line_to_response(
            line,
            committed=effective[line.id].quantize(Decimal("0.01")) if line.id in from_documents else None,
            committed_from_documents=line.id in from_documents,
        )
        for line in lines
    ]


@router.post(
    "/projects/{project_id}/5d/budget-lines/",
    response_model=BudgetLineResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_budget_line(
    project_id: uuid.UUID,
    data: BudgetLineCreate,
    _user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> BudgetLineResponse:
    """Create a new budget line for a project."""
    await verify_project_access(project_id, _user_id, session)
    data.project_id = project_id
    line = await service.create_budget_line(data)
    return _budget_line_to_response(line)


@router.patch(
    "/5d/budget-lines/{line_id}",
    response_model=BudgetLineResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def update_budget_line(
    line_id: uuid.UUID,
    data: BudgetLineUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> BudgetLineResponse:
    """Update a budget line (committed, actual, forecast amounts, etc.)."""
    existing = await service.budget_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget line not found")
    await verify_project_access(existing.project_id, user_id, session)
    line = await service.update_budget_line(line_id, data)
    return _budget_line_to_response(line)


@router.patch(
    "/5d/budget-lines/{line_id}/overrun-alert-threshold",
    response_model=BudgetLineResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def set_overrun_alert_threshold(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    threshold: float = Query(
        ...,
        ge=0.0,
        le=100.0,
        description="Percentage above planned that arms a cost-overrun alert (0 disables).",
    ),
    service: CostModelService = Depends(_get_service),
) -> BudgetLineResponse:
    """Set the cost-overrun alert threshold on a budget line (Gap D).

    ``threshold`` is a percentage in ``[0, 100]``; ``0`` disables alerting on
    the line. When the line's ``actual_amount`` later breaches
    ``planned_amount * (1 + threshold / 100)``, the cost-overrun subscriber
    notifies the project owner (subject to a 24h cooldown).
    """
    existing = await service.budget_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget line not found")
    await verify_project_access(existing.project_id, user_id, session)
    line = await service.set_overrun_alert_threshold(line_id, threshold)
    return _budget_line_to_response(line)


@router.delete(
    "/5d/budget-lines/{line_id}",
    status_code=204,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def delete_budget_line(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> None:
    """Delete a budget line."""
    existing = await service.budget_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget line not found")
    await verify_project_access(existing.project_id, user_id, session)
    await service.delete_budget_line(line_id)


# ── Budget Generation ────────────────────────────────────────────────────────


@router.post(
    "/projects/{project_id}/5d/generate-budget/",
    response_model=list[BudgetLineResponse],
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def generate_budget(
    project_id: uuid.UUID,
    _user_id: CurrentUserId,
    session: SessionDep,
    body: dict,
    service: CostModelService = Depends(_get_service),
) -> list[BudgetLineResponse]:
    """Auto-generate budget lines from BOQ positions.

    The request body should look like ``{"boq_id": "<uuid>"}``. If `boq_id` is
    omitted, the project's first/largest BOQ is used automatically.
    """
    await verify_project_access(project_id, _user_id, session)
    raw_boq_id = body.get("boq_id") if isinstance(body, dict) else None
    if raw_boq_id:
        try:
            boq_id = uuid.UUID(str(raw_boq_id))
        except (ValueError, TypeError) as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid boq_id: {e}",
            )
    else:
        # Auto-pick: project's first BOQ (most-positions wins)
        picked = await service.pick_default_boq(project_id)
        if picked is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No BOQ found for this project - create one first.",
            )
        boq_id = picked

    lines = await service.generate_budget_from_boq(project_id, boq_id)
    return [_budget_line_to_response(line) for line in lines]


@router.get(
    "/projects/{project_id}/5d/budget-sync-status/",
    response_model=BudgetSyncStatus,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def budget_sync_status(
    project_id: uuid.UUID,
    _user_id: CurrentUserId,
    session: SessionDep,
    boq_id: uuid.UUID | None = Query(default=None, description="Bill to check; defaults to the project's latest."),
    service: CostModelService = Depends(_get_service),
) -> BudgetSyncStatus:
    """Positions of the bill that have no budget line yet. Read-only: nothing is created."""
    await verify_project_access(project_id, _user_id, session)
    if boq_id is None:
        boq_id = await service.pick_default_boq(project_id)
        if boq_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No BOQ found for this project - create one first.",
            )
    return await service.budget_sync_status(project_id, boq_id)


# ── Snapshots (EVM) ─────────────────────────────────────────────────────────


@router.post(
    "/projects/{project_id}/5d/snapshots/",
    response_model=SnapshotResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_snapshot(
    project_id: uuid.UUID,
    data: SnapshotCreate,
    _user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> SnapshotResponse:
    """Create a new EVM cost snapshot for a project."""
    await verify_project_access(project_id, _user_id, session)
    data.project_id = project_id
    snapshot = await service.create_snapshot(data)
    return _snapshot_to_response(snapshot)


@router.get(
    "/projects/{project_id}/5d/snapshots/",
    response_model=list[SnapshotResponse],
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_snapshots(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    period_from: str | None = Query(default=None, description="Start period (YYYY-MM)"),
    period_to: str | None = Query(default=None, description="End period (YYYY-MM)"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: CostModelService = Depends(_get_service),
) -> list[SnapshotResponse]:
    """List EVM snapshots for a project, optionally filtered by period range."""
    await verify_project_access(project_id, user_id, session)
    snapshots, _ = await service.list_snapshots(
        project_id,
        period_from=period_from,
        period_to=period_to,
        offset=offset,
        limit=limit,
    )
    return [_snapshot_to_response(snap) for snap in snapshots]


@router.patch(
    "/5d/snapshots/{snapshot_id}",
    response_model=SnapshotResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def update_snapshot(
    snapshot_id: uuid.UUID,
    data: SnapshotUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> SnapshotResponse:
    """Update an EVM cost snapshot (notes, values, etc.)."""
    existing = await service.get_snapshot(snapshot_id)
    await verify_project_access(existing.project_id, user_id, session)
    snapshot = await service.update_snapshot(snapshot_id, data)
    return _snapshot_to_response(snapshot)


@router.delete(
    "/projects/{project_id}/5d/snapshots/{snapshot_id}",
    status_code=204,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def delete_snapshot(
    project_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> None:
    """Delete an EVM cost snapshot."""
    await verify_project_access(project_id, user_id, session)
    snapshot = await service.get_snapshot(snapshot_id)
    if str(snapshot.project_id) != str(project_id):
        raise HTTPException(status_code=404, detail="Snapshot not found")
    await service.delete_snapshot(snapshot_id)


# ── EVM (Earned Value Management) ───────────────────────────────────────────


@router.get(
    "/projects/{project_id}/5d/evm/",
    response_model=EVMResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_evm(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    as_of: date | None = Query(default=None, description="Report/data date; defaults to the schedule data date."),
    service: CostModelService = Depends(_get_service),
) -> EVMResponse:
    """Calculate full EVM metrics from schedule progress and budget data.

    Returns BAC, PV, EV, AC, SV, CV, SPI, CPI, EAC, ETC, VAC, TCPI
    computed by linking budget lines to schedule activities.
    """
    await verify_project_access(project_id, user_id, session)
    return await service.calculate_evm(project_id, as_of=as_of)


# ── What-If Scenarios ──────────────────────────────────────────────────────


@router.post(
    "/projects/{project_id}/5d/what-if/",
    response_model=WhatIfResult,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_what_if_scenario(
    project_id: uuid.UUID,
    data: WhatIfAdjustments,
    _user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> WhatIfResult:
    """Create a what-if cost scenario by applying percentage adjustments.

    Clones current budget state, applies material/labor/duration adjustments,
    and returns the impact on EAC. Also creates a snapshot for the scenario.
    """
    await verify_project_access(project_id, _user_id, session)
    return await service.create_what_if_scenario(project_id, data)


# ── Cash Flow Generation ────────────────────────────────────────────────────


@router.post(
    "/projects/{project_id}/5d/generate-cash-flow/",
    response_model=list[CashFlowResponse],
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def generate_cash_flow(
    project_id: uuid.UUID,
    _user_id: CurrentUserId,
    session: SessionDep,
    service: CostModelService = Depends(_get_service),
) -> list[CashFlowResponse]:
    """Generate cash flow entries by spreading budget across schedule."""
    await verify_project_access(project_id, _user_id, session)
    entries = await service.generate_cash_flow_from_schedule(project_id)
    return [_cash_flow_to_response(entry) for entry in entries]


# ── Monte Carlo Cost Simulation ──────────────────────────────────────────────


@router.post(
    "/projects/{project_id}/5d/monte-carlo/",
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def run_monte_carlo(
    project_id: uuid.UUID,
    session: SessionDep,
    _user_id: CurrentUserId,
    iterations: int = Query(default=1000, ge=100, le=5000),
    service: CostModelService = Depends(_get_service),
) -> dict:
    """Run Monte Carlo cost risk simulation.

    Generates N random cost outcomes based on category-level uncertainty,
    then returns percentile estimates (P50, P80, P95) and a histogram.
    """
    await verify_project_access(project_id, _user_id, session)
    import random

    from sqlalchemy import select

    from app.modules.costmodel.models import BudgetLine

    # ── Money correctness (currency-blending fix) ────────────────────────────
    # Previously this aggregated planned_amount with a raw SQL
    # ``func.sum(cast(BudgetLine.planned_amount, Float))`` grouped by category
    # only - it ignored each line's ``currency`` and never converted through
    # the project's fx_rates. For any multi-currency project that silently
    # summed e.g. USD + EUR + JPY into one scalar BAC, so every derived
    # percentile/mean/std_dev/histogram was computed on a meaningless mixed-
    # currency number. We now reuse the FX-aware ``aggregate_by_category``
    # (same helper the dashboard / budget summary / EVM already use), which
    # converts every line to the project base currency before summing, and we
    # label the whole simulation with that base ISO currency.
    rows = await service.budget_repo.aggregate_by_category(project_id)
    categories = [{"category": r["category"], "planned": _str_to_float(r["planned"])} for r in rows]

    # Resolve the project base currency to LABEL the result. Falls back to ""
    # (unknown) rather than hardcoding "EUR" - the UI renders a bare number
    # for a blank/invalid code instead of mislabelling foreign money as EUR.
    currency = await service._get_project_currency(project_id)

    # Guard: if budget lines carry more than one distinct ISO currency we may
    # have converted across missing fx_rates (foreign lines with no rate are
    # kept in their own units by the aggregator), so surface a mixed_currency
    # flag instead of pretending the scalar is clean. A single distinct
    # currency (or only-base/blank rows) is treated as clean.
    line_ccys = await _distinct_budget_currencies(session, project_id, BudgetLine, select)
    mixed_currency = len(line_ccys) > 1

    bac = sum(c["planned"] for c in categories)
    if bac <= 0:
        from fastapi import HTTPException

        raise HTTPException(400, detail="No budget data. Generate budget from BOQ first.")

    # Uncertainty by category (standard deviation as fraction of planned)
    uncertainty = {
        "material": 0.12,
        "labor": 0.08,
        "equipment": 0.10,
        "subcontractor": 0.15,
        "overhead": 0.05,
        "contingency": 0.20,
    }

    results: list[float] = []
    for _ in range(iterations):
        total = 0.0
        for cat in categories:
            std = uncertainty.get(cat["category"], 0.10)
            simulated = random.gauss(cat["planned"], cat["planned"] * std)
            total += max(0, simulated)
        results.append(round(total, 2))

    results.sort()
    n = len(results)
    mean = sum(results) / n

    # Histogram (10 bins)
    mn, mx = results[0], results[-1]
    step = (mx - mn) / 10 if mx > mn else 1
    histogram = []
    for i in range(10):
        lo = mn + i * step
        hi = mn + (i + 1) * step
        if i < 9:
            count = sum(1 for v in results if lo <= v < hi)
        else:
            count = sum(1 for v in results if lo <= v <= hi)
        histogram.append({"from": round(lo, 0), "to": round(hi, 0), "count": count})

    return {
        "iterations": n,
        "bac": round(bac, 2),
        "min": results[0],
        "max": results[-1],
        "mean": round(mean, 2),
        "p50": results[min(int(n * 0.50), n - 1)],
        "p80": results[min(int(n * 0.80), n - 1)],
        "p95": results[min(int(n * 0.95), n - 1)],
        "std_dev": round((sum((r - mean) ** 2 for r in results) / n) ** 0.5, 2),
        "histogram": histogram,
        # Currency-blending fix: label the simulation with the project's base
        # ISO currency (blank when unknown - never hardcoded EUR) and flag when
        # the underlying budget lines mixed currencies so the client can warn.
        "currency": currency,
        "mixed_currency": mixed_currency,
    }


# ── Project Intelligence (RFC 25) ───────────────────────────────────────────


@router.get(
    "/variance/",
    response_model=VarianceResponse,
    summary="Budget variance KPI (RFC 25)",
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_variance(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(..., description="Project scope"),
    service: CostModelService = Depends(_get_service),
) -> VarianceResponse:
    """Return budget-variance KPI for the Estimation Dashboard."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_variance(project_id)


# ── Company accounts: one list for all projects ───────────────────────────────


@router.get(
    "/company-accounts/",
    response_model=CompanyAccountListResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_company_accounts(
    session: SessionDep,
    include_inactive: bool = Query(default=False),
) -> CompanyAccountListResponse:
    """The cost accounts the company keeps for all its projects."""
    rows = await CompanyAccountService(session).list_accounts(include_inactive=include_inactive)
    items = [CompanyAccountResponse.model_validate(row) for row in rows]
    return CompanyAccountListResponse(items=items, total=len(items))


@router.post(
    "/company-accounts/",
    response_model=CompanyAccountResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def create_company_account(data: CompanyAccountCreate, session: SessionDep) -> CompanyAccountResponse:
    """Add an account to the company list."""
    return CompanyAccountResponse.model_validate(await CompanyAccountService(session).create(data))


@router.patch(
    "/company-accounts/{account_id}",
    response_model=CompanyAccountResponse,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def update_company_account(
    account_id: uuid.UUID, data: CompanyAccountUpdate, session: SessionDep
) -> CompanyAccountResponse:
    """Rename a company account or stop offering it."""
    return CompanyAccountResponse.model_validate(await CompanyAccountService(session).update(account_id, data))


@router.get(
    "/company-accounts/{account_id}/compare/",
    response_model=CompanyAccountComparison,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def compare_company_account(
    account_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep
) -> CompanyAccountComparison:
    """The account side by side in every project the caller may see."""
    service = CompanyAccountService(session)
    figures, truncated = await service.compare(account_id, await accessible_project_ids(session, user_id))
    return CompanyAccountComparison(
        account=CompanyAccountResponse.model_validate(await service.get(account_id)),
        projects=figures,
        truncated=truncated,
    )


@router.post(
    "/projects/{project_id}/spine/accounts/from-company/{account_id}/",
    response_model=ControlAccountResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def use_company_account(
    project_id: uuid.UUID, account_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep
) -> ControlAccountResponse:
    """Take a company account over into the project."""
    await verify_project_access(project_id, user_id, session)
    return await CompanyAccountService(session).use_in_project(account_id, project_id)


# ── Cost Spine: control accounts ──────────────────────────────────────────────


@router.get(
    "/projects/{project_id}/spine/accounts/",
    response_model=list[ControlAccountResponse],
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_control_accounts(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> list[ControlAccountResponse]:
    """List the project's control accounts, tree-ordered."""
    await verify_project_access(project_id, user_id, session)
    return await service.list_accounts(project_id)


@router.post(
    "/projects/{project_id}/spine/accounts/",
    response_model=ControlAccountResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_control_account(
    project_id: uuid.UUID,
    data: ControlAccountCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> ControlAccountResponse:
    """Create a control account under a project."""
    await verify_project_access(project_id, user_id, session)
    data.project_id = project_id
    return await service.create_account(data)


@router.patch(
    "/spine/accounts/{account_id}",
    response_model=ControlAccountResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def update_control_account(
    account_id: uuid.UUID,
    data: ControlAccountUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> ControlAccountResponse:
    """Update a control account (resolves the row, then verifies project access)."""
    existing = await service.account_repo.get_by_id(account_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control account not found")
    await verify_project_access(existing.project_id, user_id, session)
    return await service.update_account(account_id, data)


@router.delete(
    "/spine/accounts/{account_id}",
    status_code=204,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def delete_control_account(
    account_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> None:
    """Delete a control account (409 when cost lines still reference it)."""
    existing = await service.account_repo.get_by_id(account_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control account not found")
    await verify_project_access(existing.project_id, user_id, session)
    await service.delete_account(account_id)


# ── Cost Spine: cost lines ────────────────────────────────────────────────────


@router.get(
    "/projects/{project_id}/spine/lines/",
    response_model=list[CostLineResponse],
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_cost_lines(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    control_account_id: uuid.UUID | None = Query(default=None, description="Filter by control account"),
    line_status: str | None = Query(default=None, alias="status", description="Filter by cost-line status"),
    search: str | None = Query(
        default=None,
        min_length=1,
        max_length=200,
        description="Narrow by code or description (case-insensitive substring)",
    ),
    linked_to_position: bool | None = Query(
        default=None,
        description="True for lines carrying a BOQ position, False for those without",
    ),
    boq_position_id: uuid.UUID | None = Query(default=None, description="Resolve the line for one BOQ position"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    service: CostSpineService = Depends(_get_spine_service),
) -> list[CostLineResponse]:
    """List cost lines for a project, optionally filtered by account/status/search.

    ``search`` exists so a client offering a picker over a large bill can find a
    line that sorts past the first page. Without it the only way to reach the
    two-thousandth position is to page the whole project into the browser, and a
    client that pages only the first page shows a partial list as though it were
    the whole register.
    """
    await verify_project_access(project_id, user_id, session)
    return await service.list_lines(
        project_id,
        control_account_id=control_account_id,
        status=line_status,
        search=search,
        linked_to_position=linked_to_position,
        boq_position_id=boq_position_id,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/projects/{project_id}/spine/lines/",
    response_model=CostLineResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_cost_line(
    project_id: uuid.UUID,
    data: CostLineCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> CostLineResponse:
    """Create a cost line under a project."""
    await verify_project_access(project_id, user_id, session)
    data.project_id = project_id
    return await service.create_line(data)


@router.patch(
    "/spine/lines/{line_id}",
    response_model=CostLineResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def update_cost_line(
    line_id: uuid.UUID,
    data: CostLineUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> CostLineResponse:
    """Update a cost line (resolves the row, then verifies project access)."""
    existing = await service.line_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
    await verify_project_access(existing.project_id, user_id, session)
    return await service.update_line(line_id, data)


@router.delete(
    "/spine/lines/{line_id}",
    status_code=204,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def delete_cost_line(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> None:
    """Delete a cost line (409 with linked counts when references remain)."""
    existing = await service.line_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
    await verify_project_access(existing.project_id, user_id, session)
    await service.delete_line(line_id)


@router.get(
    "/spine/lines/{line_id}/rollup/",
    response_model=CostLineRollupResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_line_rollup(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> CostLineRollupResponse:
    """Return the money rollup for a single cost line."""
    existing = await service.line_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
    await verify_project_access(existing.project_id, user_id, session)
    return await service.rollup_for_line(line_id)


@router.post(
    "/spine/lines/{line_id}/link/",
    response_model=CostLineRollupResponse,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def link_cost_line_target(
    line_id: uuid.UUID,
    data: SpineLinkRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> CostLineRollupResponse:
    """Link a downstream entity (BOQ position / budget / PO item / contract line / RFQ)."""
    existing = await service.line_repo.get_by_id(line_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost line not found")
    await verify_project_access(existing.project_id, user_id, session)
    return await service.link_target(line_id, data.target_type, data.target_id)


# ── Cost Spine: generation + project rollup ───────────────────────────────────


@router.post(
    "/projects/{project_id}/spine/generate-from-boq/",
    response_model=SpineGenerationResult,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def generate_spine_from_boq(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    body: dict | None = None,
    service: CostSpineService = Depends(_get_spine_service),
) -> SpineGenerationResult:
    """Generate the cost spine from a BOQ (idempotent).

    Body may contain ``{"boq_id": "<uuid>", "standard": "<code list key>"}``;
    without ``boq_id`` the project's most-recent BOQ is used, without
    ``standard`` the project's classification standard.
    """
    await verify_project_access(project_id, user_id, session)
    boq_id: uuid.UUID | None = None
    raw_standard = body.get("standard") if isinstance(body, dict) else None
    standard = str(raw_standard).strip()[:40] if raw_standard else None
    raw_boq_id = body.get("boq_id") if isinstance(body, dict) else None
    if raw_boq_id:
        try:
            boq_id = uuid.UUID(str(raw_boq_id))
        except (ValueError, TypeError) as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid boq_id: {e}",
            )
    return await service.generate_from_boq(project_id, boq_id, standard)


@router.get(
    "/projects/{project_id}/spine/rollup/",
    response_model=SpineRollupResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_spine_rollup(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostSpineService = Depends(_get_spine_service),
) -> SpineRollupResponse:
    """Return the project-wide Cost Spine rollup (accounts + lines + totals)."""
    await verify_project_access(project_id, user_id, session)
    return await service.rollup_for_project(project_id)


@router.get(
    "/projects/{project_id}/spine/commitment-grid/",
    response_model=CommitmentGridResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_commitment_grid(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    boq_id: uuid.UUID | None = Query(default=None, description="Narrow to one bill of quantities"),
) -> CommitmentGridResponse:
    """Per bill line: budget, committed (orders + subcontracts), remaining and received.

    Findings carry ``procurement.line_over_committed`` per line and
    ``cvr.target_rate_basis`` once when some lines have no target rate.
    """
    from app.core.validation.rules.commercial_control import evaluate
    from app.modules.costmodel.commitment_grid import build_commitment_grid

    await verify_project_access(project_id, user_id, session)
    grid = await build_commitment_grid(session, project_id, boq_id=boq_id)
    rows = [CommitmentGridRow.model_validate(row) for row in grid.rows]
    findings = await evaluate(
        {
            "grid_rows": [
                {
                    "id": str(r.boq_position_id),
                    "ordinal": r.ordinal,
                    "budget_qty": str(r.budget_qty),
                    "committed_qty": str(r.committed_qty),
                    "budget_value": str(r.budget_value),
                    "committed_value": str(r.committed_value),
                }
                for r in grid.rows
            ],
            "budget_positions": [
                {"id": str(r.boq_position_id), "ordinal": r.ordinal, "basis": r.budget_basis} for r in grid.rows
            ],
        },
        target_type="commitment_grid",
        target_id=str(project_id),
    )
    return CommitmentGridResponse(currency=grid.currency, rows=rows, totals=grid.totals, findings=findings)


@router.get(
    "/projects/{project_id}/spine/commitment-grid/{position_id}/sources/",
    response_model=CommitmentSourcesResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_commitment_sources(
    project_id: uuid.UUID,
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
) -> CommitmentSourcesResponse:
    """The order items and subcontract lines behind one commitment grid row; they sum to its figures."""
    from app.modules.costmodel.commitment_grid import position_sources
    from app.modules.costmodel.position_actuals import _project_currency

    await verify_project_access(project_id, user_id, session)
    pos, records = await position_sources(session, project_id, position_id)
    if pos is None:
        raise HTTPException(status_code=404, detail="Position not found on this project")
    return CommitmentSourcesResponse(
        currency=await _project_currency(session, project_id),
        boq_position_id=position_id,
        cost_line_id=getattr(pos, "cost_line_id", None),
        sources=[CommitmentSourceRow.model_validate(r) for r in records],
    )


@router.get(
    "/projects/{project_id}/spine/position-actuals/",
    response_model=PositionActualsResponse,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_position_actuals(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    boq_id: uuid.UUID | None = Query(default=None, description="Narrow to one bill of quantities"),
    position_id: list[uuid.UUID] | None = Query(
        default=None,
        description="Narrow to specific positions; repeat the parameter for more than one",
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
) -> PositionActualsResponse:
    """What has actually happened against each bill position.

    The rollup above answers this per cost line and in money alone. This
    answers it per bill position, which is the language the estimate is written
    in, and puts the site's own record next to the money: percent complete from
    the progress module and material consumed from the site inventory ledger.

    ``boq_id`` and ``position_id`` narrow the query before the aggregates run,
    so a drawer opened on one position does not pay for the whole project.
    Without either, positions come back in bill order and ``offset``/``limit``
    page them.
    """
    await verify_project_access(project_id, user_id, session)
    report = await build_position_actuals(
        session,
        project_id,
        boq_id=boq_id,
        position_ids=list(position_id) if position_id else None,
        offset=offset,
        limit=limit,
    )
    return PositionActualsResponse(
        currency=report.currency,
        rows=[
            PositionActualsRow(
                boq_position_id=row.boq_position_id,
                ordinal=row.ordinal,
                description=row.description,
                unit=row.unit,
                cost_line_id=row.cost_line_id,
                cost_line_code=row.cost_line_code,
                on_cost_spine=row.on_cost_spine,
                norm_id=row.norm_id,
                norm_work_key=row.norm_work_key,
                estimate_quantity=row.estimate_quantity,
                estimate_unit_rate=row.estimate_unit_rate,
                estimate_amount=row.estimate_amount,
                cost_budget_amount=row.cost_budget_amount,
                budget_basis=row.budget_basis,
                budget_planned=row.budget_planned,
                budget_actual=row.budget_actual,
                committed_amount=row.committed_amount,
                contracted_amount=row.contracted_amount,
                claimed_amount=row.claimed_amount,
                uncommitted_amount=row.uncommitted_amount,
                installed_percent=row.installed_percent,
                installed_amount=row.installed_amount,
                consumed_quantity=row.consumed_quantity,
                consumed_amount=row.consumed_amount,
                labour_hours=row.labour_hours,
                plant_hours=row.plant_hours,
                labour_hours_per_installed_unit=row.labour_hours_per_installed_unit,
                hauled_quantity=row.hauled_quantity,
                haul_amount=row.haul_amount,
            )
            for row in report.rows
        ],
        totals={k: str(v) for k, v in report.totals.items()},
        positions_off_spine=report.positions_off_spine,
    )


# ── Cost control: forecast per cost line, snapshots, manual forecasts ─────────


def _get_cost_control_service(session: SessionDep) -> CostControlService:
    return CostControlService(session)


@router.get(
    "/projects/{project_id}/cost-control/",
    response_model=CostControlReport,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_report(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    axis: str = Query(default="cost_line", pattern="^(cost_line|contract)$"),
    service: CostControlService = Depends(_get_cost_control_service),
) -> CostControlReport:
    """Budget, award, changes, certified, paid and forecast, per cost line or per contract."""
    await verify_project_access(project_id, user_id, session)
    return await service.report(project_id, axis=axis)


@router.get(
    "/projects/{project_id}/cost-control/unassigned/",
    response_model=UnassignedPage,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_cost_control_unassigned(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
    service: CostControlService = Depends(_get_cost_control_service),
) -> UnassignedPage:
    """Contract lines and order items whose money sits on no cost line."""
    await verify_project_access(project_id, user_id, session)
    return await service.unassigned(project_id, offset=offset, limit=limit)


@router.post(
    "/projects/{project_id}/cost-control/assign/",
    response_model=AssignResult,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def assign_cost_control_lines(
    project_id: uuid.UUID,
    body: AssignRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> AssignResult:
    """Put contract lines, order items, contracts, change items or invoice lines on one cost line."""
    await verify_project_access(project_id, user_id, session)
    return await service.assign(project_id, body, user_id)


@router.get(
    "/projects/{project_id}/cost-control/chain/",
    response_model=ChainReport,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_chain(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
) -> ChainReport:
    """Suspense buckets of everything on no cost line, and the chain rules V6 to V10 and V15."""
    from app.core.i18n import get_locale
    from app.modules.costmodel.chain_service import CostChainService

    await verify_project_access(project_id, user_id, session)
    report = await CostChainService(session).report(project_id, locale=get_locale())
    return ChainReport.model_validate(
        {**report, "findings": [f.model_dump() for f in report["findings"]]},
    )


@router.put(
    "/projects/{project_id}/cost-control/vectors/",
    response_model=SetVectorResult,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def set_cost_control_vector(
    project_id: uuid.UUID,
    body: SetVectorRequest,
    user_id: CurrentUserId,
    session: SessionDep,
) -> SetVectorResult:
    """Put one row on a cost line, back on what it inherits, or off every line.

    A row put on a line other than the one it inherits needs a reason, kept on
    the row with who and when.
    """
    from app.modules.costmodel.inheritance_service import set_vector

    await verify_project_access(project_id, user_id, session)
    result = await set_vector(
        session,
        project_id,
        kind=body.kind,
        target_id=body.id,
        mode=body.mode,
        cost_line_id=body.cost_line_id,
        reason=body.reason,
        user_id=user_id,
    )
    await session.flush()
    return SetVectorResult(
        cost_line_id=result.get("cost_line_id"),
        source=result.get("source"),
        override=bool(result.get("override")),
    )


@router.post(
    "/projects/{project_id}/cost-control/inherit/",
    response_model=InheritResult,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def inherit_cost_control_accounts(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
) -> InheritResult:
    """Give every row with no cost line the account it inherits; rows on a line are left alone."""
    from app.modules.costmodel.chain_service import CostChainService

    await verify_project_access(project_id, user_id, session)
    return InheritResult(**await CostChainService(session).inherit_missing(project_id))


@router.post(
    "/projects/{project_id}/cost-control/invoices/{invoice_id}/direct-contract/",
    response_model=DirectCostResult,
    status_code=201,
    dependencies=[
        Depends(RequirePermission("costmodel.write")),
        Depends(RequirePermission("contracts.create")),
    ],
)
async def record_invoice_as_direct_cost(
    project_id: uuid.UUID,
    invoice_id: uuid.UUID,
    body: DirectCostRequest,
    user_id: CurrentUserId,
    session: SessionDep,
) -> DirectCostResult:
    """Record a supplier invoice without a contract as a lump-sum direct cost contract on one account."""
    from app.modules.costmodel.chain_service import CostChainService

    await verify_project_access(project_id, user_id, session)
    result = await CostChainService(session).direct_cost_contract(project_id, invoice_id, body.cost_line_id, user_id)
    return DirectCostResult(
        contract_id=result["contract_id"],
        contract_code=result["contract_code"],
        contract_line_id=result["contract_line_id"],
    )


@router.get(
    "/projects/{project_id}/cost-control/snapshots/",
    response_model=SnapshotPage,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_cost_control_snapshots(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
    service: CostControlService = Depends(_get_cost_control_service),
) -> SnapshotPage:
    """Saved forecasts of the project, oldest first."""
    await verify_project_access(project_id, user_id, session)
    return await service.list_snapshots(project_id, offset=offset, limit=limit)


@router.post(
    "/projects/{project_id}/cost-control/snapshots/",
    response_model=SnapshotSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def create_cost_control_snapshot(
    project_id: uuid.UUID,
    body: SnapshotCreateRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> SnapshotSummary:
    """Save the report as it stands today, optionally tagged with a cost stage."""
    await verify_project_access(project_id, user_id, session)
    return await service.create_snapshot(project_id, body, str(user_id) if user_id else None)


@router.get(
    "/cost-control/snapshots/{snapshot_id}/",
    response_model=SnapshotDetail,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_snapshot(
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> SnapshotDetail:
    """One saved forecast with its rows."""
    project_id, detail = await service.get_snapshot(snapshot_id)
    await verify_project_access(project_id, user_id, session)
    return detail


@router.delete(
    "/cost-control/snapshots/{snapshot_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def delete_cost_control_snapshot(
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> None:
    """Remove a draft snapshot. A frozen one is a record and answers 409."""
    await verify_project_access(await service.snapshot_project(snapshot_id), user_id, session)
    await service.delete_snapshot(snapshot_id)


@router.put(
    "/cost-control/lines/{line_id}/forecast/",
    response_model=ForecastOverrideInfo,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def set_cost_line_forecast(
    line_id: uuid.UUID,
    body: ForecastOverrideRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> ForecastOverrideInfo:
    """Overrule the automatic forecast of one cost line, with a reason."""
    line = await service.line_project(line_id)
    await verify_project_access(line.project_id, user_id, session)
    return await service.set_override(line, body, str(user_id) if user_id else None)


@router.delete(
    "/cost-control/lines/{line_id}/forecast/",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def clear_cost_line_forecast(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> None:
    """Go back to the automatic forecast. The manual one stays in the history."""
    line = await service.line_project(line_id)
    await verify_project_access(line.project_id, user_id, session)
    await service.clear_override(line, str(user_id) if user_id else None)


@router.get(
    "/cost-control/lines/{line_id}/history/",
    response_model=LineHistory,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_line_history(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostControlService = Depends(_get_cost_control_service),
) -> LineHistory:
    """Why the line's forecast is what it is: saved forecasts, approved changes, manual forecasts."""
    line = await service.line_project(line_id)
    await verify_project_access(line.project_id, user_id, session)
    return await service.line_history(line)


# ── Forecast method, snapshot documentation, comparison and exports ───────────


def _get_forecast_service(session: SessionDep) -> ForecastDocsService:
    return ForecastDocsService(session)


@router.get(
    "/projects/{project_id}/cost-control/settings/",
    response_model=CostControlSettingsInfo,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_settings(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> CostControlSettingsInfo:
    """The project's forecast method and the move above which a line needs evidence."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_settings(project_id)


@router.put(
    "/projects/{project_id}/cost-control/settings/",
    response_model=CostControlSettingsInfo,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def put_cost_control_settings(
    project_id: uuid.UUID,
    body: CostControlSettingsRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> CostControlSettingsInfo:
    """Choose the project's forecast method and evidence threshold. Managers only: it moves every line."""
    await verify_project_access(project_id, user_id, session)
    return await service.put_settings(project_id, body, str(user_id) if user_id else None)


@router.get(
    "/projects/{project_id}/cost-control/forecast/",
    response_model=ForecastPanel,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_forecast_panel(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> ForecastPanel:
    """Methods in force, the open draft and the documentation checks V19, V20 and V22."""
    await verify_project_access(project_id, user_id, session)
    return await service.panel(project_id)


@router.put(
    "/cost-control/lines/{line_id}/method/",
    response_model=LineMethodChoice,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def set_cost_line_method(
    line_id: uuid.UUID,
    body: LineMethodRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> LineMethodChoice:
    """Read one line with its own forecast method. An open manual amount on it is closed."""
    line = await service.control.line_project(line_id)
    await verify_project_access(line.project_id, user_id, session)
    return await service.set_line_method(line, body, str(user_id) if user_id else None)


@router.delete(
    "/cost-control/lines/{line_id}/method/",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def clear_cost_line_method(
    line_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> None:
    """Back to the project's forecast method."""
    line = await service.control.line_project(line_id)
    await verify_project_access(line.project_id, user_id, session)
    await service.clear_line_method(line)


async def _snapshot_for(
    snapshot_id: uuid.UUID, user_id: uuid.UUID | str | None, session: SessionDep, service: ForecastDocsService
) -> CostForecastSnapshot:
    snap = await service.snapshot(snapshot_id)
    await verify_project_access(snap.project_id, user_id, session)
    return snap


@router.put(
    "/cost-control/snapshots/{snapshot_id}/notes/{row_key}/",
    response_model=SnapshotLine,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def put_cost_control_snapshot_note(
    snapshot_id: uuid.UUID,
    row_key: str,
    body: SnapshotNoteRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> SnapshotLine:
    """Comment and evidence behind one line of a draft snapshot. A frozen snapshot answers 409."""
    snap = await _snapshot_for(snapshot_id, user_id, session, service)
    return await service.put_note(snap, row_key, body, str(user_id) if user_id else None)


@router.post(
    "/cost-control/snapshots/{snapshot_id}/refresh/",
    response_model=SnapshotSummary,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def refresh_cost_control_snapshot(
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> SnapshotSummary:
    """Take today's figures into a draft; its notes stay on their lines."""
    snap = await _snapshot_for(snapshot_id, user_id, session, service)
    return await service.refresh(snap)


@router.post(
    "/cost-control/snapshots/{snapshot_id}/freeze/",
    response_model=SnapshotSummary,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def freeze_cost_control_snapshot(
    snapshot_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> SnapshotSummary:
    """Freeze a draft for good. Refused (422) while a move above the threshold has no comment and evidence."""
    snap = await _snapshot_for(snapshot_id, user_id, session, service)
    return await service.freeze(snap, str(user_id) if user_id else None)


@router.get(
    "/projects/{project_id}/cost-control/compare/",
    response_model=SnapshotMatrix,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def compare_cost_control_snapshots(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    ids: str = Query(default="", max_length=600, description="Comma separated snapshot ids, oldest first"),
    live: bool = Query(default=True),
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> SnapshotMatrix:
    """Snapshots side by side; without ids, the latest five frozen ones and today's figures."""
    await verify_project_access(project_id, user_id, session)
    parsed: list[uuid.UUID] = []
    for raw in (part.strip() for part in ids.split(",")):
        if not raw:
            continue
        try:
            parsed.append(uuid.UUID(raw))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="ids") from exc
    return await service.matrix(project_id, parsed or None, include_live=live)


@router.get(
    "/projects/{project_id}/cost-control/ladder/",
    response_model=DeltaLadder,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_ladder(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    start: str = Query(default="", max_length=40),
    end: str = Query(default="live", max_length=40),
    min_step: Decimal = Query(default=Decimal("0"), ge=0, max_digits=18, decimal_places=2),
    limit: int = Query(default=25, ge=1, le=500),
    service: ForecastDocsService = Depends(_get_forecast_service),
) -> DeltaLadder:
    """From one total to another, line by line: by default from the latest frozen snapshot to today."""
    await verify_project_access(project_id, user_id, session)
    return await service.ladder(project_id, start=start or None, end=end or None, min_step=min_step, limit=limit)


@router.get(
    "/projects/{project_id}/cost-control/phases/",
    response_model=PhaseComparison,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_control_phases(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
) -> PhaseComparison:
    """Budget, estimate, tender, award, changes, measured, invoiced, forecast side by side on the account tree."""
    from app.modules.costmodel.cost_control_phases import phase_comparison

    await verify_project_access(project_id, user_id, session)
    return await phase_comparison(session, project_id)


@router.get(
    "/projects/{project_id}/cost-control/export/{kind}/",
    response_model=None,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def export_cost_control(
    project_id: uuid.UUID,
    kind: str,
    user_id: CurrentUserId,
    session: SessionDep,
    format: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),  # noqa: A002 - the query parameter every export takes
    locale: str = Query(default="", max_length=20),
    snapshot_id: uuid.UUID | None = Query(default=None),
    payload: dict = Depends(get_current_user_payload),
) -> Response:
    """The cost report, phase comparison, invoice ledger or forecast documentation as PDF or workbook."""
    from app.core.content_disposition import attachment_disposition
    from app.core.i18n import get_locale
    from app.modules.costmodel.cost_control_export import (
        EXPORT_KINDS,
        media_type,
        render_export,
        rendered_language,
    )

    if kind not in EXPORT_KINDS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown export")
    await verify_project_access(project_id, user_id, session)
    if kind == "invoice_ledger":
        # The ledger belongs to payment release: reading it asks for that module's own permission too.
        await RequirePermission("payment_release.read")(payload)
    requested = locale.strip() or get_locale()
    data, filename = await render_export(session, project_id, kind, format, requested, snapshot_id=snapshot_id)
    return Response(
        content=data,
        media_type=media_type(format),
        headers={
            "Content-Disposition": attachment_disposition(filename),
            "Content-Language": rendered_language(requested),
        },
    )


# ── Cost structure: code lists, tree, vectors ─────────────────────────────────


def _get_structure_service(session: SessionDep) -> CostStructureService:
    return CostStructureService(session)


@router.get(
    "/code-lists/",
    response_model=CodeListPage,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def list_code_lists(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID | None = Query(default=None),
    service: CostStructureService = Depends(_get_structure_service),
) -> CodeListPage:
    """The shipped and pack code lists, plus the project's own when ``project_id`` is given."""
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    items = await service.list_code_lists(project_id)
    return CodeListPage(items=items, total=len(items), offset=0, limit=len(items))


@router.get(
    "/code-lists/{key}/",
    response_model=CodeListDetail,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_code_list(
    key: str,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID | None = Query(default=None),
    service: CostStructureService = Depends(_get_structure_service),
) -> CodeListDetail:
    """One code list with its entries in tree order."""
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    return await service.code_list_detail(key, project_id)


@router.post(
    "/projects/{project_id}/code-lists/import/",
    response_model=CodeListImportResult,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def import_code_list(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    file: UploadFile = File(..., description="CSV or XLSX with the columns code, title and optionally parent"),
    key: str = Form(..., max_length=40),
    name: str = Form(..., max_length=200),
    dry_run: bool = Form(default=True),
    service: CostStructureService = Depends(_get_structure_service),
) -> CodeListImportResult:
    """Validate a company code list and, unless ``dry_run`` or a row is wrong, store it for the project."""
    await verify_project_access(project_id, user_id, session)
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    return await service.import_code_list(
        project_id,
        filename=file.filename or "",
        content=content,
        key=key,
        name=name,
        dry_run=dry_run,
        user_id=str(user_id) if user_id else None,
    )


@router.delete(
    "/projects/{project_id}/code-lists/{key}/",
    status_code=204,
    dependencies=[Depends(RequirePermission("costmodel.manage"))],
)
async def delete_code_list(
    project_id: uuid.UUID,
    key: str,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> None:
    """Remove an imported code list (409 while accounts are built from it)."""
    await verify_project_access(project_id, user_id, session)
    await service.delete_code_list(project_id, key)


@router.get(
    "/projects/{project_id}/spine/structure/",
    response_model=StructureTree,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_cost_structure(
    project_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> StructureTree:
    """The account tree with own, posted and total money, the suspense buckets and rules V1 to V5."""
    from app.core.i18n import get_locale

    await verify_project_access(project_id, user_id, session)
    return await service.tree(project_id, locale=get_locale())


@router.post(
    "/projects/{project_id}/spine/structure/apply-code-list/",
    response_model=ApplyCodeListResult,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def apply_code_list(
    project_id: uuid.UUID,
    body: ApplyCodeListRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> ApplyCodeListResult:
    """Create the accounts of a code list, down to ``max_level``; existing accounts are kept."""
    await verify_project_access(project_id, user_id, session)
    return await service.apply_code_list(project_id, body.key, body.max_level)


@router.get(
    "/boqs/{boq_id}/allocations/",
    response_model=BoqAllocations,
    dependencies=[Depends(RequirePermission("costmodel.read"))],
)
async def get_boq_allocations(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> BoqAllocations:
    """Every costed position of a bill with the cost lines it is on, and the coverage."""
    from app.modules.boq.models import BOQ

    boq = await session.get(BOQ, boq_id)
    if boq is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")
    await verify_project_access(boq.project_id, user_id, session)
    return await service.boq_allocations(boq_id)


@router.put(
    "/positions/{position_id}/allocation/",
    response_model=PositionAllocationOut,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def put_position_allocation(
    position_id: uuid.UUID,
    body: PositionAllocationRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> PositionAllocationOut:
    """Put a position on one cost line, or split it by percent or quantity over several."""
    project_id = await service.project_of_position(position_id)
    await verify_project_access(project_id, user_id, session)
    return await service.set_allocation(position_id, body, str(user_id) if user_id else None)


@router.delete(
    "/positions/{position_id}/allocation/",
    response_model=PositionAllocationOut,
    dependencies=[Depends(RequirePermission("costmodel.write"))],
)
async def clear_position_allocation(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: CostStructureService = Depends(_get_structure_service),
) -> PositionAllocationOut:
    """Take a position off every cost line."""
    project_id = await service.project_of_position(position_id)
    await verify_project_access(project_id, user_id, session)
    return await service.clear_allocation(position_id, str(user_id) if user_id else None)


# ── Cash-flow forecast (project and portfolio) ───────────────────────────────

from app.modules.costmodel.cashflow_forecast_router import router as _cashflow_forecast_router  # noqa: E402

router.include_router(_cashflow_forecast_router)

# ── Budget ledger: transfers and budget modifications ───────────────────────

from app.modules.costmodel.budget_ledger_router import router as _budget_ledger_router  # noqa: E402

router.include_router(_budget_ledger_router)

# ── Cost-type grid: budget and forecast per cost code x cost type ───────────

from app.modules.costmodel.cost_type_router import router as _cost_type_router  # noqa: E402

router.include_router(_cost_type_router)
