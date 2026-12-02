# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Progress by zone: readings per location x BOQ position / activity / work package.

Storage
───────
A zone reading is an ordinary :class:`ProgressEntry` with ``location_id`` set. A *stream* is one
(location, position, activity, work package) tuple, and as everywhere in this module the latest row
of a stream (highest ``seq``) is its reading.

Keeping legacy figures honest
─────────────────────────────
Position and project readers in the repository rank every row of a position by ``seq``. So after the
zone rows of a write, :meth:`ZoneProgressService.mark` appends one rollup row per touched position
(``location_id`` NULL, ``metadata.zone_rollup``) holding the position's percent across all zones it
spans. That row is the newest, so the S-curve, cumulative series, contracts bridge and 3D ``by_progress``
overlay read the rolled-up figure instead of one zone's. Zone rows with no position are skipped by the
project-level readers (``location_id IS NULL`` filter), so a zone at 100 % never becomes the project's
headline.

Element status
──────────────
Each model element takes the status of the readings that cover it, by tier: readings of its zones for
its linked positions, else zone-level readings of its zones, else plain position readings. Statuses are
``not_started``, ``in_progress``, ``done``, ``inspected`` (done and a passed inspection in its zone) and
``issues`` (an open NCR or punch item in its zone or on the element). :meth:`timeline` returns the same
resolution as dated series so a viewer can scrub through time without one request per tick, and
:meth:`writeback` stores the current status in the element's own metadata (never the source file), where
the element export reads it as ``OE_Progress.*`` columns.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.progress.models import ProgressEntry, ProgressPlan

logger = logging.getLogger(__name__)

STATUSES = ("not_started", "in_progress", "done", "inspected", "issues")
ZONE_RULE_IDS = ("progress.zone_not_backwards", "progress.zone_evidence_required")
_NCR_CLOSED = {"closed", "void"}
_PUNCH_CLOSED = {"resolved", "verified", "closed"}
# Metadata key on BIMElement that holds the written-back status (our data, not the source file).
WRITEBACK_KEY = "progress"

StreamKey = tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None, str | None]


def status_for(pct: float | None, *, issues: bool, inspected: bool) -> str | None:
    """Status of a percent; ``None`` when there is no reading at all and nothing open."""
    if issues:
        return "issues"
    if pct is None:
        return None
    if pct >= 100:
        return "inspected" if inspected else "done"
    if pct > 0:
        return "in_progress"
    return "not_started"


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@dataclass
class _Reading:
    seq: int
    at: datetime
    pct: float
    quantity: Decimal | None
    photos: int
    entry_id: uuid.UUID


@dataclass
class _Streams:
    """Every reading of a project, grouped by stream and ordered by seq."""

    by_key: dict[StreamKey, list[_Reading]] = field(default_factory=dict)

    def latest(self, key: StreamKey, as_of: datetime | None = None) -> _Reading | None:
        rows = self.by_key.get(key) or []
        best = None
        for r in rows:
            if as_of is not None and r.at > as_of:
                continue
            if best is None or r.seq > best.seq:
                best = r
        return best


@dataclass
class _Flags:
    """Open-issue intervals and passed-inspection times per location / element."""

    issues_by_location: dict[uuid.UUID, list[tuple[datetime, datetime | None]]] = field(default_factory=dict)
    issues_by_element: dict[str, list[tuple[datetime, datetime | None]]] = field(default_factory=dict)
    inspected_by_location: dict[uuid.UUID, datetime] = field(default_factory=dict)


def _open_at(intervals: list[tuple[datetime, datetime | None]], at: datetime | None) -> bool:
    for start, end in intervals:
        if at is None:
            if end is None:
                return True
        elif start <= at and (end is None or end > at):
            return True
    return False


