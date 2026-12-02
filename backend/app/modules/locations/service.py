# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations service: the shared site > building > level > zone tree.

Other modules point at a location through a nullable ``location_id`` and use
:func:`resolve_location` / :func:`ensure_location_in_project` from here. Model
elements map to locations by storey name, a saved element group or an explicit
element set (:meth:`LocationService.element_location_map`). Takt zones and model
storeys can be imported; an imported takt zone keeps its ``takt_location_id`` and
the takt table is never written.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.locations.geometry import point_in_polygon, polygon_area
from app.modules.locations.models import KIND_RANK, LocationSettings, ProjectLocation
from app.modules.locations.presets import get_preset, level_code, load_presets
from app.modules.locations.repository import LocationRepository
from app.modules.locations.schemas import (
    ImportStoreysRequest,
    ImportTaktRequest,
    LocationCreate,
    LocationSettingsUpdate,
    LocationUpdate,
)

logger = logging.getLogger(__name__)

SOURCE_MODULE = "locations"


def location_paths(locations: list[ProjectLocation]) -> dict[uuid.UUID, str]:
    """``{id: "SITE / B1 / L02 / Z1"}`` built from codes; a broken parent chain stops at the break."""
    by_id = {loc.id: loc for loc in locations}
    out: dict[uuid.UUID, str] = {}
    for loc in locations:
        parts: list[str] = []
        seen: set[uuid.UUID] = set()
        cur: ProjectLocation | None = loc
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            parts.append(cur.code)
            cur = by_id.get(cur.parent_id) if cur.parent_id else None
        out[loc.id] = " / ".join(reversed(parts))
    return out


def descendants(locations: list[ProjectLocation], root_id: uuid.UUID) -> list[uuid.UUID]:
    """``root_id`` and every location below it."""
    children: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for loc in locations:
        children.setdefault(loc.parent_id, []).append(loc.id)
    out, stack = [], [root_id]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.append(cur)
        stack.extend(children.get(cur, []))
    return out


async def resolve_location(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    location_id: uuid.UUID | None = None,
    code: str | None = None,
    text: str | None = None,
    storey: str | None = None,
) -> ProjectLocation | None:
    """Find the project location a caller means, or ``None``.

    Tried in order: the id (only if it belongs to the project), the exact code, a code or name equal to
    ``text`` ignoring case, then the deepest location mapped to ``storey``. Free-text location fields on
    older records can be turned into a ``location_id`` with this.
    """
    repo = LocationRepository(session)
    if location_id is not None:
        loc = await repo.get(location_id)
        return loc if loc is not None and loc.project_id == project_id else None
    if code:
        loc = await repo.by_code(project_id, code.strip())
        if loc is not None:
            return loc
    locations = await repo.list_for_project(project_id) if (text or storey) else []
    if text:
        needle = text.strip().lower()
        for loc in locations:
            if needle in (loc.code.lower(), loc.name.lower()):
                return loc
    if storey:
        needle = storey.strip().lower()
        hits = [loc for loc in locations if (loc.bim_storey or "").strip().lower() == needle]
        if hits:
            return max(hits, key=lambda loc: KIND_RANK.get(loc.kind, 0))
    return None


def locations_at_point(
    locations: list[ProjectLocation], document_id: str, page: int, x: float, y: float
) -> list[ProjectLocation]:
    """Locations whose outline on the sheet contains the point, deepest first.

    Depth is the position in the parent chain; equal depth goes to the smaller outline, then the code.
    """
    by_id = {loc.id: loc for loc in locations}

    def depth(loc: ProjectLocation) -> int:
        n, seen, cur = 0, {loc.id}, loc
        while cur.parent_id in by_id and cur.parent_id not in seen:
            cur = by_id[cur.parent_id]
            seen.add(cur.id)
            n += 1
        return n

    hits = [
        loc
        for loc in locations
        if loc.polygon
        and loc.sheet_document_id == document_id
        and (loc.sheet_page or 1) == page
        and point_in_polygon(x, y, loc.polygon)
    ]
    return sorted(hits, key=lambda loc: (-depth(loc), polygon_area(loc.polygon or []), loc.code))


async def location_id_at_point(
    session: AsyncSession,
    project_id: uuid.UUID,
    document_id: str | None,
    page: int | None,
    x: float | None,
    y: float | None,
) -> uuid.UUID | None:
    """Deepest location under a sheet pin, or ``None`` when the pin is incomplete or hits nothing."""
    if not document_id or x is None or y is None:
        return None
    hits = locations_at_point(
        await LocationRepository(session).list_for_project(project_id), document_id, page or 1, x, y
    )
    return hits[0].id if hits else None


