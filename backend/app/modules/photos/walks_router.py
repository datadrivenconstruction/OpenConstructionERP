# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site walk API, included by the photos router under ``/api/v1/photos/walks/``.

GET|POST   /walks/?project_id=                    timeline of walks (route_key, from, to) | create
GET        /walks/kpis/?project_id=               walks per week and issues raised (last 8 weeks)
GET|PATCH|DELETE /walks/{id}/                     one walk with its ordered points and hotspots
POST       /walks/{id}/complete/ | /repeat/       finish | a new dated walk of the same route
POST       /walks/{id}/links/                     feed every captured photo to a diary, progress entry, ...
GET        /walks/{id}/validation/                rule set ``site_walks`` as a traffic light
POST       /walks/{id}/points/ | /points/reorder/
PATCH|DELETE /walks/{id}/points/{pid}/
POST       /walks/{id}/points/{pid}/capture/      multipart panorama upload (+ heading, device JSON)
GET        /walks/{id}/points/{pid}/history/      the same station on every dated walk of the route
POST       /walks/{id}/points/{pid}/issues/{punch|ncr|rfi}/   issue with photo and view direction
POST       /walks/{id}/points/{pid}/pin/          plan room pin with photo and heading

Reads need ``photos.read``; changes ``photos.walks.edit``; deleting a walk
``photos.walks.delete``. Raising an issue also needs the create permission of
the module that owns it.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.core.i18n import get_locale, t
from app.core.photo_evidence import parse_device_capture
from app.core.rate_limiter import upload_limiter
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.photos.models import PhotoSiteWalk
from app.modules.photos.schemas import (
    FeedIn,
    PinOut,
    PointHistoryResponse,
    PointIn,
    PointPatch,
    ReorderIn,
    RepeatIn,
    WalkIn,
    WalkIssueIn,
    WalkIssueOut,
    WalkKpiOut,
    WalkListResponse,
    WalkOut,
    WalkPatch,
    WalkPinIn,
    WalkPointOut,
)
from app.modules.photos.walks_service import WalksService

router = APIRouter(prefix="/walks", tags=["photos"])

_READ = Depends(RequirePermission("photos.read"))
_EDIT = Depends(RequirePermission("photos.walks.edit"))


def _fail(code: int, key: str) -> HTTPException:
    return HTTPException(status_code=code, detail=t(key, get_locale()))


async def _walk(walk_id: uuid.UUID, user_id: str, service: WalksService) -> PhotoSiteWalk:
    walk = await service.get_walk(walk_id)
    await verify_project_access(walk.project_id, user_id, service.session)
    return walk


