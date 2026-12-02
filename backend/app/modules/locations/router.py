# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations API routes (mounted at ``/api/v1/locations``).

Endpoints:
    GET    /?project_id=X                 - flat location list with code paths
    POST   /                              - create a location
    GET    /presets                       - location coding presets
    GET    /settings?project_id=X         - project location policy
    PUT    /settings?project_id=X         - change the policy
    GET    /at-point?project_id&document_id&page&x&y - deepest location containing a sheet point
    POST   /resolve                       - find a location by id, code, name or storey
    GET    /element-map?project_id=X      - model element -> locations
    POST   /import/bim-storeys            - one level per model storey
    POST   /import/takt                   - one zone per takt location
    GET    /{id}                          - one location
    PATCH  /{id}                          - update
    DELETE /{id}                          - delete (409 while referenced)
    GET    /{id}/references               - records pointing at the location or below it
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.locations.models import ProjectLocation
from app.modules.locations.presets import load_presets
from app.modules.locations.schemas import (
    ImportResult,
    ImportStoreysRequest,
    ImportTaktRequest,
    LocationAtPoint,
    LocationCreate,
    LocationReference,
    LocationResponse,
    LocationSettingsResponse,
    LocationSettingsUpdate,
    LocationUpdate,
    PresetResponse,
    ResolveRequest,
)
from app.modules.locations.service import LocationService, descendants, locations_at_point, resolve_location

router = APIRouter(tags=["locations"])


def _service(session: SessionDep) -> LocationService:
    return LocationService(session)


def _out(loc: ProjectLocation, path: str = "") -> LocationResponse:
    resp = LocationResponse.model_validate(loc)
    resp.path = path or loc.code
    return resp