class ZoneProgressService:
    """Zone progress: marking, aggregation, element status, timeline and writeback."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── Loading ─────────────────────────────────────────────────────────

    async def _streams(self, project_id: uuid.UUID) -> _Streams:
        stmt = select(
            ProgressEntry.id,
            ProgressEntry.seq,
            ProgressEntry.recorded_at,
            ProgressEntry.location_id,
            ProgressEntry.boq_position_id,
            ProgressEntry.activity_id,
            ProgressEntry.work_package,
            ProgressEntry.percent_complete,
            ProgressEntry.quantity_done,
            ProgressEntry.photos,
            ProgressEntry.metadata_,
        ).where(ProgressEntry.project_id == project_id)
        out = _Streams()
        for eid, seq, at, loc, pos, act, wp, pct, qty, photos, meta in (await self.session.execute(stmt)).all():
            if loc is None and pos is None:
                continue  # project-level readings are not part of any zone or element stream
            if loc is None and (meta or {}).get("zone_rollup"):
                key: StreamKey = (None, pos, None, None)
            else:
                key = (loc, pos, act, wp)
            out.by_key.setdefault(key, []).append(
                _Reading(int(seq), _aware(at), float(pct), qty, len(photos or []), eid)  # type: ignore[arg-type]
            )
        return out

    async def _locations(self, project_id: uuid.UUID) -> list[Any]:
        from app.modules.locations.repository import LocationRepository  # noqa: PLC0415

        return await LocationRepository(self.session).list_for_project(project_id)

    async def _settings(self, project_id: uuid.UUID) -> Any:
        from app.modules.locations.service import LocationService  # noqa: PLC0415

        return await LocationService(self.session).get_settings(project_id)

    async def _flags(self, project_id: uuid.UUID) -> _Flags:
        """Open NCR / punch intervals and passed inspections, keyed by location and by element."""
        from app.modules.inspections.models import QualityInspection  # noqa: PLC0415
        from app.modules.ncr.models import NCR  # noqa: PLC0415
        from app.modules.punchlist.models import PunchItem  # noqa: PLC0415

        flags = _Flags()
        rows = await self.session.execute(
            select(NCR.location_id, NCR.status, NCR.created_at, NCR.updated_at).where(
                NCR.project_id == project_id, NCR.location_id.is_not(None)
            )
        )
        for loc, st, created, updated in rows.all():
            end = _aware(updated) if st in _NCR_CLOSED else None
            flags.issues_by_location.setdefault(loc, []).append((_aware(created), end))  # type: ignore[arg-type]
        rows = await self.session.execute(
            select(
                PunchItem.location_id,
                PunchItem.asset_kind,
                PunchItem.asset_ref,
                PunchItem.status,
                PunchItem.created_at,
                PunchItem.updated_at,
            ).where(PunchItem.project_id == project_id)
        )
        for loc, asset_kind, asset_ref, st, created, updated in rows.all():
            interval = (_aware(created), _aware(updated) if st in _PUNCH_CLOSED else None)
            if loc is not None:
                flags.issues_by_location.setdefault(loc, []).append(interval)  # type: ignore[arg-type]
            if asset_kind == "bim_element" and asset_ref:
                flags.issues_by_element.setdefault(str(asset_ref), []).append(interval)  # type: ignore[arg-type]
        rows = await self.session.execute(
            select(QualityInspection.location_id, QualityInspection.updated_at).where(
                QualityInspection.project_id == project_id,
                QualityInspection.location_id.is_not(None),
                QualityInspection.status == "completed",
                QualityInspection.result == "pass",
            )
        )
        for loc, at in rows.all():
            at = _aware(at)
            prev = flags.inspected_by_location.get(loc)
            if prev is None or at < prev:  # type: ignore[operator]
                flags.inspected_by_location[loc] = at  # type: ignore[assignment]
        return flags

    # ── Mark ────────────────────────────────────────────────────────────

    async def _element_targets(
        self, project_id: uuid.UUID, element_ids: list[str], boq_position_id: uuid.UUID | None
    ) -> tuple[set[tuple[uuid.UUID, uuid.UUID | None]], int]:
        """(zone, position) pairs covered by the selected elements, and how many matched no zone."""
        from app.modules.bim_hub.models import BOQElementLink  # noqa: PLC0415
        from app.modules.locations.service import LocationService  # noqa: PLC0415

        emap = await LocationService(self.session).element_location_map(project_id)
        positions: dict[str, set[uuid.UUID]] = defaultdict(set)
        if boq_position_id is None:
            ids = []
            for e in element_ids:
                try:
                    ids.append(uuid.UUID(e))
                except ValueError:
                    continue
            if ids:
                rows = await self.session.execute(
                    select(BOQElementLink.bim_element_id, BOQElementLink.boq_position_id).where(
                        BOQElementLink.bim_element_id.in_(ids)
                    )
                )
                for eid, pid in rows.all():
                    positions[str(eid)].add(pid)
        pairs: set[tuple[uuid.UUID, uuid.UUID | None]] = set()
        unmapped = 0
        for eid in element_ids:
            zones = emap.get(str(eid))
            if not zones:
                unmapped += 1
                continue
            zone = zones[0]
            if boq_position_id is not None:
                pairs.add((zone, boq_position_id))
            elif positions.get(str(eid)):
                pairs.update((zone, pid) for pid in positions[str(eid)])
            else:
                pairs.add((zone, None))
        return pairs, unmapped

    async def mark(self, data: Any, *, user_id: str | None) -> dict[str, Any]:
        """Record one reading per targeted zone (and position), then roll positions up.

        ``data`` is a :class:`~app.modules.progress.schemas.ZoneProgressMark`. Targets are the listed
        locations plus the zones of the selected model elements; selected elements with no zone are
        counted, not guessed.
        """
        from app.core.validation.control_rules import gate  # noqa: PLC0415
        from app.modules.locations.service import ensure_location_in_project  # noqa: PLC0415
        from app.modules.progress.validators import PROGRESS_RULE_SET  # noqa: PLC0415

        project_id = data.project_id
        zone_ids = [*getattr(data, "location_ids", []), *([data.location_id] if data.location_id else [])]
        targets: set[tuple[uuid.UUID, uuid.UUID | None]] = {(loc, data.boq_position_id) for loc in zone_ids}
        unmapped = 0
        element_ids = list(getattr(data, "element_ids", []))
        if element_ids:
            element_pairs, unmapped = await self._element_targets(project_id, element_ids, data.boq_position_id)
            targets |= element_pairs
        if not targets:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "no_zone_targets",
                    "message": "Nothing to mark: pick zones, or elements that map to a zone.",
                    "params": {"unmapped_elements": unmapped},
                },
            )
        for loc, _pos in targets:
            await ensure_location_in_project(self.session, project_id, loc)

        photos = list(data.photos)
        photos += await self._attach_photos(project_id, list(getattr(data, "photo_ids", [])), targets)
        settings = await self._settings(project_id)
        streams = await self._streams(project_id)

        warnings: list[dict[str, Any]] = []
        created: list[ProgressEntry] = []
        for loc, pos in sorted(targets, key=lambda t: (str(t[0]), str(t[1]))):
            key: StreamKey = (loc, pos, data.activity_id, data.work_package)
            previous = streams.latest(key)
            warnings += await gate(
                PROGRESS_RULE_SET,
                {
                    "zone_entry": {
                        "location_id": str(loc),
                        "percent_complete": data.percent_complete,
                        "previous_percent": previous.pct if previous is not None else None,
                        "photos": photos,
                        "notes": data.notes,
                        "evidence_required": bool(settings.require_progress_evidence),
                    }
                },
                target_type="progress_zone_entry",
                target_id=str(loc),
                project_id=project_id,
                only=list(ZONE_RULE_IDS),
            )
            entry = ProgressEntry(
                project_id=project_id,
                boq_position_id=pos,
                location_id=loc,
                activity_id=data.activity_id,
                work_package=data.work_package,
                period_label=data.period_label,
                percent_complete=data.percent_complete,
                quantity_done=data.quantity_done,
                notes=data.notes,
                recorded_by=user_id,
                geo_lat=data.geo_lat,
                geo_lon=data.geo_lon,
                photos=photos,
                metadata_={**data.metadata, "zone_source": "elements" if element_ids else "zones"},
            )
            self.session.add(entry)
            created.append(entry)
        await self.session.flush()

        rollups = await self._roll_up_positions(project_id, {pos for _loc, pos in targets if pos}, data.period_label)
        by_zone: dict[uuid.UUID, list[str]] = defaultdict(list)
        for entry in created:
            by_zone[entry.location_id].append(str(entry.id))  # type: ignore[index]
        for loc, entry_ids in by_zone.items():
            publish_after_commit(
                self.session,
                "progress.zone.updated",
                {
                    "project_id": str(project_id),
                    "location_id": str(loc),
                    "entry_ids": entry_ids,
                    "percent_complete": data.percent_complete,
                    "period_label": data.period_label,
                    "boq_position_id": str(data.boq_position_id) if data.boq_position_id else None,
                    "activity_id": str(data.activity_id) if data.activity_id else None,
                    "auto_writeback": bool(settings.auto_writeback),
                },
                source_module="progress",
            )
        return {
            "entries": created,
            "rollups": rollups,
            "unmapped_elements": unmapped,
            "validation_warnings": warnings,
        }

    async def _attach_photos(
        self, project_id: uuid.UUID, photo_ids: list[uuid.UUID], targets: set[tuple[uuid.UUID, uuid.UUID | None]]
    ) -> list[str]:
        """Paths of gallery photos given as evidence; a photo without a location takes the first zone's."""
        if not photo_ids:
            return []
        from app.modules.documents.models import ProjectPhoto  # noqa: PLC0415

        rows = (
            (
                await self.session.execute(
                    select(ProjectPhoto).where(ProjectPhoto.id.in_(photo_ids), ProjectPhoto.project_id == project_id)
                )
            )
            .scalars()
            .all()
        )
        first_zone = sorted(str(t[0]) for t in targets)[0]
        for photo in rows:
            if photo.location_id is None:
                photo.location_id = uuid.UUID(first_zone)
        return [p.file_path for p in rows]

    async def _roll_up_positions(
        self, project_id: uuid.UUID, position_ids: set[uuid.UUID], period_label: str
    ) -> list[ProgressEntry]:
        """Append one position-level row per position: its percent across every zone it spans."""
        if not position_ids:
            return []
        from app.modules.boq.models import Position  # noqa: PLC0415

        streams = await self._streams(project_id)
        span = await self._position_zones(project_id, position_ids)
        quantities = {
            pid: qty
            for pid, qty in (
                await self.session.execute(select(Position.id, Position.quantity).where(Position.id.in_(position_ids)))
            ).all()
        }
        rows: list[ProgressEntry] = []
        for pid in sorted(position_ids, key=str):
            latest_per_zone: dict[uuid.UUID, _Reading] = {}
            for key in streams.by_key:
                loc, pos, _act, _wp = key
                if pos != pid or loc is None:
                    continue
                r = streams.latest(key)
                if r is not None and (loc not in latest_per_zone or r.seq > latest_per_zone[loc].seq):
                    latest_per_zone[loc] = r
            zones = set(latest_per_zone) | span.get(pid, set())
            if not zones:
                continue
            readings = [latest_per_zone.get(z) for z in zones]
            total_qty = Decimal(str(quantities.get(pid) or 0))
            if total_qty > 0 and all(r is not None and r.quantity is not None for r in readings):
                done = sum((r.quantity for r in readings if r is not None and r.quantity is not None), Decimal(0))
                pct = float(min(Decimal(100), done / total_qty * 100))
            else:
                pct = sum(r.pct if r is not None else 0.0 for r in readings) / len(zones)
            row = ProgressEntry(
                project_id=project_id,
                boq_position_id=pid,
                period_label=period_label,
                percent_complete=round(pct, 3),
                metadata_={"zone_rollup": True, "zones": len(zones)},
            )
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        from app.modules.progress.service import ProgressService  # noqa: PLC0415

        svc = ProgressService(self.session)
        for row in rows:
            await svc._sync_earned_value(project_id, row.boq_position_id, Decimal(str(row.percent_complete)))  # noqa: SLF001
        return rows

    async def _position_zones(
        self, project_id: uuid.UUID, position_ids: set[uuid.UUID]
    ) -> dict[uuid.UUID, set[uuid.UUID]]:
        """Zones a position spans through its linked model elements (deepest zone per element)."""
        from app.modules.bim_hub.models import BOQElementLink  # noqa: PLC0415
        from app.modules.locations.service import LocationService  # noqa: PLC0415

        rows = (
            await self.session.execute(
                select(BOQElementLink.boq_position_id, BOQElementLink.bim_element_id).where(
                    BOQElementLink.boq_position_id.in_(position_ids)
                )
            )
        ).all()
        if not rows:
            return {}
        emap = await LocationService(self.session).element_location_map(project_id)
        out: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for pid, eid in rows:
            zones = emap.get(str(eid))
            if zones:
                out[pid].add(zones[0])
        return out

    # ── Zone summary ────────────────────────────────────────────────────

    async def summary(
        self, project_id: uuid.UUID, *, as_of: datetime | None = None, period: str | None = None
    ) -> dict[str, Any]:
        """Actual vs planned per location, rolled up the tree, with status, evidence and issue counts.

        ``period`` picks the plan point: the zone's latest plan row whose label sorts at or before it
        (labels such as ``2026-W21`` or ``2026-05`` sort chronologically). Without it, the latest period
        label of the project's readings is used.
        """
        as_of = _aware(as_of)
        locations = await self._locations(project_id)
        streams = await self._streams(project_id)
        flags = await self._flags(project_id)
        plans = (
            await self.session.execute(
                select(ProgressPlan.location_id, ProgressPlan.period_label, ProgressPlan.planned_pct).where(
                    ProgressPlan.project_id == project_id, ProgressPlan.location_id.is_not(None)
                )
            )
        ).all()
        if period is None:
            labels = (
                await self.session.execute(
                    select(ProgressEntry.period_label)
                    .where(ProgressEntry.project_id == project_id, ProgressEntry.location_id.is_not(None))
                    .distinct()
                )
            ).all()
            period = max((r[0] for r in labels), default=None)
        plan_by_loc: dict[uuid.UUID, list[tuple[str, float]]] = defaultdict(list)
        for loc, label, pct in plans:
            plan_by_loc[loc].append((label, float(pct)))

        own: dict[uuid.UUID, dict[str, Any]] = {}
        for loc in locations:
            latest = [
                r for key in streams.by_key if key[0] == loc.id for r in [streams.latest(key, as_of)] if r is not None
            ]
            own[loc.id] = {
                "pct": (sum(r.pct for r in latest) / len(latest)) if latest else None,
                "quantity": sum((r.quantity for r in latest if r.quantity is not None), Decimal(0)) if latest else None,
                "readings": len(latest),
                "without_evidence": sum(1 for r in latest if r.photos == 0),
                "last_at": max((r.at for r in latest), default=None),
            }

        children: dict[uuid.UUID | None, list[Any]] = defaultdict(list)
        for loc in locations:
            children[loc.parent_id].append(loc)
        by_id = {loc.id: loc for loc in locations}
        memo: dict[uuid.UUID, float | None] = {}

        def rolled(loc_id: uuid.UUID, seen: frozenset[uuid.UUID] = frozenset()) -> float | None:
            if loc_id in memo:
                return memo[loc_id]
            if own[loc_id]["pct"] is not None:
                memo[loc_id] = own[loc_id]["pct"]
                return memo[loc_id]
            kids = [k for k in children.get(loc_id, []) if k.id not in seen]
            values = [(rolled(k.id, seen | {loc_id}), float(k.area_sqm or 0) or 1.0) for k in kids]
            if not any(v is not None for v, _w in values):
                memo[loc_id] = None
                return None
            total_w = sum(w for _v, w in values)
            memo[loc_id] = sum((v or 0.0) * w for v, w in values) / total_w
            return memo[loc_id]

        def subtree(loc_id: uuid.UUID) -> list[uuid.UUID]:
            out, stack = [], [loc_id]
            while stack:
                cur = stack.pop()
                if cur in out:
                    continue
                out.append(cur)
                stack.extend(k.id for k in children.get(cur, []))
            return out

        def zone_flag_open(loc_id: uuid.UUID) -> int:
            return sum(
                1
                for z in subtree(loc_id)
                for interval in flags.issues_by_location.get(z, [])
                if _open_at([interval], as_of)
            )

        rows: list[dict[str, Any]] = []
        for loc in locations:
            pct = rolled(loc.id)
            planned = None
            if period is not None:
                points = [p for label, p in sorted(plan_by_loc.get(loc.id, [])) if label <= period]
                planned = points[-1] if points else None
            open_issues = zone_flag_open(loc.id)
            inspected_at = flags.inspected_by_location.get(loc.id)
            inspected = inspected_at is not None and (as_of is None or inspected_at <= as_of)
            rows.append(
                {
                    "location_id": loc.id,
                    "parent_id": loc.parent_id,
                    "code": loc.code,
                    "name": loc.name,
                    "kind": loc.kind,
                    "actual_pct": round(pct, 3) if pct is not None else None,
                    "planned_pct": planned,
                    "behind_plan": planned is not None and (pct or 0.0) + 0.5 < planned,
                    "quantity_done": own[loc.id]["quantity"],
                    "readings": own[loc.id]["readings"],
                    "readings_without_evidence": own[loc.id]["without_evidence"],
                    "last_recorded_at": _iso(own[loc.id]["last_at"]),
                    "open_issues": open_issues,
                    "inspected": inspected,
                    "status": status_for(pct, issues=open_issues > 0, inspected=inspected) or "not_started",
                    "has_data": pct is not None,
                    "is_leaf": not children.get(loc.id),
                    "depth": _depth(by_id, loc),
                }
            )
        return {"period": period, "as_of": _iso(as_of), "zones": rows}

    # ── Element status, timeline, writeback ─────────────────────────────

    async def _element_context(
        self, project_id: uuid.UUID, model_id: uuid.UUID
    ) -> tuple[list[tuple[uuid.UUID, str]], dict[str, list[uuid.UUID]], dict[str, set[uuid.UUID]]]:
        from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink  # noqa: PLC0415
        from app.modules.locations.service import LocationService  # noqa: PLC0415

        model = await self.session.get(BIMModel, model_id)
        if model is None or model.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
        elements = [
            (eid, sid)
            for eid, sid in (
                await self.session.execute(
                    select(BIMElement.id, BIMElement.stable_id).where(BIMElement.model_id == model_id)
                )
            ).all()
        ]
        emap = await LocationService(self.session).element_location_map(project_id, model_id)
        links: dict[str, set[uuid.UUID]] = defaultdict(set)
        rows = await self.session.execute(
            select(BOQElementLink.bim_element_id, BOQElementLink.boq_position_id)
            .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id)
            .where(BIMElement.model_id == model_id)
        )
        for eid, pid in rows.all():
            links[str(eid)].add(pid)
        return elements, emap, links

    @staticmethod
    def _stream_index(streams: _Streams) -> tuple[dict[Any, list[StreamKey]], dict[Any, list[StreamKey]]]:
        """Stream keys by location, and the location-less ones by position."""
        by_loc: dict[Any, list[StreamKey]] = defaultdict(list)
        by_pos: dict[Any, list[StreamKey]] = defaultdict(list)
        for key in sorted(streams.by_key, key=str):
            if key[0] is not None:
                by_loc[key[0]].append(key)
            elif key[1] is not None:
                by_pos[key[1]].append(key)
        return by_loc, by_pos

    @staticmethod
    def _element_streams(
        index: tuple[dict[Any, list[StreamKey]], dict[Any, list[StreamKey]]],
        zones: list[uuid.UUID],
        positions: set[uuid.UUID],
    ) -> list[list[StreamKey]]:
        """Stream keys covering an element, by tier (first tier with a reading wins).

        Zones come deepest first, so a zone's own reading beats its level's within each tier.
        """
        by_loc, by_pos = index
        tier1 = [[k for k in by_loc.get(z, []) if k[1] in positions] for z in zones]
        tier2 = [[k for k in by_loc.get(z, []) if k[1] is None] for z in zones]
        tier3 = [k for p in sorted(positions, key=str) for k in by_pos.get(p, [])]
        return [*tier1, *tier2, tier3]

    @staticmethod
    def _pct_at(streams: _Streams, tiers: list[list[StreamKey]], at: datetime | None) -> float | None:
        for tier in tiers:
            vals = [r.pct for key in tier for r in [streams.latest(key, at)] if r is not None]
            if vals:
                return sum(vals) / len(vals)
        return None

    async def timeline(self, project_id: uuid.UUID, model_id: uuid.UUID) -> dict[str, Any]:
        """Dated status series per group of elements that share the same readings.

        ``groups[i]`` is ``{"series": [[iso, pct], ...], "inspected_at": iso|null, "issues": [[from, to|null]]}``
        and ``elements`` maps element id -> group index; elements with no zone, link or reading are absent.
        A client resolves the status at any date with the same rules as :func:`status_for`.
        """
        elements, emap, links = await self._element_context(project_id, model_id)
        streams = await self._streams(project_id)
        flags = await self._flags(project_id)
        stream_index = self._stream_index(streams)
        groups: list[dict[str, Any]] = []
        index: dict[tuple, int] = {}
        out: dict[str, int] = {}
        for eid, _sid in elements:
            key_e = str(eid)
            zones, positions = emap.get(key_e, []), links.get(key_e, set())
            tiers = self._element_streams(stream_index, zones, positions)
            elem_issues = flags.issues_by_element.get(key_e, []) + flags.issues_by_element.get(str(_sid), [])
            if not any(tiers) and not zones and not elem_issues:
                continue
            sig = (tuple(tuple(t) for t in tiers), tuple(zones), tuple(elem_issues))
            if sig not in index:
                times = sorted({r.at for tier in tiers for key in tier for r in streams.by_key.get(key, [])})
                series = []
                for at in times:
                    pct = self._pct_at(streams, tiers, at)
                    if pct is not None and (not series or series[-1][1] != round(pct, 3)):
                        series.append([_iso(at), round(pct, 3)])
                inspected = [flags.inspected_by_location[z] for z in zones if z in flags.inspected_by_location]
                issues = [iv for z in zones for iv in flags.issues_by_location.get(z, [])] + elem_issues
                index[sig] = len(groups)
                groups.append(
                    {
                        "series": series,
                        "inspected_at": _iso(min(inspected)) if inspected else None,
                        "issues": [[_iso(a), _iso(b)] for a, b in issues],
                        "location_id": str(zones[0]) if zones else None,
                    }
                )
            out[key_e] = index[sig]
        return {"groups": groups, "elements": out}

    async def element_status(
        self, project_id: uuid.UUID, model_id: uuid.UUID, as_of: datetime | None = None
    ) -> dict[str, dict[str, Any]]:
        """``{element_id: {status, percent, location_id}}`` at ``as_of`` (now when omitted)."""
        as_of = _aware(as_of)
        tl = await self.timeline(project_id, model_id)
        out: dict[str, dict[str, Any]] = {}
        for eid, gi in tl["elements"].items():
            g = tl["groups"][gi]
            out[eid] = _resolve_group(g, as_of)
        return out

    async def writeback(self, project_id: uuid.UUID, model_id: uuid.UUID) -> dict[str, int]:
        """Store each element's current status in ``BIMElement.metadata['progress']``; clear stale ones.

        Only our own element record changes; the source model file is never touched. The element export
        (CSV / JSON / XLSX) reads it as ``OE_Progress.Status``, ``OE_Progress.Percent``,
        ``OE_Progress.Location`` and ``OE_Progress.AsOf``.
        """
        from app.modules.bim_hub.models import BIMElement  # noqa: PLC0415
        from app.modules.locations.repository import LocationRepository  # noqa: PLC0415

        now = datetime.now(UTC)
        statuses = await self.element_status(project_id, model_id, now)
        codes = {str(loc.id): loc.code for loc in await LocationRepository(self.session).list_for_project(project_id)}
        written = cleared = 0
        offset, page = 0, 2000
        while True:
            rows = (
                await self.session.execute(
                    select(BIMElement.id, BIMElement.metadata_)
                    .where(BIMElement.model_id == model_id)
                    .order_by(BIMElement.id)
                    .offset(offset)
                    .limit(page)
                )
            ).all()
            if not rows:
                break
            batch: list[dict[str, Any]] = []
            for eid, meta in rows:
                meta = dict(meta or {})
                st = statuses.get(str(eid))
                if st is None:
                    if WRITEBACK_KEY not in meta:
                        continue
                    meta.pop(WRITEBACK_KEY)
                    cleared += 1
                else:
                    meta[WRITEBACK_KEY] = {
                        "status": st["status"],
                        "percent": st["percent"],
                        "location": codes.get(st["location_id"] or ""),
                        "as_of": _iso(now),
                    }
                    written += 1
                batch.append({"id": eid, "metadata_": meta})
            if batch:
                await self.session.execute(update(BIMElement), batch)
            offset += page
        publish_after_commit(
            self.session,
            "progress.zone.written_back",
            {"project_id": str(project_id), "model_id": str(model_id), "written": written, "cleared": cleared},
            source_module="progress",
        )
        return {"written": written, "cleared": cleared}

    # ── Zone plan ───────────────────────────────────────────────────────

    async def upsert_plan(
        self, project_id: uuid.UUID, location_id: uuid.UUID, period_label: str, planned_pct: float
    ) -> ProgressPlan:
        from app.modules.locations.service import ensure_location_in_project  # noqa: PLC0415

        await ensure_location_in_project(self.session, project_id, location_id)
        row = (
            await self.session.execute(
                select(ProgressPlan).where(
                    ProgressPlan.project_id == project_id,
                    ProgressPlan.location_id == location_id,
                    ProgressPlan.period_label == period_label,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = ProgressPlan(
                project_id=project_id, location_id=location_id, period_label=period_label, planned_pct=planned_pct
            )
            self.session.add(row)
        else:
            row.planned_pct = planned_pct  # type: ignore[assignment]
        await self.session.flush()
        return row

    async def list_plan(self, project_id: uuid.UUID) -> list[ProgressPlan]:
        stmt = (
            select(ProgressPlan)
            .where(ProgressPlan.project_id == project_id, ProgressPlan.location_id.is_not(None))
            .order_by(ProgressPlan.location_id, ProgressPlan.period_label)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def entries(
        self, project_id: uuid.UUID, location_id: uuid.UUID, limit: int = 200, offset: int = 0
    ) -> list[ProgressEntry]:
        stmt = (
            select(ProgressEntry)
            .where(ProgressEntry.project_id == project_id, ProgressEntry.location_id == location_id)
            .order_by(ProgressEntry.seq.desc())
            .offset(offset)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def count_entries(self, project_id: uuid.UUID, location_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(ProgressEntry)
            .where(ProgressEntry.project_id == project_id, ProgressEntry.location_id == location_id)
        )
        return int((await self.session.execute(stmt)).scalar_one())


def _depth(by_id: dict[uuid.UUID, Any], loc: Any) -> int:
    depth, cur, seen = 0, loc, set()
    while cur.parent_id and cur.parent_id in by_id and cur.id not in seen:
        seen.add(cur.id)
        cur = by_id[cur.parent_id]
        depth += 1
    return depth


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _resolve_group(group: dict[str, Any], at: datetime | None) -> dict[str, Any]:
    """Status of a timeline group at ``at`` (the same rules the viewer applies client-side)."""
    pct = None
    for stamp, value in group["series"]:
        if at is None or _parse(stamp) <= at:  # type: ignore[operator]
            pct = value
    intervals = [(_parse(a), _parse(b)) for a, b in group["issues"]]
    issues = _open_at(intervals, at)  # type: ignore[arg-type]
    inspected_at = _parse(group["inspected_at"])
    inspected = inspected_at is not None and (at is None or inspected_at <= at)
    return {
        "status": status_for(pct, issues=issues, inspected=inspected) or "not_started",
        "percent": pct,
        "location_id": group.get("location_id"),
    }