async def ensure_location_in_project(
    session: AsyncSession, project_id: uuid.UUID, location_id: uuid.UUID | None
) -> None:
    """Raise 422 when ``location_id`` is set and is not a location of ``project_id``."""
    if location_id is None:
        return
    loc = await session.get(ProjectLocation, location_id)
    if loc is None or loc.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "location_not_in_project", "message": "The location does not belong to this project."},
        )


class LocationService:
    """Business logic for project locations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = LocationRepository(session)

    # ── Read ────────────────────────────────────────────────────────────

    async def list_locations(self, project_id: uuid.UUID) -> tuple[list[ProjectLocation], dict[uuid.UUID, str]]:
        locations = await self.repo.list_for_project(project_id)
        return locations, location_paths(locations)

    async def get(self, location_id: uuid.UUID) -> ProjectLocation:
        loc = await self.repo.get(location_id)
        if loc is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Location not found")
        return loc

    # ── Write ───────────────────────────────────────────────────────────

    async def _gate(self, project_id: uuid.UUID, payload: dict[str, Any], target_id: str) -> list[dict[str, Any]]:
        from app.core.validation.control_rules import gate  # noqa: PLC0415
        from app.modules.locations.validators import LOCATIONS_RULE_SET  # noqa: PLC0415

        return await gate(
            LOCATIONS_RULE_SET,
            {"location": payload},
            target_type="location",
            target_id=target_id,
            project_id=project_id,
        )

    async def _parent_kind(self, project_id: uuid.UUID, parent_id: uuid.UUID | None) -> str | None:
        if parent_id is None:
            return None
        parent = await self.repo.get(parent_id)
        if parent is None or parent.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "parent_not_in_project", "message": "The parent location is not in this project."},
            )
        return parent.kind

    async def create(self, data: LocationCreate) -> ProjectLocation:
        parent_kind = await self._parent_kind(data.project_id, data.parent_id)
        duplicate = await self.repo.by_code(data.project_id, data.code)
        await self._gate(
            data.project_id,
            {
                "code": data.code,
                "kind": data.kind,
                "parent_kind": parent_kind,
                "polygon": data.polygon,
                "duplicate_code": duplicate is not None,
            },
            target_id=data.code,
        )
        loc = ProjectLocation(
            project_id=data.project_id,
            parent_id=data.parent_id,
            kind=data.kind,
            code=data.code,
            name=data.name,
            description=data.description,
            sort_order=data.sort_order,
            sheet_document_id=data.sheet_document_id,
            sheet_page=data.sheet_page,
            polygon=data.polygon,
            bim_storey=data.bim_storey,
            bim_group_id=data.bim_group_id,
            bim_element_ids=list(data.bim_element_ids),
            area_sqm=data.area_sqm,
            metadata_=data.metadata,
        )
        await self.repo.add(loc)
        publish_after_commit(
            self.session,
            "locations.location.created",
            {"project_id": str(loc.project_id), "location_id": str(loc.id), "code": loc.code, "kind": loc.kind},
            source_module=SOURCE_MODULE,
        )
        return loc

    async def update(self, location_id: uuid.UUID, data: LocationUpdate) -> ProjectLocation:
        loc = await self.get(location_id)
        fields = data.model_dump(exclude_unset=True)
        if "metadata" in fields:
            fields["metadata_"] = fields.pop("metadata") or {}
        new_parent = fields.get("parent_id", loc.parent_id)
        if new_parent is not None and new_parent in descendants(
            await self.repo.list_for_project(loc.project_id), loc.id
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "location_cycle", "message": "A location cannot sit under itself."},
            )
        parent_kind = await self._parent_kind(loc.project_id, new_parent)
        code = fields.get("code", loc.code)
        duplicate = await self.repo.by_code(loc.project_id, code) if code != loc.code else None
        await self._gate(
            loc.project_id,
            {
                "code": code,
                "kind": fields.get("kind") or loc.kind,
                "parent_kind": parent_kind,
                "polygon": fields.get("polygon", loc.polygon),
                "duplicate_code": duplicate is not None,
            },
            target_id=str(loc.id),
        )
        for key, value in fields.items():
            if key == "kind" and value is None:
                continue
            setattr(loc, key, list(value) if key == "bim_element_ids" and value is not None else value)
        await self.session.flush()
        publish_after_commit(
            self.session,
            "locations.location.updated",
            {"project_id": str(loc.project_id), "location_id": str(loc.id), "fields": sorted(fields)},
            source_module=SOURCE_MODULE,
        )
        return loc

    async def delete(self, location_id: uuid.UUID) -> None:
        """Delete a location and its subtree; refused while any record still points into it.

        Refusing rather than clearing is deliberate: a zone progress reading whose location vanished would
        read as a project-level reading.
        """
        loc = await self.get(location_id)
        subtree = descendants(await self.repo.list_for_project(loc.project_id), loc.id)
        refs = await self.repo.reference_counts(subtree)
        if refs:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "location_in_use",
                    "message": "Records still point at this location or one below it.",
                    "params": refs,
                },
            )
        project_id = loc.project_id
        await self.repo.delete(loc)
        publish_after_commit(
            self.session,
            "locations.location.deleted",
            {"project_id": str(project_id), "location_id": str(location_id), "subtree": [str(i) for i in subtree]},
            source_module=SOURCE_MODULE,
        )

    # ── Imports ─────────────────────────────────────────────────────────

    def _unique_code(self, base: str, taken: set[str]) -> str:
        code, n = base[:64], 2
        while code in taken:
            suffix = f"-{n}"
            code = f"{base[: 64 - len(suffix)]}{suffix}"
            n += 1
        taken.add(code)
        return code

    async def import_bim_storeys(self, req: ImportStoreysRequest) -> tuple[list[ProjectLocation], int]:
        """One ``level`` per distinct storey of the model; storeys already mapped are skipped."""
        from app.modules.bim_hub.models import BIMElement, BIMModel  # noqa: PLC0415

        model = await self.session.get(BIMModel, req.model_id)
        if model is None or model.project_id != req.project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
        await self._parent_kind(req.project_id, req.parent_id)
        stmt = (
            select(BIMElement.storey)
            .where(BIMElement.model_id == req.model_id, BIMElement.storey.is_not(None))
            .distinct()
        )
        storeys = sorted({(row[0] or "").strip() for row in (await self.session.execute(stmt)).all()} - {""})
        existing_locs = await self.repo.list_for_project(req.project_id)
        mapped = {(loc.bim_storey or "").strip().lower() for loc in existing_locs if loc.bim_storey}
        taken = {loc.code for loc in existing_locs}
        preset = (await self.get_settings(req.project_id)).preset
        created: list[ProjectLocation] = []
        for order, storey in enumerate(storeys):
            if storey.lower() in mapped:
                continue
            loc = ProjectLocation(
                project_id=req.project_id,
                parent_id=req.parent_id,
                kind="level",
                code=self._unique_code(level_code(storey, preset), taken),
                name=storey[:255],
                sort_order=order,
                bim_storey=storey,
                metadata_={"imported_from": {"kind": "bim_storey", "model_id": str(req.model_id)}},
            )
            created.append(await self.repo.add(loc))
        if created:
            publish_after_commit(
                self.session,
                "locations.location.imported",
                {"project_id": str(req.project_id), "source": "bim_storeys", "count": len(created)},
                source_module=SOURCE_MODULE,
            )
        return created, len(storeys) - len(created)

    async def import_takt(self, req: ImportTaktRequest) -> tuple[list[ProjectLocation], int]:
        """One ``zone`` per takt location, linked by ``takt_location_id``; re-running adds only new ones."""
        from app.modules.schedule_advanced.models import Location as TaktLocation  # noqa: PLC0415
        from app.modules.schedule_advanced.models import MasterSchedule, TaktSchedule  # noqa: PLC0415

        takt = await self.session.get(TaktSchedule, req.takt_schedule_id)
        master = await self.session.get(MasterSchedule, takt.master_schedule_id) if takt is not None else None
        if master is None or master.project_id != req.project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Takt schedule not found")
        await self._parent_kind(req.project_id, req.parent_id)
        stmt = (
            select(TaktLocation)
            .where(TaktLocation.takt_schedule_id == req.takt_schedule_id)
            .order_by(TaktLocation.sequence_order)
        )
        takt_locations = list((await self.session.execute(stmt)).scalars().all())
        existing_locs = await self.repo.list_for_project(req.project_id)
        linked = {loc.takt_location_id for loc in existing_locs if loc.takt_location_id}
        taken = {loc.code for loc in existing_locs}
        created: list[ProjectLocation] = []
        for tl in takt_locations:
            if tl.id in linked:
                continue
            loc = ProjectLocation(
                project_id=req.project_id,
                parent_id=req.parent_id,
                kind="zone",
                code=self._unique_code(f"Z{tl.sequence_order:02d}", taken),
                name=tl.name[:255],
                description=tl.description or "",
                sort_order=tl.sequence_order,
                takt_location_id=tl.id,
                area_sqm=tl.work_area_sqm,
                metadata_={"imported_from": {"kind": "takt", "takt_schedule_id": str(req.takt_schedule_id)}},
            )
            created.append(await self.repo.add(loc))
        if created:
            publish_after_commit(
                self.session,
                "locations.location.imported",
                {"project_id": str(req.project_id), "source": "takt", "count": len(created)},
                source_module=SOURCE_MODULE,
            )
        return created, len(takt_locations) - len(created)

    # ── Element mapping ─────────────────────────────────────────────────

    async def element_location_map(
        self, project_id: uuid.UUID, model_id: uuid.UUID | None = None
    ) -> dict[str, list[uuid.UUID]]:
        """``{element_id: [location ids, deepest first]}`` for the project's model elements.

        An element belongs to a location when it is in the location's explicit element set, in its saved
        element group (the group's cached ``element_ids``), or on its storey. Elements matching nothing are
        absent.
        """
        from app.modules.bim_hub.models import BIMElement, BIMElementGroup, BIMModel  # noqa: PLC0415

        locations = await self.repo.list_for_project(project_id)
        if not locations:
            return {}
        by_storey: dict[str, list[ProjectLocation]] = {}
        explicit: dict[str, list[ProjectLocation]] = {}
        group_ids = {loc.bim_group_id for loc in locations if loc.bim_group_id}
        groups: dict[uuid.UUID, list[str]] = {}
        if group_ids:
            rows = await self.session.execute(
                select(BIMElementGroup.id, BIMElementGroup.element_ids).where(
                    BIMElementGroup.id.in_(group_ids), BIMElementGroup.project_id == project_id
                )
            )
            groups = {gid: [str(e) for e in (ids or [])] for gid, ids in rows.all()}
        for loc in locations:
            if loc.bim_storey:
                by_storey.setdefault(loc.bim_storey.strip().lower(), []).append(loc)
            members = [str(e) for e in (loc.bim_element_ids or [])]
            if loc.bim_group_id:
                members += groups.get(loc.bim_group_id, [])
            for eid in members:
                explicit.setdefault(eid, []).append(loc)
        stmt = select(BIMElement.id, BIMElement.storey).join(BIMModel, BIMModel.id == BIMElement.model_id)
        stmt = stmt.where(BIMModel.project_id == project_id)
        if model_id is not None:
            stmt = stmt.where(BIMElement.model_id == model_id)
        out: dict[str, list[uuid.UUID]] = {}
        for eid, storey in (await self.session.execute(stmt)).all():
            key = str(eid)
            hits = list(explicit.get(key, []))
            if storey:
                hits += by_storey.get(storey.strip().lower(), [])
            if hits:
                ranked = sorted({h.id: h for h in hits}.values(), key=lambda h: -KIND_RANK.get(h.kind, 0))
                out[key] = [h.id for h in ranked]
        return out

    # ── Settings ────────────────────────────────────────────────────────

    async def get_settings(self, project_id: uuid.UUID) -> LocationSettings:
        """The project's settings; an unsaved default (preset from the project's country) when none exist."""
        row = await self.repo.get_settings(project_id)
        if row is not None:
            return row
        preset = await self._country_preset(project_id)
        return LocationSettings(
            project_id=project_id,
            preset=preset,
            require_progress_evidence=bool(get_preset(preset).get("require_progress_evidence")),
            auto_writeback=False,
        )

    async def _country_preset(self, project_id: uuid.UUID) -> str:
        from app.modules.projects.models import Project  # noqa: PLC0415

        project = await self.session.get(Project, project_id)
        country = (getattr(project, "country_code", None) or "").upper()
        if country == "UK":
            country = "GB"
        return country if country in load_presets() else "iso19650"

    async def update_settings(self, project_id: uuid.UUID, data: LocationSettingsUpdate) -> LocationSettings:
        if data.preset is not None and data.preset not in load_presets():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "unknown_preset",
                    "message": "Unknown location preset.",
                    "params": {"preset": data.preset},
                },
            )
        row = await self.repo.get_settings(project_id)
        if row is None:
            row = await self.get_settings(project_id)
            self.session.add(row)
        for key, value in data.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(row, key, value)
        await self.session.flush()
        return row
