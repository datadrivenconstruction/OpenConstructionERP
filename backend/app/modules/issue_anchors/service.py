# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue location anchors: resolve, validate, raise issues at a place, overlays.

One service for every anchored record type (see :mod:`.sources`):

* :meth:`IssueAnchorService.resolve` says what an anchor points at today: the
  sheet's document and file version, the current revision of its chain, the
  model and which of its elements still exist.
* :meth:`IssueAnchorService.create_issue` raises an RFI, NCR, punch item,
  inspection, task or BCF topic at a sheet point or a model selection, through
  the owning module's own service, then stores the anchor on it.
* :meth:`IssueAnchorService.create_from_markup` does the same from a markup and
  keeps the markup linked; :meth:`on_markup_changed` / :meth:`on_markup_deleted`
  keep the link consistent when the markup moves or goes away.
* :meth:`IssueAnchorService.sheet_pins` lists the pins of a page, carrying pins
  of earlier revisions over to a newer one (mapped through a stored drawing
  compare when there is one, else at the same coordinates with a warning).
* :meth:`IssueAnchorService.model_markers` lists issue markers of a model at
  the centres of their elements' bounding boxes.
"""

from __future__ import annotations

import logging
import math
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.issue_anchors.repository import IssueAnchorRepository
from app.modules.issue_anchors.schemas import (
    AnchoredIssueCreate,
    AnchoredRecord,
    AnchorProblem,
    AnchorResolution,
    LocationAnchor,
    MarkupIssueCreate,
    ModelMarker,
    ModelMarkersResponse,
    RecordCandidate,
    SheetAnchor,
    SheetPin,
    SheetPinsResponse,
)
from app.modules.issue_anchors.sources import AnchorSource, all_sources, get_source
from app.modules.issue_anchors.validators import ISSUE_ANCHOR_RULE_SET

logger = logging.getLogger(__name__)

SOURCE_MODULE = "oe_issue_anchors"
EVENT_CREATED = "issues.anchor.created"
EVENT_UPDATED = "issues.anchor.updated"
EVENT_REMOVED = "issues.anchor.removed"

#: Key under ``Markup.metadata`` listing the issues raised from the markup.
MARKUP_LINK_KEY = "linked_issues"


# ── Pure helpers ──────────────────────────────────────────────────────────


def sheet_link(kind: str, record_id: str, sheet: dict[str, Any] | None) -> str | None:
    """Plan Room route that opens the sheet at the pin."""
    if not sheet or not sheet.get("document_id"):
        return None
    return f"/plan-room?doc={sheet['document_id']}&page={int(sheet.get('page') or 1)}&pin={kind}:{record_id}"


def model_link(kind: str, record_id: str, model: dict[str, Any] | None) -> str | None:
    """BIM viewer route that restores the issue's viewpoint and isolates its elements."""
    if not model or not model.get("bim_model_id"):
        return None
    return f"/bim/{model['bim_model_id']}?issue={kind}:{record_id}"


