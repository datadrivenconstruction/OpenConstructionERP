# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Equipment & Fleet API routes.

Endpoints (mounted at /api/v1/equipment/):

    GET    /types                           - List equipment types
    POST   /types                           - Create equipment type

    GET    /equipment                       - List equipment
    POST   /equipment                       - Create equipment
    GET    /equipment/{id}                  - Get single equipment
    PATCH  /equipment/{id}                  - Update equipment
    DELETE /equipment/{id}                  - Delete equipment
    GET    /equipment/{id}/dashboard        - Per-unit dashboard
    GET    /equipment/{id}/health-analytics - Predictive health score + anomalies
    GET    /equipment/{id}/failure-forecast - Predicted next-service date

    POST   /equipment/{id}/telemetry        - Append a telemetry reading
    GET    /equipment/{id}/telemetry        - List telemetry (since=)

    GET    /maintenance-schedules           - List schedules (equipment_id=)
    POST   /maintenance-schedules           - Create schedule
    PATCH  /maintenance-schedules/{id}      - Update schedule
    DELETE /maintenance-schedules/{id}      - Delete schedule
    GET    /maintenance-schedules/due-within  - Generate WO stubs for due schedules

    GET    /maintenance-work-orders         - List WOs
    POST   /maintenance-work-orders         - Create WO
    POST   /maintenance-work-orders/{id}/complete  - Complete WO
    PATCH  /maintenance-work-orders/{id}    - Update WO
    DELETE /maintenance-work-orders/{id}    - Delete WO

    GET    /inspections                     - List inspections (equipment_id=)
    POST   /inspections                     - Create inspection
    PATCH  /inspections/{id}                - Update inspection
    DELETE /inspections/{id}                - Delete inspection
    GET    /inspections/expiring            - Inspections expiring within N days

    GET    /rentals                         - List rentals
    POST   /rentals                         - Create rental
    POST   /rentals/{id}/return             - Return a rental
    PATCH  /rentals/{id}                    - Update rental
    DELETE /rentals/{id}                    - Delete rental

    GET    /fuel-logs                       - List fuel logs (equipment_id=)
    POST   /fuel-logs                       - Create fuel log
    PATCH  /fuel-logs/{id}                  - Update fuel log
    DELETE /fuel-logs/{id}                  - Delete fuel log
    GET    /fuel-logs/efficiency            - L/cost per period for an equipment

    GET    /parts-logs                      - List parts logs (equipment_id=)
    POST   /parts-logs                      - Create parts log

    GET    /damage-reports                  - List damage reports
    POST   /damage-reports                  - Create damage report
    PATCH  /damage-reports/{id}             - Update damage report

    GET    /dashboard/fleet                 - Fleet-wide dashboard
    GET    /dashboard/fleet/optimization    - Fleet optimisation recommendations
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.equipment.models import EquipmentRental
from app.modules.equipment.schemas import (
    DamageReportCreate,
    DamageReportResponse,
    DamageReportUpdate,
    EquipmentCostSummaryResponse,
    EquipmentCreate,
    EquipmentDashboardResponse,
    EquipmentFleetListResponse,
    EquipmentRentalCreate,
    EquipmentRentalResponse,
    EquipmentRentalUpdate,
    EquipmentResponse,
    EquipmentTypeCreate,
    EquipmentTypeListResponse,
    EquipmentTypeResponse,
    EquipmentTypeUpdate,
    EquipmentUpdate,
    FailureForecastResponse,
    FleetDashboardResponse,
    FleetOptimizationResponse,
    FuelLogCreate,
    FuelLogListResponse,
    FuelLogResponse,
    FuelLogUpdate,
    HealthAnalyticsResponse,
    InspectionCreate,
    InspectionResponse,
    InspectionUpdate,
    MaintenanceDueItem,
    MaintenanceDueListResponse,
    MaintenanceScheduleCreate,
    MaintenanceScheduleResponse,
    MaintenanceScheduleUpdate,
    MaintenanceWorkOrderCreate,
    MaintenanceWorkOrderListResponse,
    MaintenanceWorkOrderResponse,
    MaintenanceWorkOrderUpdate,
    PartsLogCreate,
    PartsLogResponse,
    TelemetryReadingCreate,
    TelemetryReadingResponse,
)
from app.modules.equipment.service import EquipmentService