@router.get("/", response_model=list[LocationResponse])
async def list_locations(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> list[LocationResponse]:
    """Every location of the project, ordered, each with its code path."""
    await verify_project_access(project_id, user_id, session)
    locations, paths = await service.list_locations(project_id)
    return [_out(loc, paths.get(loc.id, "")) for loc in locations]


@router.post("/", response_model=LocationResponse, status_code=201)
async def create_location(
    data: LocationCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.create")),
    service: LocationService = Depends(_service),
) -> LocationResponse:
    """Create a location."""
    await verify_project_access(data.project_id, user_id, session)
    loc = await service.create(data)
    await session.commit()
    locations, paths = await service.list_locations(data.project_id)
    return _out(loc, paths.get(loc.id, ""))


@router.get("/presets", response_model=list[PresetResponse])
async def list_presets(
    _perm: None = Depends(RequirePermission("locations.read")),
) -> list[PresetResponse]:
    """Location coding presets (generic, national conventions, custom)."""
    return [
        PresetResponse(
            code=code,
            label=p.get("label", code),
            basis=p.get("basis", ""),
            status=p.get("status", ""),
            require_progress_evidence=bool(p.get("require_progress_evidence")),
        )
        for code, p in load_presets().items()
    ]


@router.get("/settings", response_model=LocationSettingsResponse)
async def get_settings(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> LocationSettingsResponse:
    """The project's location policy (defaults from the project's country until saved)."""
    await verify_project_access(project_id, user_id, session)
    return LocationSettingsResponse.model_validate(await service.get_settings(project_id))


@router.put("/settings", response_model=LocationSettingsResponse)
async def update_settings(
    data: LocationSettingsUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    _perm: None = Depends(RequirePermission("locations.settings")),
    service: LocationService = Depends(_service),
) -> LocationSettingsResponse:
    """Change the project's location policy."""
    await verify_project_access(project_id, user_id, session)
    row = await service.update_settings(project_id, data)
    await session.commit()
    return LocationSettingsResponse.model_validate(row)


@router.get("/at-point", response_model=LocationAtPoint)
async def location_at_point(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    document_id: str = Query(..., min_length=1, max_length=36),
    page: int = Query(default=1, ge=1),
    x: float = Query(..., ge=0.0, le=1.0),
    y: float = Query(..., ge=0.0, le=1.0),
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> LocationAtPoint:
    """Deepest zone outline containing the point (x, y normalised 0..1 on the sheet); ``location`` is null on no match."""
    await verify_project_access(project_id, user_id, session)
    locations, paths = await service.list_locations(project_id)
    hits = locations_at_point(locations, document_id, page, x, y)
    matches = [_out(loc, paths.get(loc.id, "")) for loc in hits]
    return LocationAtPoint(location=matches[0] if matches else None, matches=matches)


@router.post("/resolve", response_model=LocationResponse | None)
async def resolve(
    data: ResolveRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.read")),
) -> LocationResponse | None:
    """Find the location a caller means by id, code, name or storey; ``null`` when none matches."""
    await verify_project_access(data.project_id, user_id, session)
    loc = await resolve_location(
        session, data.project_id, location_id=data.location_id, code=data.code, text=data.text, storey=data.storey
    )
    return _out(loc) if loc is not None else None


@router.get("/element-map", response_model=dict[str, list[uuid.UUID]])
async def element_map(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    model_id: uuid.UUID | None = Query(default=None),
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> dict[str, list[uuid.UUID]]:
    """Model element id -> location ids (deepest first) through storey, group or explicit mapping."""
    await verify_project_access(project_id, user_id, session)
    return await service.element_location_map(project_id, model_id)


@router.post("/import/bim-storeys", response_model=ImportResult)
async def import_bim_storeys(
    data: ImportStoreysRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.import")),
    service: LocationService = Depends(_service),
) -> ImportResult:
    """Create one level per distinct storey of a model; storeys already mapped are left alone."""
    await verify_project_access(data.project_id, user_id, session)
    created, existing = await service.import_bim_storeys(data)
    await session.commit()
    return ImportResult(created=[_out(loc) for loc in created], existing=existing)


@router.post("/import/takt", response_model=ImportResult)
async def import_takt(
    data: ImportTaktRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.import")),
    service: LocationService = Depends(_service),
) -> ImportResult:
    """Create one zone per takt location, linked back; takt zones already imported are left alone."""
    await verify_project_access(data.project_id, user_id, session)
    created, existing = await service.import_takt(data)
    await session.commit()
    return ImportResult(created=[_out(loc) for loc in created], existing=existing)


@router.get("/{location_id}", response_model=LocationResponse)
async def get_location(
    location_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> LocationResponse:
    """One location with its code path."""
    loc = await service.get(location_id)
    await verify_project_access(loc.project_id, user_id, session)
    _locations, paths = await service.list_locations(loc.project_id)
    return _out(loc, paths.get(loc.id, ""))


@router.patch("/{location_id}", response_model=LocationResponse)
async def update_location(
    location_id: uuid.UUID,
    data: LocationUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.update")),
    service: LocationService = Depends(_service),
) -> LocationResponse:
    """Update a location (moving it under another parent included)."""
    loc = await service.get(location_id)
    await verify_project_access(loc.project_id, user_id, session)
    loc = await service.update(location_id, data)
    await session.commit()
    _locations, paths = await service.list_locations(loc.project_id)
    return _out(loc, paths.get(loc.id, ""))


@router.delete("/{location_id}", status_code=204)
async def delete_location(
    location_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.delete")),
    service: LocationService = Depends(_service),
) -> None:
    """Delete a location and everything below it; 409 while records still point into it."""
    loc = await service.get(location_id)
    await verify_project_access(loc.project_id, user_id, session)
    await service.delete(location_id)
    await session.commit()


@router.get("/{location_id}/references", response_model=list[LocationReference])
async def location_references(
    location_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    _perm: None = Depends(RequirePermission("locations.read")),
    service: LocationService = Depends(_service),
) -> list[LocationReference]:
    """Count of records of each kind that point at the location or any location below it."""
    loc = await service.get(location_id)
    await verify_project_access(loc.project_id, user_id, session)
    locations, _paths = await service.list_locations(loc.project_id)
    counts = await service.repo.reference_counts(descendants(locations, loc.id))
    return [LocationReference(target_kind=k, count=v) for k, v in counts.items()]