def bbox_of(raw: Any) -> tuple[float, float, float, float, float, float] | None:  # noqa: ANN401 - JSON
    """``(minx, miny, minz, maxx, maxy, maxz)`` of either stored bbox dialect, or ``None``."""
    if not isinstance(raw, dict):
        return None
    try:
        if "min_x" in raw:
            vals = tuple(float(raw[k]) for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z"))
        elif "min" in raw and "max" in raw:
            lo, hi = raw["min"], raw["max"]
            vals = (float(lo["x"]), float(lo["y"]), float(lo["z"]), float(hi["x"]), float(hi["y"]), float(hi["z"]))
        else:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    return vals  # type: ignore[return-value]


def centre_of(boxes: list[tuple[float, float, float, float, float, float]]) -> dict[str, float] | None:
    """Centre of the union of ``boxes``."""
    if not boxes:
        return None
    mn = [min(b[i] for b in boxes) for i in range(3)]
    mx = [max(b[i + 3] for b in boxes) for i in range(3)]
    return {"x": (mn[0] + mx[0]) / 2, "y": (mn[1] + mx[1]) / 2, "z": (mn[2] + mx[2]) / 2}


def _clamp01(v: float) -> float:
    return min(1.0, max(0.0, v))


def _markup_points(geometry: Any) -> list[tuple[float, float]]:  # noqa: ANN401 - JSON
    try:
        from app.modules.drawing_compare.geometry import points_of
    except Exception:  # noqa: BLE001 - drawing compare is optional
        return []
    return points_of(geometry)


def sheet_from_markup_geometry(
    geometry: Any,  # noqa: ANN401 - JSON
    *,
    page_width: float | None,
    page_height: float | None,
) -> tuple[float, float, list[list[float]] | None] | None:
    """Normalised pin ``(x, y, region)`` of a markup shape, or ``None`` when it cannot be placed.

    Normalised geometry (``coord_space == "normalized"``) is used as it is. PDF
    user-space geometry (the annotator's default, origin bottom-left) needs the
    page size. Legacy canvas-pixel geometry cannot be placed without the viewer.
    """
    if not isinstance(geometry, dict):
        return None
    points = _markup_points(geometry)
    if not points:
        return None
    space = str(geometry.get("coord_space") or "pdf").lower()
    if space in ("normalized", "normalised"):
        norm = [(_clamp01(px), _clamp01(py)) for px, py in points]
    elif space == "pdf" and page_width and page_height:
        norm = [(_clamp01(px / page_width), _clamp01(1.0 - py / page_height)) for px, py in points]
    else:
        return None
    xs, ys = [p[0] for p in norm], [p[1] for p in norm]
    x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    region: list[list[float]] | None = None
    if len(norm) >= 3:
        region = [[round(px, 6), round(py, 6)] for px, py in norm[:500]]
    elif max(xs) > min(xs) and max(ys) > min(ys):
        region = [[min(xs), min(ys)], [max(xs), min(ys)], [max(xs), max(ys)], [min(xs), max(ys)]]
    return round(x, 6), round(y, 6), region


def map_through_alignment(
    x: float,
    y: float,
    region: list[list[float]] | None,
    *,
    matrix: list[float],
    width: float,
    height: float,
) -> tuple[float, float, list[list[float]] | None]:
    """Map a normalised pin from the old sheet onto the new one through an affine compare alignment."""
    a, b, c, d, e, f = matrix

    def one(px: float, py: float) -> tuple[float, float]:
        ux, uy = px * width, py * height
        return _clamp01((a * ux + c * uy + e) / width), _clamp01((b * ux + d * uy + f) / height)

    nx, ny = one(x, y)
    new_region = [list(one(p[0], p[1])) for p in region] if region else None
    return nx, ny, new_region


# ── Service ───────────────────────────────────────────────────────────────


class IssueAnchorService:
    """Resolve, validate and place issue anchors across every anchored record type."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = IssueAnchorRepository(session)

    # -- Resolution --------------------------------------------------------

    async def resolve(self, project_id: uuid.UUID | str, anchor: dict[str, Any] | None) -> AnchorResolution:
        """What ``anchor`` points at today, with every reason it no longer resolves."""
        res = AnchorResolution(ok=True)
        if not anchor:
            return res
        pid = str(project_id)
        sheet = anchor.get("sheet") or None
        if sheet:
            doc = await self.repo.document(sheet.get("document_id"))
            res.document_exists = doc is not None and str(doc.project_id) == pid
            if not res.document_exists:
                res.problems.append(
                    AnchorProblem(code="document_missing", message="The anchored sheet no longer exists.")
                )
            else:
                current = await self.repo.current_revision(doc)
                if current is not None and current.id != doc.id:
                    res.current_document_id = str(current.id)
                    res.current_revision_code = current.revision_code
                    res.problems.append(
                        AnchorProblem(
                            code="sheet_superseded",
                            message="The pin was raised on an earlier revision of the sheet.",
                            severity="warning",
                        )
                    )
            version_id = sheet.get("file_version_id")
            if version_id:
                res.version_exists = await self.repo.file_version_exists(version_id, pid)
                if not res.version_exists:
                    res.problems.append(
                        AnchorProblem(code="version_missing", message="The anchored file version was deleted.")
                    )
        model = anchor.get("model") or None
        if model:
            bim_model = await self.repo.bim_model(model.get("bim_model_id"))
            res.model_exists = bim_model is not None and str(bim_model.project_id) == pid
            if not res.model_exists:
                res.problems.append(AnchorProblem(code="model_missing", message="The anchored model was deleted."))
            else:
                wanted = [str(s) for s in model.get("element_stable_ids") or []]
                found = await self.repo.elements_by_stable_id(bim_model.id, wanted)
                res.missing_element_ids = [s for s in wanted if s not in found]
                res.element_ids = [str(found[s].id) for s in wanted if s in found]
                res.centre = centre_of([b for b in (bbox_of(found[s].bounding_box) for s in found) if b])
                if res.missing_element_ids:
                    res.problems.append(
                        AnchorProblem(
                            code="elements_missing",
                            message=f"{len(res.missing_element_ids)} anchored element(s) are no longer in the model.",
                            severity="warning" if res.element_ids else "error",
                        )
                    )
        res.ok = not any(p.severity == "error" for p in res.problems)
        return res

    async def validate_for_write(
        self,
        project_id: uuid.UUID | str,
        anchor: LocationAnchor,
        *,
        target_type: str,
        target_id: str,
    ) -> AnchorResolution:
        """Resolve ``anchor`` and run the ``issue_anchors`` rule set; ERROR findings answer 422."""
        from app.core.validation.quality_rules import gate_rule_set

        data = anchor.model_dump(mode="json")
        resolution = await self.resolve(project_id, data)
        await gate_rule_set(
            rule_set=ISSUE_ANCHOR_RULE_SET,
            data={"anchor": {**data, "resolution": resolution.model_dump(mode="json")}},
            target_type=target_type,
            target_id=target_id,
            project_id=project_id,
            operation="anchor",
            subject="issue location",
        )
        return resolution

    async def _prepare(self, project_id: uuid.UUID, anchor: LocationAnchor) -> LocationAnchor:
        """Fill server-known facts (revision label, current file version) into a new anchor."""
        if anchor.sheet is not None:
            doc = await self.repo.document(anchor.sheet.document_id)
            if doc is not None:
                anchor.sheet.revision_code = doc.revision_code
                if anchor.sheet.file_version_id is None:
                    anchor.sheet.file_version_id = await self.repo.current_file_version_id(doc.project_id, str(doc.id))
        if anchor.model is not None:
            anchor.model.element_stable_ids = list(dict.fromkeys(anchor.model.element_stable_ids))
        return anchor

    # -- Records -----------------------------------------------------------

    def _source(self, kind: str) -> AnchorSource:
        source = get_source(kind)
        if source is None or source.model() is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown or disabled record type: {kind}")
        return source

    async def _row(self, kind: str, record_id: str) -> tuple[AnchorSource, Any]:
        source = self._source(kind)
        try:
            rid = uuid.UUID(str(record_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Record not found") from exc
        row = await self.session.get(source.model(), rid)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Record not found")
        return source, row

    async def get_record(self, kind: str, record_id: str) -> tuple[Any, AnchoredRecord]:
        """A record's anchor, its resolution and the navigation links (row returned for access checks)."""
        source, row = await self._row(kind, record_id)
        anchor = await self._effective_anchor(source, row)
        resolution = await self.resolve(row.project_id, anchor) if anchor else None
        return row, self._describe(source, row, anchor, resolution)

    def _describe(
        self,
        source: AnchorSource,
        row: Any,  # noqa: ANN401 - ORM row
        anchor: dict[str, Any] | None,
        resolution: AnchorResolution | None,
    ) -> AnchoredRecord:
        rid = str(row.id)
        return AnchoredRecord(
            kind=source.kind,  # type: ignore[arg-type]
            id=rid,
            project_id=str(row.project_id),
            number=source.number(row),
            title=str(getattr(row, source.title_attr, "") or ""),
            status=getattr(row, source.status_attr, None),
            status_bucket=source.status_bucket(row),  # type: ignore[arg-type]
            anchor=LocationAnchor.model_validate(anchor) if anchor else None,
            resolution=resolution,
            record_link=source.record_route(rid),
            sheet_link=sheet_link(source.kind, rid, (anchor or {}).get("sheet")),
            model_link=model_link(source.kind, rid, (anchor or {}).get("model")),
        )

    async def _effective_anchor(self, source: AnchorSource, row: Any) -> dict[str, Any] | None:  # noqa: ANN401
        anchor = source.read_anchor(row)
        if anchor is None and source.kind == "bcf":
            anchor = (await self._bcf_viewpoint_anchors([row])).get(str(row.id))
        return anchor

    async def set_anchor(
        self,
        kind: str,
        record_id: str,
        anchor: LocationAnchor,
        user_id: str | None,
    ) -> AnchoredRecord:
        """Pin an existing record at ``anchor`` (replacing any earlier pin)."""
        source, row = await self._row(kind, record_id)
        anchor = await self._prepare(row.project_id, anchor)
        resolution = await self.validate_for_write(row.project_id, anchor, target_type=kind, target_id=str(row.id))
        had = source.read_anchor(row) is not None
        stored = anchor.model_dump(mode="json", exclude_none=True)
        source.write_anchor(row, stored)
        await self.session.flush()
        self._announce(EVENT_UPDATED if had else EVENT_CREATED, source, row, stored, user_id)
        return self._describe(source, row, stored, resolution)

    async def clear_anchor(self, kind: str, record_id: str, user_id: str | None) -> Any:  # noqa: ANN401
        """Unpin a record; the record itself stays."""
        source, row = await self._row(kind, record_id)
        before = source.read_anchor(row)
        source.write_anchor(row, None)
        await self.session.flush()
        if before:
            self._announce(EVENT_REMOVED, source, row, before, user_id)
        return row

    async def candidates(
        self,
        project_id: uuid.UUID,
        kinds: set[str] | None,
        query: str | None,
        limit: int = 50,
    ) -> list[RecordCandidate]:
        """Existing records that can be pinned, searched by title across ``kinds``."""
        out: list[RecordCandidate] = []
        for source in all_sources():
            if (kinds and source.kind not in kinds) or source.kind == "bcf":
                continue
            for row in await self.repo.search_records(source, project_id, (query or "").strip() or None, limit):
                out.append(
                    RecordCandidate(
                        kind=source.kind,  # type: ignore[arg-type]
                        id=str(row.id),
                        number=source.number(row),
                        title=str(getattr(row, source.title_attr, "") or ""),
                        status=getattr(row, source.status_attr, None),
                        status_bucket=source.status_bucket(row),  # type: ignore[arg-type]
                        anchored=bool(source.read_anchor(row)),
                    )
                )
        return out[: limit * 2]

    async def check_record_access(self, kind: str, record_id: str) -> Any:  # noqa: ANN401
        """The record row (404 when absent) so the router can check project access."""
        return (await self._row(kind, record_id))[1]

    # -- Raising issues ----------------------------------------------------

    async def create_issue(
        self,
        project_id: uuid.UUID,
        data: AnchoredIssueCreate,
        user_id: str,
    ) -> AnchoredRecord:
        """Raise a new issue of ``data.kind`` at ``data.anchor`` through its owning module."""
        source = self._source(data.kind)
        anchor = await self._prepare(project_id, data.anchor)
        if data.kind == "bcf" and anchor.model is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A BCF topic needs a model location")
        resolution = await self.validate_for_write(project_id, anchor, target_type=data.kind, target_id="new")
        row = await self._create_record(project_id, data, anchor, user_id)
        stored = anchor.model_dump(mode="json", exclude_none=True)
        source.write_anchor(row, stored)
        if anchor.markup_id:
            await self._link_markup(anchor.markup_id, data.kind, str(row.id))
        await self.session.flush()
        self._announce(EVENT_CREATED, source, row, stored, user_id)
        return self._describe(source, row, stored, resolution)

    async def create_from_markup(
        self,
        markup: Any,  # noqa: ANN401 - ORM row
        data: MarkupIssueCreate,
        user_id: str,
    ) -> AnchoredRecord:
        """Raise an issue from ``markup``; the markup stays linked to it."""
        if not markup.document_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The markup is not on a document")
        sheet = data.sheet
        if sheet is None:
            placed = sheet_from_markup_geometry(markup.geometry, page_width=None, page_height=None)
            if placed is None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "Open the markup on its sheet to place the issue; its shape has no page coordinates",
                )
            x, y, region = placed
            sheet = SheetAnchor(document_id=str(markup.document_id), page=markup.page or 1, x=x, y=y, region=region)
        sheet.document_id = str(markup.document_id)
        sheet.page = int(markup.page or 1)
        if markup.file_version_id is not None:
            sheet.file_version_id = str(markup.file_version_id)
        label = (markup.label or markup.text or "").strip()
        title = (data.title or label or f"{(markup.type or 'markup').capitalize()} markup")[:255]
        create = AnchoredIssueCreate(
            kind=data.kind,
            title=title,
            description=data.description if data.description is not None else (markup.text or ""),
            priority=data.priority,
            assigned_to=data.assigned_to or (str(markup.assignee_id) if markup.assignee_id else None),
            due_date=data.due_date,
            fields=data.fields,
            anchor=LocationAnchor(sheet=sheet, markup_id=str(markup.id), origin="markup"),
        )
        return await self.create_issue(markup.project_id, create, user_id)

    async def _link_markup(self, markup_id: str, kind: str, record_id: str) -> None:
        markup = await self.repo.markup(markup_id)
        if markup is None:
            return
        meta = dict(markup.metadata_ or {})
        links = [dict(x) for x in meta.get(MARKUP_LINK_KEY) or [] if isinstance(x, dict)]
        if not any(x.get("kind") == kind and x.get("id") == record_id for x in links):
            links.append({"kind": kind, "id": record_id})
        meta[MARKUP_LINK_KEY] = links
        if kind == "punch":
            # The markup editor already reads this key to show the linked punch item.
            meta["punch_item_id"] = record_id
        markup.metadata_ = meta

    async def _create_record(
        self,
        project_id: uuid.UUID,
        data: AnchoredIssueCreate,
        anchor: LocationAnchor,
        user_id: str,
    ) -> Any:  # noqa: ANN401 - ORM row
        """Create the record through its owning module so numbering and rules apply."""
        sheet, model = anchor.sheet, anchor.model
        doc_ids = [sheet.document_id] if sheet else []
        f = data.fields or {}
        prio = (data.priority or "").lower() or None
        day = data.due_date if data.due_date and len(data.due_date) == 10 else None
        if data.kind == "rfi":
            from app.modules.rfi.schemas import RFICreate
            from app.modules.rfi.service import RFIService

            rfi_prio = {"medium": "normal", "urgent": "critical"}.get(prio or "", prio)
            payload = RFICreate(
                project_id=project_id,
                subject=data.title,
                question=data.description or data.title,
                assigned_to=data.assigned_to,
                priority=rfi_prio if rfi_prio in ("low", "normal", "high", "critical") else None,
                response_due_date=day,
                linked_drawing_ids=doc_ids,
                discipline=f.get("discipline"),
            )
            return await RFIService(self.session).create_rfi(payload, user_id=user_id)
        if data.kind == "ncr":
            from app.modules.ncr.schemas import NCRCreate
            from app.modules.ncr.service import NCRService

            severity = f.get("severity") or {"critical": "critical", "high": "major", "low": "observation"}.get(
                prio or "", "minor"
            )
            payload = NCRCreate(
                project_id=project_id,
                title=data.title,
                description=data.description or data.title,
                ncr_type=f.get("ncr_type") or "workmanship",
                severity=severity,
                linked_document_ids=doc_ids or None,
                due_date=day,
            )
            return await NCRService(self.session).create_ncr(payload, user_id=user_id)
        if data.kind == "punch":
            from app.modules.punchlist.schemas import PunchItemCreate
            from app.modules.punchlist.service import PunchListService

            punch_prio = {"normal": "medium", "urgent": "critical"}.get(prio or "", prio)
            payload = PunchItemCreate(
                project_id=project_id,
                title=data.title,
                description=data.description,
                document_id=sheet.document_id if sheet else None,
                page=sheet.page if sheet else None,
                location_x=sheet.x if sheet else None,
                location_y=sheet.y if sheet else None,
                priority=punch_prio if punch_prio in ("low", "medium", "high", "critical") else "medium",
                assigned_to=data.assigned_to,
                due_date=day,
                category=f.get("category"),
                trade=f.get("trade"),
            )
            return await PunchListService(self.session).create_item(payload, user_id=user_id)
        if data.kind == "inspection":
            from app.modules.inspections.schemas import InspectionCreate
            from app.modules.inspections.service import InspectionService

            payload = InspectionCreate(
                project_id=project_id,
                inspection_type=f.get("inspection_type") or "general",
                title=data.title,
                description=data.description or None,
                inspector_id=data.assigned_to,
            )
            return await InspectionService(self.session).create_inspection(payload, user_id=user_id)
        if data.kind == "task":
            from app.modules.tasks.schemas import TaskCreate
            from app.modules.tasks.service import TaskService

            task_prio = {"medium": "normal", "critical": "urgent"}.get(prio or "", prio)
            payload = TaskCreate(
                project_id=project_id,
                task_type=f.get("task_type") or "task",
                title=data.title,
                description=data.description or None,
                responsible_id=data.assigned_to,
                due_date=day,
                priority=task_prio if task_prio in ("low", "normal", "high", "urgent") else "normal",
                bim_element_ids=list(model.element_stable_ids) if model else [],
            )
            return await TaskService(self.session).create_task(payload, user_id=user_id)
        if data.kind == "bcf":
            return await self._create_bcf_topic(project_id, data, anchor, user_id)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unsupported kind: {data.kind}")

    async def _create_bcf_topic(
        self,
        project_id: uuid.UUID,
        data: AnchoredIssueCreate,
        anchor: LocationAnchor,
        user_id: str,
    ) -> Any:  # noqa: ANN401 - ORM row
        from app.modules.bcf.schemas import PerspectiveCamera, TopicCreate, Vec3, ViewpointComponents, ViewpointCreate
        from app.modules.bcf.service import BCFService

        model = anchor.model
        assert model is not None  # noqa: S101 - checked by the caller
        service = BCFService(self.session)
        topic = await service.create_topic(
            project_id,
            TopicCreate(
                title=data.title,
                description=data.description or None,
                priority=data.priority,
                assigned_to=data.assigned_to,
                bim_model_id=model.bim_model_id,
            ),
            author=user_id,
            user_id=user_id,
        )
        camera = _bcf_camera(model.camera)
        await service.add_viewpoint(
            project_id,
            topic.id,
            ViewpointCreate(
                perspective_camera=PerspectiveCamera(
                    camera_view_point=Vec3(**camera[0]),
                    camera_direction=Vec3(**camera[1]),
                    camera_up_vector=Vec3(x=0.0, y=0.0, z=1.0),
                )
                if camera
                else None,
                components=ViewpointComponents(selection=list(model.element_stable_ids)),
                element_stable_ids=list(model.element_stable_ids),
            ),
            user_id,
        )
        return topic

    # -- Markup consistency ------------------------------------------------

    async def _linked_rows(self, markup: Any) -> list[tuple[AnchorSource, Any]]:  # noqa: ANN401
        out: list[tuple[AnchorSource, Any]] = []
        for link in (markup.metadata_ or {}).get(MARKUP_LINK_KEY) or []:
            if not isinstance(link, dict):
                continue
            source = get_source(str(link.get("kind")))
            model_cls = source.model() if source else None
            if source is None or model_cls is None:
                continue
            try:
                row = await self.session.get(model_cls, uuid.UUID(str(link.get("id"))))
            except (TypeError, ValueError):
                continue
            if row is not None:
                out.append((source, row))
        return out

    async def on_markup_changed(self, markup: Any) -> int:  # noqa: ANN401 - ORM row
        """Move the pins of issues raised from ``markup`` to where the markup now is.

        Returns how many records moved. A pin is only re-derived when the
        markup's geometry can be placed (normalised, or PDF space with the page
        size the viewer stored on the anchor); otherwise it stays where it was.
        """
        moved = 0
        for source, row in await self._linked_rows(markup):
            anchor = source.read_anchor(row)
            if not anchor or anchor.get("markup_id") != str(markup.id) or not anchor.get("sheet"):
                continue
            sheet = dict(anchor["sheet"])
            placed = sheet_from_markup_geometry(
                markup.geometry, page_width=sheet.get("page_width"), page_height=sheet.get("page_height")
            )
            changed = False
            if placed is not None:
                x, y, region = placed
                if (sheet.get("x"), sheet.get("y"), sheet.get("region")) != (x, y, region):
                    sheet.update({"x": x, "y": y, "region": region})
                    changed = True
            if int(sheet.get("page") or 1) != int(markup.page or 1):
                sheet["page"] = int(markup.page or 1)
                changed = True
            if changed:
                anchor["sheet"] = {k: v for k, v in sheet.items() if v is not None}
                source.write_anchor(row, anchor)
                self._announce(EVENT_UPDATED, source, row, anchor, None)
                moved += 1
        return moved

    async def on_markup_deleted(self, markup: Any) -> int:  # noqa: ANN401 - ORM row
        """Detach issues from a deleted markup; their pins stay where they were."""
        detached = 0
        for source, row in await self._linked_rows(markup):
            anchor = source.read_anchor(row)
            if not anchor or anchor.get("markup_id") != str(markup.id):
                continue
            anchor.pop("markup_id", None)
            source.write_anchor(row, anchor)
            self._announce(EVENT_UPDATED, source, row, anchor, None)
            detached += 1
        return detached

    # -- Sheet overlay -----------------------------------------------------

    async def sheet_pins(
        self,
        document: Any,  # noqa: ANN401 - ORM row
        page: int,
        *,
        kinds: set[str] | None = None,
        state: str | None = None,
    ) -> SheetPinsResponse:
        """Issue pins of every type on one page, earlier revisions carried over."""
        members = await self.repo.chain_members(document)
        order = {str(m.id): i for i, m in enumerate(members)}
        here = order.get(str(document.id), len(members))
        labels = {str(m.id): m.revision_code for m in members}
        older = {doc_id for doc_id, i in order.items() if i <= here}
        out = SheetPinsResponse(document_id=str(document.id), page=page, revision_code=document.revision_code)
        alignments: dict[str, tuple[list[float], float, float] | None] = {}
        for source in all_sources():
            if source.document_column is None or (kinds and source.kind not in kinds):
                continue
            for row in await self.repo.rows_on_documents(source, document.project_id, sorted(older)):
                bucket = source.status_bucket(row)
                if state in ("open", "closed") and bucket != state:
                    continue
                anchor = source.read_anchor(row) or {}
                sheet = anchor.get("sheet") or {}
                if int(sheet.get("page") or 1) != page or sheet.get("x") is None or sheet.get("y") is None:
                    continue
                src_doc = str(sheet.get("document_id"))
                x, y, region = float(sheet["x"]), float(sheet["y"]), sheet.get("region")
                mapping = "same"
                if src_doc != str(document.id):
                    if src_doc not in alignments:
                        alignments[src_doc] = await self.repo.alignment(document.project_id, src_doc, str(document.id))
                    align = alignments[src_doc]
                    if align is not None:
                        matrix, width, height = align
                        x, y, region = map_through_alignment(x, y, region, matrix=matrix, width=width, height=height)
                        mapping = "aligned"
                    else:
                        mapping = "unaligned"
                        out.unaligned += 1
                    out.carried_over += 1
                rid = str(row.id)
                out.pins.append(
                    SheetPin(
                        kind=source.kind,  # type: ignore[arg-type]
                        id=rid,
                        number=source.number(row),
                        title=str(getattr(row, source.title_attr, "") or ""),
                        status=getattr(row, source.status_attr, None),
                        status_bucket=bucket,  # type: ignore[arg-type]
                        priority=getattr(row, source.priority_attr, None) if source.priority_attr else None,
                        x=x,
                        y=y,
                        region=region,
                        markup_id=anchor.get("markup_id"),
                        source_document_id=src_doc,
                        raised_on_revision=sheet.get("revision_code") or labels.get(src_doc),
                        carried_over=src_doc != str(document.id),
                        mapping=mapping,  # type: ignore[arg-type]
                        record_link=source.record_route(rid),
                    )
                )
        return out

    # -- Model overlay -----------------------------------------------------

    async def _bcf_viewpoint_anchors(self, topics: list[Any]) -> dict[str, dict[str, Any]]:
        """Model anchors of BCF topics that have none stored, from their first viewpoint."""
        ids = [t.id for t in topics if getattr(t, "bim_model_id", None)]
        if not ids:
            return {}
        first = await self.repo.first_viewpoints(ids)
        out: dict[str, dict[str, Any]] = {}
        for topic in topics:
            vp = first.get(topic.id)
            if vp is None or not topic.bim_model_id:
                continue
            stable = [str(s) for s in (vp.element_stable_ids or [])]
            if not stable:
                comps = vp.components or {}
                stable = [str(s) for s in comps.get("selection") or []]
            if stable:
                out[str(topic.id)] = {
                    "model": {"bim_model_id": str(topic.bim_model_id), "element_stable_ids": stable},
                    "origin": "model_selection",
                }
        return out

    async def model_markers(
        self,
        bim_model: Any,  # noqa: ANN401 - ORM row
        *,
        kinds: set[str] | None = None,
        state: str | None = None,
    ) -> ModelMarkersResponse:
        """Issue markers of every type in one model, at their elements' bounding box centres."""
        model_id = str(bim_model.id)
        found: list[tuple[AnchorSource, Any, dict[str, Any]]] = []
        for source in all_sources():
            if kinds and source.kind not in kinds:
                continue
            rows = await self.repo.rows_with_model_anchor(source, bim_model.project_id, model_id)
            fallback = await self._bcf_viewpoint_anchors(rows) if source.kind == "bcf" else {}
            for row in rows:
                anchor = source.read_anchor(row) or fallback.get(str(row.id))
                model = (anchor or {}).get("model") or {}
                if str(model.get("bim_model_id")) != model_id:
                    continue
                if state in ("open", "closed") and source.status_bucket(row) != state:
                    continue
                found.append((source, row, anchor or {}))
        wanted = {str(s) for _, _, a in found for s in a["model"].get("element_stable_ids") or []}
        elements = await self.repo.elements_by_stable_id(bim_model.id, sorted(wanted))
        out = ModelMarkersResponse(bim_model_id=model_id)
        for source, row, anchor in found:
            model = anchor["model"]
            stable = [str(s) for s in model.get("element_stable_ids") or []]
            present = [elements[s] for s in stable if s in elements]
            rid = str(row.id)
            out.markers.append(
                ModelMarker(
                    kind=source.kind,  # type: ignore[arg-type]
                    id=rid,
                    number=source.number(row),
                    title=str(getattr(row, source.title_attr, "") or ""),
                    status=getattr(row, source.status_attr, None),
                    status_bucket=source.status_bucket(row),  # type: ignore[arg-type]
                    centre=centre_of([b for b in (bbox_of(e.bounding_box) for e in present) if b]),
                    element_ids=[str(e.id) for e in present],
                    missing_element_ids=[s for s in stable if s not in elements],
                    camera=model.get("camera"),
                    record_link=source.record_route(rid),
                    sheet_link=sheet_link(source.kind, rid, anchor.get("sheet")),
                )
            )
        return out

    # -- Events ------------------------------------------------------------

    def _announce(
        self,
        event: str,
        source: AnchorSource,
        row: Any,  # noqa: ANN401 - ORM row
        anchor: dict[str, Any],
        user_id: str | None,
    ) -> None:
        sheet = anchor.get("sheet") or {}
        model = anchor.get("model") or {}
        publish_after_commit(
            self.session,
            event,
            {
                "kind": source.kind,
                "record_id": str(row.id),
                "project_id": str(row.project_id),
                "document_id": sheet.get("document_id"),
                "page": sheet.get("page"),
                "file_version_id": sheet.get("file_version_id"),
                "bim_model_id": model.get("bim_model_id"),
                "element_count": len(model.get("element_stable_ids") or []),
                "markup_id": anchor.get("markup_id"),
                "origin": anchor.get("origin"),
                "user_id": user_id,
            },
            source_module=SOURCE_MODULE,
        )


def _bcf_camera(camera: dict[str, Any] | None) -> tuple[dict[str, float], dict[str, float]] | None:
    """BCF view point and direction (canonical Z-up) from a viewer camera (Y-up)."""
    if not isinstance(camera, dict):
        return None
    try:
        pos, tgt = camera["position"], camera["target"]
        p = (float(pos["x"]), float(pos["y"]), float(pos["z"]))
        t = (float(tgt["x"]), float(tgt["y"]), float(tgt["z"]))
    except (KeyError, TypeError, ValueError):
        return None
    d = (t[0] - p[0], t[1] - p[1], t[2] - p[2])
    n = math.sqrt(sum(v * v for v in d)) or 1.0
    # Viewer (x, y, z) is canonical (x, z, -y): back to canonical is (x, -z, y).
    return (
        {"x": p[0], "y": -p[2], "z": p[1]},
        {"x": d[0] / n, "y": -d[2] / n, "z": d[1] / n},
    )


__all__ = [
    "EVENT_CREATED",
    "EVENT_REMOVED",
    "EVENT_UPDATED",
    "IssueAnchorService",
    "bbox_of",
    "centre_of",
    "map_through_alignment",
    "sheet_from_markup_geometry",
]
