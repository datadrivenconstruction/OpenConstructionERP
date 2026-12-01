# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site walks: dated routes of 360 capture points on a sheet or plan level.

A walk belongs to a route (``route_key``); repeating it copies the stations so
the same place can be compared across dates. Capturing a point uploads the
panorama through the photo archive, so detection, caps, GPS privacy and the
preview all apply. Issues raised from a point are created by the punch list,
NCR or RFI module with the photo linked and the view direction stored, and
plan room pins carry the heading in their metadata.

Published events (after commit, ``source_module="oe_photos"``):
    photos.site_walk.created | photos.site_walk.completed | photos.site_walk.deleted
    photos.site_walk.point_captured | photos.site_walk.issue_raised
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.i18n import t
from app.core.photo_evidence import DeviceCapture
from app.modules.documents.models import ProjectPhoto
from app.modules.photos.models import PhotoSiteWalk, PhotoSiteWalkPoint
from app.modules.photos.service import SOURCE, PhotosService, photo_out
from app.modules.photos.walk_logic import (
    ISSUE_LINK_KIND,
    MAX_POINTS_PER_WALK,
    clean_station,
    history,
    neighbours,
    next_station,
    normalise_heading,
    reorder,
    view_bearing,
    walks_per_week,
)
from app.modules.photos.walks_repository import WalksRepository

logger = logging.getLogger(__name__)

_POINT_FIELDS = ("x", "y", "heading_deg", "captured_at", "note", "zone", "wbs_ref", "bim_storey")


def _err(code: int, key: str, **kwargs: Any) -> HTTPException:
    return HTTPException(status_code=code, detail=t(key, None, **kwargs))


def _publish(session: AsyncSession, name: str, data: dict[str, Any]) -> None:
    publish_after_commit(session, name, data, source_module=SOURCE)