router = APIRouter(tags=["equipment"])
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> EquipmentService:
    return EquipmentService(session)


# ── Equipment Types ──────────────────────────────────────────────────────


@router.get("/types/", response_model=EquipmentTypeListResponse)
async def list_types(
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentTypeListResponse:
    """Every equipment type the tenant has defined.

    The whole taxonomy, not a page of it: ``EquipmentTypeRepository.list_all``
    takes no offset or limit. No paging is introduced here, because adding one
    would turn a list that always answered in full into one that quietly stops
    at a default, and the type picker on the equipment form reads this route.
    """
    types = await service.list_types()
    items = [EquipmentTypeResponse.model_validate(t) for t in types]
    return EquipmentTypeListResponse(items=items, total=len(items), offset=0, limit=len(items))


@router.post("/types/", response_model=EquipmentTypeResponse, status_code=201)
async def create_type(
    data: EquipmentTypeCreate,
    _perm: None = Depends(RequirePermission("equipment.create")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentTypeResponse:
    t = await service.create_type(data)
    return EquipmentTypeResponse.model_validate(t)


@router.patch("/types/{type_id}", response_model=EquipmentTypeResponse)
async def update_type(
    type_id: uuid.UUID,
    data: EquipmentTypeUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentTypeResponse:
    t = await service.type_repo.get_by_id(type_id)
    if t is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Equipment type not found",
        )
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.type_repo.update_fields(type_id, **fields)
        await service.session.refresh(t)
    return EquipmentTypeResponse.model_validate(t)


@router.delete("/types/{type_id}", status_code=204)
async def delete_type(
    type_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await service.delete_type(type_id)


# ── Equipment CRUD ───────────────────────────────────────────────────────


@router.get("/equipment/", response_model=EquipmentFleetListResponse)
async def list_equipment(
    _perm: None = Depends(RequirePermission("equipment.read")),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    status_filter: str | None = Query(default=None, alias="status"),
    type_filter: str | None = Query(default=None, alias="type"),
    ownership: str | None = Query(default=None),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentFleetListResponse:
    """A page of the fleet register, and how big the fleet is.

    The repository has always returned the total alongside the rows and this
    route used to drop it on the floor, so a yard of 340 units answered with 50
    and said nothing about the other 290. ``total`` counts the units matching
    ``status``, ``type`` and ``ownership``, not the page, so a filtered view
    reports the size of what it filtered to.
    """
    items, total = await service.equipment_repo.list_(
        offset=offset,
        limit=limit,
        status=status_filter,
        type_code=type_filter,
        ownership=ownership,
    )
    return EquipmentFleetListResponse(
        items=[EquipmentResponse.model_validate(i) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/equipment/", response_model=EquipmentResponse, status_code=201)
async def create_equipment(
    data: EquipmentCreate,
    _perm: None = Depends(RequirePermission("equipment.create")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentResponse:
    e = await service.create_equipment(data)
    return EquipmentResponse.model_validate(e)


@router.get("/equipment/{equipment_id}", response_model=EquipmentResponse)
async def get_equipment(
    equipment_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentResponse:
    # Equipment is fleet-wide (not project-scoped); the permission guard is the
    # access check, mirroring the list/create handlers.
    e = await service.get_equipment(equipment_id)
    return EquipmentResponse.model_validate(e)


@router.patch("/equipment/{equipment_id}", response_model=EquipmentResponse)
async def update_equipment(
    equipment_id: uuid.UUID,
    data: EquipmentUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentResponse:
    # Equipment is fleet-wide (not project-scoped); the permission guard is the
    # access check. get_equipment raises 404 when the unit does not exist.
    await service.get_equipment(equipment_id)
    e = await service.update_equipment(equipment_id, data)
    return EquipmentResponse.model_validate(e)


@router.delete("/equipment/{equipment_id}", status_code=204)
async def delete_equipment(
    equipment_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    # Equipment is fleet-wide (not project-scoped); the permission guard is the
    # access check. get_equipment raises 404 when the unit does not exist.
    await service.get_equipment(equipment_id)
    await service.delete_equipment(equipment_id)


@router.get(
    "/equipment/{equipment_id}/dashboard",
    response_model=EquipmentDashboardResponse,
)
async def equipment_dashboard(
    equipment_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentDashboardResponse:
    return await service.equipment_dashboard(equipment_id)


@router.get(
    "/equipment/{equipment_id}/cost-summary",
    response_model=EquipmentCostSummaryResponse,
)
async def equipment_cost_summary(
    equipment_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentCostSummaryResponse:
    """Aggregated cost breakdown for one machine.

    Pass ``project_id`` to scope the breakdown to a single project the caller
    can open. Without it, costs from all projects are summed.
    """
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    return await service.equipment_cost_summary(equipment_id, project_id)


# ── Predictive maintenance ───────────────────────────────────────────────


@router.get(
    "/equipment/{equipment_id}/health-analytics",
    response_model=HealthAnalyticsResponse,
)
async def equipment_health_analytics(
    equipment_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> HealthAnalyticsResponse:
    """Deterministic health score (0-100), anomalies and maintenance trend
    derived on the fly from this unit's telemetry history."""
    return await service.health_analytics(equipment_id)


@router.get(
    "/equipment/{equipment_id}/failure-forecast",
    response_model=FailureForecastResponse,
)
async def equipment_failure_forecast(
    equipment_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> FailureForecastResponse:
    """Predicted next-service date and confidence from usage / hours trend."""
    return await service.failure_forecast(equipment_id)


# ── Telemetry ────────────────────────────────────────────────────────────


@router.post(
    "/equipment/{equipment_id}/telemetry",
    response_model=TelemetryReadingResponse,
    status_code=201,
)
async def record_telemetry(
    equipment_id: uuid.UUID,
    data: TelemetryReadingCreate,
    _perm: None = Depends(RequirePermission("equipment.record_telemetry")),
    service: EquipmentService = Depends(_get_service),
) -> TelemetryReadingResponse:
    reading = await service.record_telemetry(equipment_id, data)
    return TelemetryReadingResponse.model_validate(reading)


@router.get(
    "/equipment/{equipment_id}/telemetry",
    response_model=list[TelemetryReadingResponse],
)
async def list_telemetry(
    equipment_id: uuid.UUID,
    since: datetime | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[TelemetryReadingResponse]:
    readings = await service.list_telemetry(equipment_id, since=since, limit=limit)
    return [TelemetryReadingResponse.model_validate(r) for r in readings]


# ── Maintenance Schedules ────────────────────────────────────────────────


@router.get(
    "/maintenance-schedules/",
    response_model=list[MaintenanceScheduleResponse],
)
async def list_schedules(
    equipment_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[MaintenanceScheduleResponse]:
    if equipment_id is not None:
        items = await service.schedule_repo.list_for_equipment(equipment_id)
    else:
        items = await service.schedule_repo.list_active()
    return [MaintenanceScheduleResponse.model_validate(i) for i in items]


@router.post(
    "/maintenance-schedules/",
    response_model=MaintenanceScheduleResponse,
    status_code=201,
)
async def create_schedule(
    data: MaintenanceScheduleCreate,
    _perm: None = Depends(RequirePermission("equipment.create")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceScheduleResponse:
    s = await service.create_schedule(data)
    return MaintenanceScheduleResponse.model_validate(s)


@router.patch(
    "/maintenance-schedules/{schedule_id}",
    response_model=MaintenanceScheduleResponse,
)
async def update_schedule(
    schedule_id: uuid.UUID,
    data: MaintenanceScheduleUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceScheduleResponse:
    schedule = await service.schedule_repo.get_by_id(schedule_id)
    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Maintenance schedule not found",
        )
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.schedule_repo.update_fields(schedule_id, **fields)
        await service.session.refresh(schedule)
    return MaintenanceScheduleResponse.model_validate(schedule)


@router.delete("/maintenance-schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    schedule_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await service.schedule_repo.delete(schedule_id)


@router.get(
    "/maintenance-schedules/due-within",
    response_model=MaintenanceDueListResponse,
)
async def list_due_schedules(
    hours: float = Query(default=50.0, ge=0),
    equipment_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceDueListResponse:
    """Schedules within `hours` of due that have no open work order. Writes nothing."""
    due = await service.due_schedules(equipment_id=equipment_id, lookahead_hours=hours)
    items = [
        MaintenanceDueItem(
            schedule_id=s.id,
            equipment_id=s.equipment_id,
            trigger_type=s.trigger_type,
            scheduled_for=scheduled_for,
            description=s.description,
        )
        for s, scheduled_for in due
    ]
    return MaintenanceDueListResponse(items=items, total=len(items), offset=0, limit=len(items))


@router.post(
    "/maintenance-schedules/due-within/work-orders",
    response_model=list[MaintenanceWorkOrderResponse],
)
async def generate_due_work_orders(
    hours: float = Query(default=50.0, ge=0),
    equipment_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> list[MaintenanceWorkOrderResponse]:
    """Create work-order stubs for schedules within `hours` of due."""
    wos = await service.generate_due_work_orders(
        equipment_id=equipment_id,
        lookahead_hours=hours,
    )
    return [MaintenanceWorkOrderResponse.model_validate(w) for w in wos]


# ── Maintenance Work Orders ──────────────────────────────────────────────


@router.get(
    "/maintenance-work-orders/",
    response_model=MaintenanceWorkOrderListResponse,
)
async def list_work_orders(
    equipment_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceWorkOrderListResponse:
    """List one page of maintenance work orders."""
    items, total = await service.workorder_repo.list_(
        equipment_id=equipment_id,
        status=status_filter,
        offset=offset,
        limit=limit,
    )
    return MaintenanceWorkOrderListResponse(
        items=[MaintenanceWorkOrderResponse.model_validate(i) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/maintenance-work-orders/",
    response_model=MaintenanceWorkOrderResponse,
    status_code=201,
)
async def create_work_order(
    data: MaintenanceWorkOrderCreate,
    _perm: None = Depends(RequirePermission("equipment.create")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceWorkOrderResponse:
    wo = await service.create_work_order(data)
    return MaintenanceWorkOrderResponse.model_validate(wo)


@router.post(
    "/maintenance-work-orders/{work_order_id}/complete",
    response_model=MaintenanceWorkOrderResponse,
)
async def complete_work_order(
    work_order_id: uuid.UUID,
    completed_at: str | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.complete_maintenance")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceWorkOrderResponse:
    wo = await service.complete_work_order(work_order_id, completed_at=completed_at)
    return MaintenanceWorkOrderResponse.model_validate(wo)


@router.patch(
    "/maintenance-work-orders/{work_order_id}",
    response_model=MaintenanceWorkOrderResponse,
)
async def update_work_order(
    work_order_id: uuid.UUID,
    data: MaintenanceWorkOrderUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> MaintenanceWorkOrderResponse:
    wo = await service.workorder_repo.get_by_id(work_order_id)
    if wo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Work order not found",
        )
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.workorder_repo.update_fields(work_order_id, **fields)
        await service.session.refresh(wo)
    return MaintenanceWorkOrderResponse.model_validate(wo)


@router.delete("/maintenance-work-orders/{work_order_id}", status_code=204)
async def delete_work_order(
    work_order_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await service.workorder_repo.delete(work_order_id)


# ── Inspections ──────────────────────────────────────────────────────────


@router.get("/inspections/", response_model=list[InspectionResponse])
async def list_inspections(
    equipment_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[InspectionResponse]:
    if equipment_id is not None:
        items = await service.inspection_repo.list_for_equipment(equipment_id)
    else:
        from datetime import date as _d

        items = await service.inspection_repo.expiring_within(_d.today().isoformat(), 365)
    return [InspectionResponse.model_validate(i) for i in items]


@router.post("/inspections/", response_model=InspectionResponse, status_code=201)
async def create_inspection(
    data: InspectionCreate,
    _perm: None = Depends(RequirePermission("equipment.create")),
    service: EquipmentService = Depends(_get_service),
) -> InspectionResponse:
    insp = await service.create_inspection(data)
    return InspectionResponse.model_validate(insp)


@router.get("/inspections/expiring", response_model=list[InspectionResponse])
async def expiring_inspections(
    days: int = Query(default=30, ge=1, le=365),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[InspectionResponse]:
    items = await service.expiring_inspections(days=days)
    return [InspectionResponse.model_validate(i) for i in items]


@router.patch("/inspections/{inspection_id}", response_model=InspectionResponse)
async def update_inspection(
    inspection_id: uuid.UUID,
    data: InspectionUpdate,
    _perm: None = Depends(RequirePermission("equipment.approve_inspection")),
    service: EquipmentService = Depends(_get_service),
) -> InspectionResponse:
    insp = await service.inspection_repo.get_by_id(inspection_id)
    if insp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inspection not found",
        )
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.inspection_repo.update_fields(inspection_id, **fields)
        await service.session.refresh(insp)
    return InspectionResponse.model_validate(insp)


@router.delete("/inspections/{inspection_id}", status_code=204)
async def delete_inspection(
    inspection_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await service.inspection_repo.delete(inspection_id)


# ── Rentals ──────────────────────────────────────────────────────────────


@router.get("/rentals/", response_model=list[EquipmentRentalResponse])
async def list_rentals(
    user_id: CurrentUserId,
    session: SessionDep,
    equipment_id: uuid.UUID | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[EquipmentRentalResponse]:
    # A rental bills one project: name one the caller can open, or get the
    # rentals of every project they can open (all of them for an admin).
    visible: set[uuid.UUID] | None = None
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    else:
        visible = await accessible_project_ids(session, user_id)
    items, _ = await service.rental_repo.list_(
        equipment_id=equipment_id,
        project_id=project_id,
        project_ids=visible,
        status=status_filter,
        offset=offset,
        limit=limit,
    )
    return [EquipmentRentalResponse.model_validate(i) for i in items]


@router.post("/rentals/", response_model=EquipmentRentalResponse, status_code=201)
async def create_rental(
    data: EquipmentRentalCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("equipment.assign")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentRentalResponse:
    # The rental bills the project, so the caller must be able to open it.
    await verify_project_access(data.project_id, user_id, session)
    try:
        rental = await service.create_rental(data)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return EquipmentRentalResponse.model_validate(rental)


async def _reachable_rental(
    rental_id: uuid.UUID,
    user_id: str,
    session: AsyncSession,
    service: EquipmentService,
) -> EquipmentRental:
    """Load a rental the caller may act on: 404 when missing or on a project they cannot open."""
    rental = await service.rental_repo.get_by_id(rental_id)
    if rental is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rental not found",
        )
    # The rental bills its project, so its project is the boundary, as on create.
    await verify_project_access(rental.project_id, user_id, session)
    return rental


@router.post("/rentals/{rental_id}/return", response_model=EquipmentRentalResponse)
async def return_rental(
    rental_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    # A date, not free text: "20.12.2026" used to be stored as the end and bill the hire as zero.
    end_date: date | None = Query(default=None),
    _perm: None = Depends(RequirePermission("equipment.assign")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentRentalResponse:
    await _reachable_rental(rental_id, user_id, session, service)
    rental = await service.return_rental(rental_id, end_date=end_date.isoformat() if end_date else None)
    return EquipmentRentalResponse.model_validate(rental)


@router.patch("/rentals/{rental_id}", response_model=EquipmentRentalResponse)
async def update_rental(
    rental_id: uuid.UUID,
    data: EquipmentRentalUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("equipment.assign")),
    service: EquipmentService = Depends(_get_service),
) -> EquipmentRentalResponse:
    rental = await _reachable_rental(rental_id, user_id, session, service)
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.rental_repo.update_fields(rental_id, **fields)
        await service.session.refresh(rental)
    return EquipmentRentalResponse.model_validate(rental)


@router.delete("/rentals/{rental_id}", status_code=204)
async def delete_rental(
    rental_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await _reachable_rental(rental_id, user_id, session, service)
    await service.rental_repo.delete(rental_id)


# ── Fuel Logs ────────────────────────────────────────────────────────────


@router.get("/fuel-logs/", response_model=FuelLogListResponse)
async def list_fuel_logs(
    equipment_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> FuelLogListResponse:
    """List one page of fuel logs for one machine."""
    items, total = await service.fuel_repo.list_for_equipment(equipment_id, offset=offset, limit=limit)
    return FuelLogListResponse(
        items=[FuelLogResponse.model_validate(i) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/fuel-logs/", response_model=FuelLogResponse, status_code=201)
async def create_fuel_log(
    data: FuelLogCreate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> FuelLogResponse:
    log = await service.create_fuel_log(data)
    return FuelLogResponse.model_validate(log)


@router.patch("/fuel-logs/{log_id}", response_model=FuelLogResponse)
async def update_fuel_log(
    log_id: uuid.UUID,
    data: FuelLogUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> FuelLogResponse:
    log = await service.fuel_repo.get_by_id(log_id)
    if log is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fuel log not found")
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.fuel_repo.update_fields(log_id, **fields)
        await service.session.refresh(log)
    return FuelLogResponse.model_validate(log)


@router.delete("/fuel-logs/{log_id}", status_code=204)
async def delete_fuel_log(
    log_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.delete")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    await service.fuel_repo.delete(log_id)


@router.get("/fuel-logs/efficiency", response_model=dict[str, Decimal])
async def fuel_efficiency(
    equipment_id: uuid.UUID = Query(...),
    period_start: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    period_end: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> dict[str, Decimal]:
    return await service.fuel_repo.fuel_consumption(equipment_id, period_start, period_end)


# ── Parts Logs ───────────────────────────────────────────────────────────


@router.get("/parts-logs/", response_model=list[PartsLogResponse])
async def list_parts_logs(
    equipment_id: uuid.UUID = Query(...),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[PartsLogResponse]:
    items, _ = await service.parts_repo.list_for_equipment(equipment_id, offset=offset, limit=limit)
    return [PartsLogResponse.model_validate(i) for i in items]


@router.post("/parts-logs/", response_model=PartsLogResponse, status_code=201)
async def create_parts_log(
    data: PartsLogCreate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> PartsLogResponse:
    p = await service.create_parts_log(data)
    return PartsLogResponse.model_validate(p)


# ── Damage Reports ───────────────────────────────────────────────────────


@router.get("/damage-reports/", response_model=list[DamageReportResponse])
async def list_damage_reports(
    equipment_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> list[DamageReportResponse]:
    items, _ = await service.damage_repo.list_(
        equipment_id=equipment_id,
        status=status_filter,
        offset=offset,
        limit=limit,
    )
    return [DamageReportResponse.model_validate(i) for i in items]


@router.post(
    "/damage-reports/",
    response_model=DamageReportResponse,
    status_code=201,
)
async def create_damage_report(
    data: DamageReportCreate,
    _perm: None = Depends(RequirePermission("equipment.record_damage")),
    service: EquipmentService = Depends(_get_service),
) -> DamageReportResponse:
    d = await service.record_damage(data)
    return DamageReportResponse.model_validate(d)


@router.patch(
    "/damage-reports/{report_id}",
    response_model=DamageReportResponse,
)
async def update_damage_report(
    report_id: uuid.UUID,
    data: DamageReportUpdate,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> DamageReportResponse:
    d = await service.damage_repo.get_by_id(report_id)
    if d is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Damage report not found",
        )
    fields = data.model_dump(exclude_unset=True)
    if fields:
        await service.damage_repo.update_fields(report_id, **fields)
        await service.session.refresh(d)
    return DamageReportResponse.model_validate(d)


@router.delete("/damage-reports/{report_id}", status_code=204)
async def delete_damage_report(
    report_id: uuid.UUID,
    _perm: None = Depends(RequirePermission("equipment.update")),
    service: EquipmentService = Depends(_get_service),
) -> None:
    d = await service.damage_repo.get_by_id(report_id)
    if d is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Damage report not found",
        )
    await service.damage_repo.delete(report_id)


# ── Fleet Dashboard ──────────────────────────────────────────────────────


@router.get("/dashboard/fleet", response_model=FleetDashboardResponse)
async def fleet_dashboard(
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> FleetDashboardResponse:
    return await service.fleet_dashboard()


@router.get(
    "/dashboard/fleet/optimization",
    response_model=FleetOptimizationResponse,
)
async def fleet_optimization(
    target_utilization: float = Query(default=70.0, ge=0, le=100),
    window_days: int = Query(default=30, ge=1, le=365),
    _perm: None = Depends(RequirePermission("equipment.read")),
    service: EquipmentService = Depends(_get_service),
) -> FleetOptimizationResponse:
    """Fleet-wide optimisation: underutilised units, maintenance bundles and
    estimated monthly idle-cost savings."""
    return await service.fleet_optimization(
        target_utilization_pct=target_utilization,
        window_days=window_days,
    )


# Telematics: device ingest, ISO 15143-3 / CSV import, utilisation, hire allocation, rules.
from app.modules.equipment.telematics_router import router as _telematics_router  # noqa: E402

router.include_router(_telematics_router)

# Rate catalogue: internal plant rates per month, day and hour.
from app.modules.equipment.rate_router import router as _rate_router  # noqa: E402

router.include_router(_rate_router)