@router.get("/", response_model=WalkListResponse)
async def list_walks(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    route_key: str | None = Query(None, max_length=32),
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    _: None = _READ,
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    items, total = await WalksService(session).list_walks(
        project_id, route_key=route_key, date_from=date_from, date_to=date_to, offset=offset, limit=limit
    )
    return {"items": items, "total": total, "offset": offset, "limit": limit}


@router.post("/", response_model=WalkOut, status_code=status.HTTP_201_CREATED)
async def create_walk(body: WalkIn, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT) -> dict[str, Any]:
    await verify_project_access(body.project_id, user_id, session)
    service = WalksService(session)
    walk = await service.create_walk(body.model_dump(), user_id)
    return await service.walk_out(walk)


@router.get("/kpis/", response_model=WalkKpiOut)
async def walk_kpis(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(...),
    weeks: int = Query(8, ge=1, le=52),
    _: None = _READ,
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return await WalksService(session).kpis(project_id, weeks=weeks)


@router.get("/{walk_id}/", response_model=WalkOut)
async def get_walk(walk_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, _: None = _READ) -> dict[str, Any]:
    service = WalksService(session)
    return await service.walk_out(await _walk(walk_id, user_id, service))


@router.patch("/{walk_id}/", response_model=WalkOut)
async def patch_walk(
    walk_id: uuid.UUID, body: WalkPatch, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    await service.update_walk(walk, body.model_dump(exclude_unset=True), user_id)
    return await service.walk_out(walk)


@router.delete("/{walk_id}/", status_code=status.HTTP_204_NO_CONTENT)
async def delete_walk(
    walk_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = Depends(RequirePermission("photos.walks.delete")),
) -> None:
    service = WalksService(session)
    await service.delete_walk(await _walk(walk_id, user_id, service))


@router.post("/{walk_id}/complete/", response_model=WalkOut)
async def complete_walk(
    walk_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    await service.complete(walk, user_id)
    return await service.walk_out(walk)


@router.post("/{walk_id}/repeat/", response_model=WalkOut, status_code=status.HTTP_201_CREATED)
async def repeat_walk(
    walk_id: uuid.UUID, body: RepeatIn, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    new = await service.repeat(walk, body.walk_date, body.title, user_id)
    return await service.walk_out(new)


@router.post("/{walk_id}/links/")
async def feed_walk(
    walk_id: uuid.UUID,
    body: FeedIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = Depends(RequirePermission("photos.edit")),
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    return {"linked": await service.feed(walk, body.target_kind, body.target_id, user_id)}


@router.get("/{walk_id}/validation/")
async def walk_validation(
    walk_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, _: None = _READ
) -> dict[str, Any]:
    service = WalksService(session)
    return await service.validate(await _walk(walk_id, user_id, service), locale=get_locale())


# ── Points ──────────────────────────────────────────────────────────────


@router.post("/{walk_id}/points/", response_model=WalkPointOut, status_code=status.HTTP_201_CREATED)
async def add_point(
    walk_id: uuid.UUID, body: PointIn, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    point = await service.add_point(walk, body.model_dump(), user_id)
    return await service.point_out(point)


@router.post("/{walk_id}/points/reorder/", response_model=list[WalkPointOut])
async def reorder_points(
    walk_id: uuid.UUID, body: ReorderIn, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> list[dict[str, Any]]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    return await service.points_out(await service.reorder_points(walk, body.point_ids))


@router.patch("/{walk_id}/points/{point_id}/", response_model=WalkPointOut)
async def patch_point(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    body: PointPatch,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = _EDIT,
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    point = await service.get_point(walk, point_id)
    await service.update_point(walk, point, body.model_dump(exclude_unset=True), user_id)
    return await service.point_out(point)


@router.delete("/{walk_id}/points/{point_id}/", status_code=status.HTTP_204_NO_CONTENT)
async def delete_point(
    walk_id: uuid.UUID, point_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, _: None = _EDIT
) -> None:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    await service.delete_point(await service.get_point(walk, point_id))


@router.post("/{walk_id}/points/{point_id}/capture/", response_model=WalkPointOut)
async def capture_point(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    heading_deg: float | None = Form(default=None, ge=-360, le=360),
    device: str | None = Form(default=None),
    _: None = _EDIT,
    _upload: None = Depends(RequirePermission("photos.upload")),
) -> dict[str, Any]:
    """Upload the panorama taken at this point (phone camera or 360 camera export)."""
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    point = await service.get_point(walk, point_id)
    allowed, _retry = upload_limiter.is_allowed(str(user_id))
    if not allowed:
        raise _fail(status.HTTP_429_TOO_MANY_REQUESTS, "photos.errors.rate_limited")
    capture = None
    if device:
        try:
            raw = json.loads(device)
        except ValueError as exc:
            raise _fail(status.HTTP_422_UNPROCESSABLE_CONTENT, "photos.errors.bad_device") from exc
        if not isinstance(raw, dict):
            raise _fail(status.HTTP_422_UNPROCESSABLE_CONTENT, "photos.errors.bad_device")
        capture = parse_device_capture(
            lat=raw.get("lat"),
            lon=raw.get("lon"),
            accuracy_m=raw.get("accuracy_m"),
            altitude_m=raw.get("altitude_m"),
            captured_at=raw.get("captured_at"),
            heading_deg=raw.get("heading_deg"),
            pitch_deg=raw.get("pitch_deg"),
            roll_deg=raw.get("roll_deg"),
        )
    await service.capture(walk, point, file, user_id=user_id, device=capture, heading_deg=heading_deg)
    return await service.point_out(point)


@router.get("/{walk_id}/points/{point_id}/history/", response_model=PointHistoryResponse)
async def point_history(
    walk_id: uuid.UUID, point_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, _: None = _READ
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    return await service.point_history(walk, await service.get_point(walk, point_id))


async def _issue(
    kind: str, walk_id: uuid.UUID, point_id: uuid.UUID, body: WalkIssueIn, session: Any, user_id: str
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    point = await service.get_point(walk, point_id)
    created = await service.raise_issue(kind, walk, point, body.model_dump(), user_id)
    return {**created, "point": await service.point_out(point)}


@router.post("/{walk_id}/points/{point_id}/issues/punch/", response_model=WalkIssueOut, status_code=201)
async def raise_punch(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    body: WalkIssueIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = _EDIT,
    _create: None = Depends(RequirePermission("punchlist.create")),
) -> dict[str, Any]:
    return await _issue("punch", walk_id, point_id, body, session, user_id)


@router.post("/{walk_id}/points/{point_id}/issues/ncr/", response_model=WalkIssueOut, status_code=201)
async def raise_ncr(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    body: WalkIssueIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = _EDIT,
    _create: None = Depends(RequirePermission("ncr.create")),
) -> dict[str, Any]:
    return await _issue("ncr", walk_id, point_id, body, session, user_id)


@router.post("/{walk_id}/points/{point_id}/issues/rfi/", response_model=WalkIssueOut, status_code=201)
async def raise_rfi(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    body: WalkIssueIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = _EDIT,
    _create: None = Depends(RequirePermission("rfi.create")),
) -> dict[str, Any]:
    return await _issue("rfi", walk_id, point_id, body, session, user_id)


@router.post("/{walk_id}/points/{point_id}/pin/", response_model=PinOut, status_code=201)
async def pin_point(
    walk_id: uuid.UUID,
    point_id: uuid.UUID,
    body: WalkPinIn,
    session: SessionDep,
    user_id: CurrentUserId,
    _: None = _EDIT,
) -> dict[str, Any]:
    service = WalksService(session)
    walk = await _walk(walk_id, user_id, service)
    pin = await service.pin(walk, await service.get_point(walk, point_id), body.model_dump(), user_id)
    return {
        "id": pin.id,
        "document_id": pin.document_id,
        "page": pin.page,
        "x": pin.x,
        "y": pin.y,
        "note": pin.note,
        "photo_ref": pin.photo_ref,
    }