class WalksService:
    """Business logic of site walks. Callers verify project access first."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = WalksRepository(session)
        self.photos = PhotosService(session)

    # ── Lookups ─────────────────────────────────────────────────────────

    async def get_walk(self, walk_id: uuid.UUID) -> PhotoSiteWalk:
        walk = await self.repo.get_walk(walk_id)
        if walk is None:
            raise _err(status.HTTP_404_NOT_FOUND, "photos.errors.walk_not_found")
        return walk

    async def get_point(self, walk: PhotoSiteWalk, point_id: uuid.UUID) -> PhotoSiteWalkPoint:
        point = await self.repo.get_point(point_id)
        if point is None or point.walk_id != walk.id:
            raise _err(status.HTTP_404_NOT_FOUND, "photos.errors.walk_point_not_found")
        return point

    async def _check_document(self, project_id: uuid.UUID, document_id: str | None) -> str | None:
        if not document_id:
            return None
        from app.modules.documents.models import Document

        try:
            doc = await self.session.get(Document, uuid.UUID(str(document_id)))
        except (ValueError, TypeError):
            doc = None
        if doc is None or doc.project_id != project_id:
            raise _err(status.HTTP_404_NOT_FOUND, "photos.errors.document_not_found")
        return str(doc.id)

    async def _check_photo(self, project_id: uuid.UUID, photo_id: uuid.UUID | None) -> ProjectPhoto | None:
        if photo_id is None:
            return None
        photo = await self.photos.repo.get_photo(photo_id)
        if photo is None or photo.project_id != project_id:
            raise _err(status.HTTP_404_NOT_FOUND, "photos.errors.not_found")
        return photo

    # ── Output ──────────────────────────────────────────────────────────

    async def _photo_map(self, points: list[PhotoSiteWalkPoint]) -> dict[uuid.UUID, dict[str, Any]]:
        ids = [p.photo_id for p in points if p.photo_id is not None]
        if not ids:
            return {}
        rows = (await self.session.execute(select(ProjectPhoto).where(ProjectPhoto.id.in_(ids)))).scalars().all()
        return {row.id: photo_out(row) for row in rows}

    @staticmethod
    def _point_dict(
        point: PhotoSiteWalkPoint, photo: dict[str, Any] | None, hotspots: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        return {
            "id": point.id,
            "walk_id": point.walk_id,
            "seq": point.seq,
            "station": point.station,
            "x": point.x,
            "y": point.y,
            "heading_deg": point.heading_deg,
            "captured_at": point.captured_at,
            "photo_id": point.photo_id,
            "photo": photo,
            "note": point.note,
            "zone": point.zone,
            "wbs_ref": point.wbs_ref,
            "bim_storey": point.bim_storey,
            "plan_pin_id": point.plan_pin_id,
            "issues": list(point.issues or []),
            "hotspots": hotspots or [],
        }

    async def points_out(self, points: list[PhotoSiteWalkPoint]) -> list[dict[str, Any]]:
        photos = await self._photo_map(points)
        plain = [{"id": p.id, "station": p.station, "x": p.x, "y": p.y, "heading_deg": p.heading_deg} for p in points]
        return [
            self._point_dict(p, photos.get(p.photo_id) if p.photo_id else None, neighbours(plain, i))
            for i, p in enumerate(points)
        ]

    async def point_out(self, point: PhotoSiteWalkPoint) -> dict[str, Any]:
        walk_points = await self.repo.points(point.walk_id)
        for item in await self.points_out(walk_points):
            if item["id"] == point.id:
                return item
        return self._point_dict(point, None)

    @staticmethod
    def _walk_dict(walk: PhotoSiteWalk, stats: dict[str, int] | None, repeats: int) -> dict[str, Any]:
        stats = stats or {}
        return {
            "id": walk.id,
            "project_id": walk.project_id,
            "title": walk.title,
            "route_key": walk.route_key,
            "walk_date": walk.walk_date,
            "status": walk.status,
            "document_id": walk.document_id,
            "page": walk.page,
            "plan_level": walk.plan_level,
            "bim_storey": walk.bim_storey,
            "zone": walk.zone,
            "wbs_ref": walk.wbs_ref,
            "notes": walk.notes,
            "walked_by": walk.walked_by,
            "completed_at": walk.completed_at,
            "created_by": walk.created_by,
            "created_at": walk.created_at,
            "point_count": stats.get("points", 0),
            "captured_count": stats.get("captured", 0),
            "issue_count": stats.get("issues", 0),
            "repeat_count": repeats,
            "points": [],
        }

    async def walk_out(self, walk: PhotoSiteWalk, *, with_points: bool = True) -> dict[str, Any]:
        stats = await self.repo.point_stats([walk.id])
        sizes = await self.repo.route_sizes(walk.project_id, [walk.route_key])
        out = self._walk_dict(walk, stats.get(walk.id), sizes.get(walk.route_key, 1))
        if with_points:
            out["points"] = await self.points_out(await self.repo.points(walk.id))
        return out

    async def list_walks(self, project_id: uuid.UUID, **filters: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = await self.repo.list_walks(project_id, **filters)
        stats = await self.repo.point_stats([w.id for w in rows])
        sizes = await self.repo.route_sizes(project_id, sorted({w.route_key for w in rows}))
        return [self._walk_dict(w, stats.get(w.id), sizes.get(w.route_key, 1)) for w in rows], total

    # ── Walks ───────────────────────────────────────────────────────────

    async def create_walk(self, data: dict[str, Any], user_id: str) -> PhotoSiteWalk:
        project_id = data["project_id"]
        route_key = data.get("route_key")
        if route_key:
            known = await self.repo.route_sizes(project_id, [route_key])
            if not known:
                raise _err(status.HTTP_404_NOT_FOUND, "photos.errors.walk_route_not_found")
        walk = PhotoSiteWalk(
            project_id=project_id,
            title=data["title"].strip(),
            route_key=route_key or uuid.uuid4().hex,
            walk_date=data["walk_date"],
            status="planned",
            document_id=await self._check_document(project_id, data.get("document_id")),
            page=data.get("page") or 1,
            plan_level=data.get("plan_level"),
            bim_storey=data.get("bim_storey"),
            zone=data.get("zone"),
            wbs_ref=data.get("wbs_ref"),
            notes=data.get("notes"),
            created_by=user_id,
        )
        self.session.add(walk)
        await self.session.flush()
        _publish(
            self.session,
            "photos.site_walk.created",
            {
                "walk_id": str(walk.id),
                "project_id": str(project_id),
                "route_key": walk.route_key,
                "walk_date": walk.walk_date.isoformat(),
                "document_id": walk.document_id,
            },
        )
        return walk

    async def update_walk(self, walk: PhotoSiteWalk, changes: dict[str, Any], user_id: str) -> PhotoSiteWalk:
        if "document_id" in changes:
            changes["document_id"] = await self._check_document(walk.project_id, changes["document_id"])
        new_status = changes.pop("status", None)
        for key, value in changes.items():
            if key == "title" and value is not None:
                value = value.strip()
            setattr(walk, key, value)
        if new_status is not None and new_status != walk.status:
            if new_status == "completed":
                await self.complete(walk, user_id)
            else:
                walk.status = new_status
                walk.completed_at = None
        await self.session.flush()
        return walk

    async def complete(self, walk: PhotoSiteWalk, user_id: str) -> PhotoSiteWalk:
        if walk.status != "completed":
            walk.status = "completed"
            walk.completed_at = datetime.now(UTC)
            walk.walked_by = walk.walked_by or user_id
            await self.session.flush()
            stats = (await self.repo.point_stats([walk.id])).get(walk.id, {})
            _publish(
                self.session,
                "photos.site_walk.completed",
                {
                    "walk_id": str(walk.id),
                    "project_id": str(walk.project_id),
                    "route_key": walk.route_key,
                    "walk_date": walk.walk_date.isoformat(),
                    "points": stats.get("points", 0),
                    "captured": stats.get("captured", 0),
                },
            )
        return walk

    async def delete_walk(self, walk: PhotoSiteWalk) -> None:
        project_id, walk_id = walk.project_id, walk.id
        await self.session.delete(walk)
        await self.session.flush()
        _publish(self.session, "photos.site_walk.deleted", {"walk_id": str(walk_id), "project_id": str(project_id)})

    async def repeat(self, walk: PhotoSiteWalk, walk_date: date, title: str | None, user_id: str) -> PhotoSiteWalk:
        """A new dated walk of the same route: same sheet, same stations, nothing captured yet."""
        new = await self.create_walk(
            {
                "project_id": walk.project_id,
                "title": title or walk.title,
                "walk_date": walk_date,
                "route_key": walk.route_key,
                "document_id": walk.document_id,
                "page": walk.page,
                "plan_level": walk.plan_level,
                "bim_storey": walk.bim_storey,
                "zone": walk.zone,
                "wbs_ref": walk.wbs_ref,
            },
            user_id,
        )
        for point in await self.repo.points(walk.id):
            self.session.add(
                PhotoSiteWalkPoint(
                    walk_id=new.id,
                    project_id=new.project_id,
                    seq=point.seq,
                    station=point.station,
                    x=point.x,
                    y=point.y,
                    heading_deg=point.heading_deg,
                    zone=point.zone,
                    wbs_ref=point.wbs_ref,
                    bim_storey=point.bim_storey,
                    created_by=user_id,
                )
            )
        await self.session.flush()
        return new

    # ── Points ──────────────────────────────────────────────────────────

    async def add_point(self, walk: PhotoSiteWalk, data: dict[str, Any], user_id: str) -> PhotoSiteWalkPoint:
        existing = await self.repo.points(walk.id)
        if len(existing) >= MAX_POINTS_PER_WALK:
            raise _err(status.HTTP_409_CONFLICT, "photos.errors.walk_too_many_points", max=MAX_POINTS_PER_WALK)
        codes = {p.station for p in existing}
        station = clean_station(data.get("station")) or next_station(codes)
        if station in codes:
            raise _err(status.HTTP_409_CONFLICT, "photos.errors.walk_station_taken", station=station)
        photo = await self._check_photo(walk.project_id, data.get("photo_id"))
        point = PhotoSiteWalkPoint(
            walk_id=walk.id,
            project_id=walk.project_id,
            seq=max((p.seq for p in existing), default=0) + 1,
            station=station,
            x=float(data["x"]),
            y=float(data["y"]),
            heading_deg=normalise_heading(data.get("heading_deg")),
            captured_at=data.get("captured_at") or (photo.taken_at if photo is not None else None),
            photo_id=photo.id if photo is not None else None,
            note=data.get("note"),
            zone=data.get("zone") or walk.zone,
            wbs_ref=data.get("wbs_ref") or walk.wbs_ref,
            bim_storey=data.get("bim_storey") or walk.bim_storey,
            created_by=user_id,
        )
        self.session.add(point)
        await self.session.flush()
        if photo is not None:
            await self._captured(walk, point, photo, user_id)
        return point

    async def update_point(
        self, walk: PhotoSiteWalk, point: PhotoSiteWalkPoint, changes: dict[str, Any], user_id: str
    ) -> PhotoSiteWalkPoint:
        if "station" in changes:
            station = clean_station(changes.pop("station"))
            if station and station != point.station:
                taken = {p.station for p in await self.repo.points(walk.id) if p.id != point.id}
                if station in taken:
                    raise _err(status.HTTP_409_CONFLICT, "photos.errors.walk_station_taken", station=station)
                point.station = station
        new_photo = None
        if "photo_id" in changes:
            new_photo = await self._check_photo(walk.project_id, changes.pop("photo_id"))
            point.photo_id = new_photo.id if new_photo is not None else None
        for key in _POINT_FIELDS:
            if key in changes:
                value = changes[key]
                if key == "heading_deg":
                    value = normalise_heading(value)
                if key in ("x", "y") and value is None:
                    continue
                setattr(point, key, value)
        await self.session.flush()
        if new_photo is not None:
            if point.captured_at is None:
                point.captured_at = new_photo.taken_at
            await self._captured(walk, point, new_photo, user_id)
        return point

    async def delete_point(self, point: PhotoSiteWalkPoint) -> None:
        await self.session.delete(point)
        await self.session.flush()

    async def reorder_points(self, walk: PhotoSiteWalk, point_ids: list[uuid.UUID]) -> list[PhotoSiteWalkPoint]:
        points = await self.repo.points(walk.id)
        by_id = {str(p.id): p for p in points}
        order = reorder(list(by_id), [str(x) for x in point_ids])
        if order is None:
            raise _err(status.HTTP_422_UNPROCESSABLE_CONTENT, "photos.errors.walk_reorder_mismatch")
        for seq, pid in enumerate(order, start=1):
            by_id[pid].seq = seq
        await self.session.flush()
        return [by_id[pid] for pid in order]

    async def capture(
        self,
        walk: PhotoSiteWalk,
        point: PhotoSiteWalkPoint,
        upload: UploadFile,
        *,
        user_id: str,
        device: DeviceCapture | None,
        heading_deg: float | None,
    ) -> PhotoSiteWalkPoint:
        """Upload the panorama of a point through the photo archive and attach it."""
        result = await self.photos.ingest_upload(
            walk.project_id,
            [upload],
            user_id=user_id,
            device=device,
            category="site",
            caption=f"{walk.title} · {point.station}",
            tags=["site-walk"],
        )
        if not result["items"]:
            detail = result["errors"][0]["detail"] if result["errors"] else ""
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)
        photo = await self.photos.get_photo(result["items"][0]["id"])
        point.photo_id = photo.id
        point.captured_at = photo.taken_at or datetime.now(UTC)
        heading = heading_deg if heading_deg is not None else (device.heading_deg if device is not None else None)
        if heading is not None:
            point.heading_deg = normalise_heading(heading)
        await self.session.flush()
        await self._captured(walk, point, photo, user_id)
        return point

    async def _captured(
        self, walk: PhotoSiteWalk, point: PhotoSiteWalkPoint, photo: ProjectPhoto, user_id: str
    ) -> None:
        if walk.status == "planned":
            walk.status = "in_progress"
            walk.walked_by = walk.walked_by or user_id
        if point.zone and not photo.zone:
            photo.zone = point.zone
        await self.session.flush()
        _publish(
            self.session,
            "photos.site_walk.point_captured",
            {
                "walk_id": str(walk.id),
                "point_id": str(point.id),
                "project_id": str(walk.project_id),
                "station": point.station,
                "photo_id": str(photo.id),
                "is_panorama": bool(photo.is_panorama),
            },
        )

    async def point_history(self, walk: PhotoSiteWalk, point: PhotoSiteWalkPoint) -> dict[str, Any]:
        rows = history(await self.repo.station_history(walk.project_id, walk.route_key, point.station))
        points = [r["point"] for r in rows]
        photos = await self._photo_map(points)
        return {
            "station": point.station,
            "route_key": walk.route_key,
            "items": [
                {
                    "walk_id": r["walk_id"],
                    "walk_title": r["walk_title"],
                    "walk_date": r["walk_date"],
                    "point": self._point_dict(
                        r["point"], photos.get(r["point"].photo_id) if r["point"].photo_id else None
                    ),
                }
                for r in rows
            ],
        }

    # ── Issues, pins and evidence ──────────────────────────────────────

    def _view(self, point: PhotoSiteWalkPoint, view: dict[str, Any]) -> dict[str, Any]:
        yaw = float(view.get("yaw_deg") or 0.0)
        return {
            "yaw_deg": round(yaw, 2),
            "pitch_deg": round(float(view.get("pitch_deg") or 0.0), 2),
            "fov_deg": view.get("fov_deg"),
            "heading_deg": point.heading_deg,
            "bearing_deg": None if (b := view_bearing(point.heading_deg, yaw)) is None else round(b, 2),
        }

    async def raise_issue(
        self, kind: str, walk: PhotoSiteWalk, point: PhotoSiteWalkPoint, data: dict[str, Any], user_id: str
    ) -> dict[str, Any]:
        """Create a punch item, NCR or RFI at this point, with the photo and view direction attached."""
        view = self._view(point, data.get("view") or {})
        origin = {
            "walk_id": str(walk.id),
            "point_id": str(point.id),
            "station": point.station,
            "photo_id": str(point.photo_id) if point.photo_id else None,
            **view,
        }
        description = data.get("description") or ""
        try:
            issue_id = await self._create_issue(kind, walk, point, data, description, origin, user_id)
        except ImportError as exc:
            raise _err(status.HTTP_409_CONFLICT, "photos.errors.issue_module_unavailable") from exc
        if point.photo_id is not None:
            photo = await self.photos.get_photo(point.photo_id)
            await self.photos._link(photo, ISSUE_LINK_KIND[kind], issue_id, user_id)
        if kind != "punch" and walk.document_id:
            # A punch item is drawn on the sheet by the plan room already; NCR and RFI get a pin.
            pin = await self._plan_pin(walk, point, f"{kind.upper()}: {data['title']}", view, extra={kind: issue_id})
            if pin is not None and not point.plan_pin_id:
                point.plan_pin_id = str(pin.id)
        entry = {
            "kind": kind,
            "id": issue_id,
            **view,
            "created_by": user_id,
            "created_at": datetime.now(UTC).isoformat(),
        }
        point.issues = [*list(point.issues or []), entry]
        await self.session.flush()
        _publish(
            self.session,
            "photos.site_walk.issue_raised",
            {
                "walk_id": str(walk.id),
                "point_id": str(point.id),
                "project_id": str(walk.project_id),
                "kind": kind,
                "issue_id": issue_id,
                "photo_id": origin["photo_id"],
                "bearing_deg": view["bearing_deg"],
            },
        )
        return {"kind": kind, "id": issue_id}

    async def _create_issue(
        self,
        kind: str,
        walk: PhotoSiteWalk,
        point: PhotoSiteWalkPoint,
        data: dict[str, Any],
        description: str,
        origin: dict[str, Any],
        user_id: str,
    ) -> str:
        meta = {"site_walk": origin}
        where = f"{walk.title} · {point.station}"
        if kind == "punch":
            from app.modules.punchlist.schemas import PunchItemCreate
            from app.modules.punchlist.service import PunchListService

            on_sheet = walk.document_id is not None
            item = await PunchListService(self.session).create_item(
                PunchItemCreate(
                    project_id=walk.project_id,
                    title=data["title"],
                    description=description,
                    document_id=walk.document_id,
                    page=walk.page if on_sheet else None,
                    location_x=min(1.0, max(0.0, point.x)) if on_sheet else None,
                    location_y=min(1.0, max(0.0, point.y)) if on_sheet else None,
                    priority=data.get("priority") or "medium",
                    area=point.zone or walk.zone or walk.plan_level,
                    metadata=meta,
                ),
                user_id,
            )
            if point.photo_id is not None:
                # The gallery URL is recognised by the photo indexer as this same photo, never a copy.
                item.photos = [*list(item.photos or []), f"/api/v1/documents/photos/{point.photo_id}/file/"]
                await self.session.flush()
            return str(item.id)
        if kind == "ncr":
            from app.modules.ncr.schemas import NCRCreate
            from app.modules.ncr.service import NCRService

            ncr = await NCRService(self.session).create_ncr(
                NCRCreate(
                    project_id=walk.project_id,
                    title=data["title"],
                    description=description or data["title"],
                    ncr_type=data.get("ncr_type") or "workmanship",
                    severity=data.get("severity") or "minor",
                    location_description=where,
                    metadata=meta,
                ),
                user_id,
            )
            return str(ncr.id)
        from app.modules.rfi.schemas import RFICreate
        from app.modules.rfi.service import RFIService

        priority = {"medium": "normal"}.get(data.get("priority") or "medium", data.get("priority"))
        rfi = await RFIService(self.session).create_rfi(
            RFICreate(
                project_id=walk.project_id,
                subject=data["title"],
                question=description or data["title"],
                linked_drawing_ids=[walk.document_id] if walk.document_id else [],
                priority=priority,
                metadata=meta,
            ),
            user_id,
        )
        return str(rfi.id)

    async def _plan_pin(
        self,
        walk: PhotoSiteWalk,
        point: PhotoSiteWalkPoint,
        note: str | None,
        view: dict[str, Any],
        *,
        extra: dict[str, Any] | None = None,
    ) -> Any | None:
        if not walk.document_id:
            return None
        try:
            from app.modules.plan_room.schemas import PlanPinCreate
            from app.modules.plan_room.service import PlanRoomService
        except ImportError:
            return None
        return await PlanRoomService(self.session).create_pin(
            project_id=walk.project_id,
            document_id=walk.document_id,
            page=walk.page,
            data=PlanPinCreate(
                page=walk.page,
                x=min(1.0, max(0.0, point.x)),
                y=min(1.0, max(0.0, point.y)),
                note=note,
                photo_ref=f"photo:{point.photo_id}" if point.photo_id else None,
                metadata={
                    "site_walk_id": str(walk.id),
                    "site_walk_point_id": str(point.id),
                    "station": point.station,
                    **view,
                    **(extra or {}),
                },
            ),
            user_id=None,
        )

    async def pin(self, walk: PhotoSiteWalk, point: PhotoSiteWalkPoint, data: dict[str, Any], user_id: str) -> Any:
        """Drop a plan room pin for this point, carrying the photo and the view heading."""
        if not walk.document_id:
            raise _err(status.HTTP_409_CONFLICT, "photos.errors.walk_without_sheet")
        try:
            import app.modules.plan_room.service  # noqa: F401
        except ImportError as exc:
            raise _err(status.HTTP_409_CONFLICT, "photos.errors.plan_room_unavailable") from exc
        view = self._view(point, data.get("view") or {})
        pin = await self._plan_pin(walk, point, data.get("note") or f"{walk.title} · {point.station}", view)
        pin.created_by = user_id
        point.plan_pin_id = str(pin.id)
        await self.session.flush()
        return pin

    async def feed(self, walk: PhotoSiteWalk, kind: str, target_id: str, user_id: str) -> int:
        """Link every captured photo of the walk to a diary, progress entry or similar record."""
        await self.photos._check_target(walk.project_id, kind, target_id)
        linked = 0
        for point in await self.repo.points(walk.id):
            if point.photo_id is None:
                continue
            photo = await self.photos.repo.get_photo(point.photo_id)
            if photo is None:
                continue
            await self.photos._link(photo, kind, target_id, user_id)
            linked += 1
        return linked

    # ── Validation and KPIs ────────────────────────────────────────────

    async def snapshot(self, walk: PhotoSiteWalk) -> dict[str, Any]:
        points = await self.repo.points(walk.id)
        ids = [p.photo_id for p in points if p.photo_id is not None]
        photos: dict[uuid.UUID, ProjectPhoto] = {}
        if ids:
            rows = (await self.session.execute(select(ProjectPhoto).where(ProjectPhoto.id.in_(ids)))).scalars().all()
            photos = {r.id: r for r in rows}
        return {
            "walk": {
                "id": str(walk.id),
                "status": walk.status,
                "document_id": walk.document_id,
                "plan_level": walk.plan_level,
            },
            "points": [
                {
                    "id": str(p.id),
                    "station": p.station,
                    "x": p.x,
                    "y": p.y,
                    "heading_deg": p.heading_deg,
                    "photo": None
                    if p.photo_id is None or p.photo_id not in photos
                    else {
                        "id": str(p.photo_id),
                        "is_panorama": bool(photos[p.photo_id].is_panorama),
                        "width": photos[p.photo_id].width,
                        "height": photos[p.photo_id].height,
                    },
                }
                for p in points
            ],
        }

    async def validate(self, walk: PhotoSiteWalk, locale: str | None = None) -> dict[str, Any]:
        from app.modules.photos.walks_validators import evaluate_walk

        return await evaluate_walk(await self.snapshot(walk), target_id=str(walk.id), locale=locale)

    async def kpis(self, project_id: uuid.UUID, *, weeks: int = 8, today: date | None = None) -> dict[str, Any]:
        end = today or datetime.now(UTC).date()
        start = end - timedelta(days=weeks * 7 - 1)
        dates = await self.repo.walk_dates({project_id}, start, end)
        per_week = walks_per_week(dates, start, end)
        rows = await self.repo.walk_point_rows({project_id}, start, end)
        return {
            "walks_per_week": per_week["average"],
            "walks_in_period": per_week["count"],
            "weeks": per_week["weeks"],
            "by_week": per_week["by_week"],
            "issues_raised": sum(len(issues) for _pid, issues in rows),
            "points_captured": sum(1 for pid, _issues in rows if pid is not None),
        }
