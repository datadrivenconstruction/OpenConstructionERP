# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request business logic: workflow, creation from clash / BCF / markup, register, auto-resolve."""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.validation.quality_rules import gate_rule_set, warning_findings
from app.modules.openings.models import OpeningRequest, OpeningSettings
from app.modules.openings.presets import effective_preset, list_presets
from app.modules.openings.repository import OpeningRepository
from app.modules.openings.schemas import (
    OpeningCreate,
    OpeningFromBcf,
    OpeningFromClash,
    OpeningFromMarkup,
    OpeningSettingsUpdate,
    OpeningUpdate,
)
from app.modules.openings.validators import OPENINGS_RULE_SET

logger = logging.getLogger(__name__)

SOURCE_MODULE = "openings"
ENTITY_TYPE = "opening_request"

TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"submitted", "withdrawn"}),
    "submitted": frozenset({"under_review", "draft", "withdrawn"}),
    "under_review": frozenset({"approved", "approved_with_changes", "rejected"}),
    "approved": frozenset({"built"}),
    "approved_with_changes": frozenset({"built"}),
    "rejected": frozenset({"draft", "withdrawn"}),
    "built": frozenset({"verified"}),
    "verified": frozenset(),
    "withdrawn": frozenset(),
    "resolved": frozenset(),
}

#: Permission each target status needs on top of project access.
TRANSITION_PERMISSION: dict[str, str] = {
    "submitted": "openings.update",
    "draft": "openings.update",
    "withdrawn": "openings.update",
    "under_review": "openings.approve",
    "approved": "openings.approve",
    "approved_with_changes": "openings.approve",
    "rejected": "openings.approve",
    "built": "openings.verify",
    "verified": "openings.verify",
}

OPEN_STATUSES = frozenset({"draft", "submitted", "under_review", "rejected"})
AWAITING_DECISION = frozenset({"submitted", "under_review"})
APPROVED_STATUSES = frozenset({"approved", "approved_with_changes", "built", "verified"})
#: A request still undecided is closed as ``resolved`` when its clash disappears.
AUTO_RESOLVABLE = frozenset({"draft", "submitted", "under_review", "rejected"})
EDITABLE = frozenset({"draft", "submitted", "rejected"})

_EDIT_FIELDS = (
    "title",
    "description",
    "requesting_discipline",
    "host_discipline",
    "host_model_id",
    "host_element_id",
    "host_stable_id",
    "host_element_name",
    "host_element_type",
    "host_thickness_mm",
    "host_fire_rating",
    "penetrating_model_id",
    "penetrating_stable_id",
    "penetrating_element_name",
    "penetrating_system",
    "shape",
    "width_mm",
    "height_mm",
    "diameter_mm",
    "clearance_mm",
    "fire_rating_required",
    "seal_system",
    "sleeve_required",
    "firestop_required",
    "level",
    "elevation_m",
    "x",
    "y",
    "z",
    "document_id",
    "page",
    "sheet_x",
    "sheet_y",
    "reviewer_id",
    "due_date",
)

_HOST_WORDS = ("wall", "slab", "floor", "beam", "column", "roof", "ceiling", "foundation", "footing", "deck", "girder")
_HOST_DISCIPLINES = ("structural", "structure", "architectural", "architecture", "civil")
_SYSTEM_WORDS: tuple[tuple[str, str], ...] = (
    ("sprinkler", "sprinkler"),
    ("busbar", "busbar"),
    ("bus duct", "busbar"),
    ("cable tray", "cable_tray"),
    ("cabletray", "cable_tray"),
    ("tray", "cable_tray"),
    ("conduit", "conduit"),
    ("duct", "duct"),
    ("drain", "drainage"),
    ("sewer", "drainage"),
    ("gas", "gas"),
    ("pipe", "pipe"),
)
_ROUND_SYSTEMS = frozenset({"pipe", "conduit", "sprinkler", "drainage", "gas"})
_FIRE_KEYS = frozenset({"firerating", "fireresistance", "fireresistancerating", "feuerwiderstand", "fire_rating"})


def _now() -> datetime:
    return datetime.now(UTC)


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, date | datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _mm(metres: float | None) -> Decimal | None:
    if metres is None or metres <= 0:
        return None
    return Decimal(str(round(metres * 1000, 1)))


def _system_of(*texts: str | None) -> str:
    blob = " ".join(t for t in texts if t).lower()
    for word, system in _SYSTEM_WORDS:
        if word in blob:
            return system
    return "other"


def _host_score(element_type: str | None, name: str | None, discipline: str | None) -> int:
    blob = f"{element_type or ''} {name or ''}".lower()
    score = 2 if any(w in blob for w in _HOST_WORDS) else 0
    if (discipline or "").strip().lower() in _HOST_DISCIPLINES:
        score += 1
    if _system_of(element_type, name) != "other":
        score -= 2
    return score


def _fire_rating_of(properties: Any) -> str | None:
    """A fire rating written on the element, one property-set level deep."""
    if not isinstance(properties, dict):
        return None
    stack: list[dict] = [properties]
    stack.extend(v for v in properties.values() if isinstance(v, dict))
    for group in stack:
        for key, value in group.items():
            norm = str(key).replace(" ", "").replace("-", "").lower()
            if norm in _FIRE_KEYS and value not in (None, "", False):
                text = str(value).strip()
                if text and text.lower() not in ("none", "n/a", "-", "0"):
                    return text[:60]
    return None


def _extents(bbox: Any) -> tuple[float, float, float] | None:
    from app.modules.clash.service import _norm_bbox  # noqa: PLC0415 - one bbox dialect reader

    box = _norm_bbox(bbox)
    if box is None:
        return None
    return (box[3] - box[0], box[4] - box[1], box[5] - box[2])


def _host_thickness_mm(element_type: str | None, bbox: Any) -> Decimal | None:
    ext = _extents(bbox)
    if ext is None:
        return None
    if "beam" in (element_type or "").lower() or "girder" in (element_type or "").lower():
        return _mm(ext[2])
    return _mm(min(ext))


def _section_mm(bbox: Any) -> tuple[Decimal, Decimal] | None:
    """Cross-section (larger, smaller) of an elongated element; ``None`` when it is not clearly elongated."""
    ext = _extents(bbox)
    if ext is None:
        return None
    small, mid, long_ = sorted(ext)
    if long_ < mid * 1.5:
        return None
    big_mm, small_mm = _mm(mid), _mm(small)
    if big_mm is None or small_mm is None:
        return None
    return big_mm, small_mm


def _history_entry(
    opening: OpeningRequest,
    *,
    actor: str | None,
    action: str,
    from_status: str | None = None,
    to_status: str | None = None,
    changes: dict[str, list[Any]] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "rev": opening.revision,
        "ts": _now().isoformat(),
        "actor": actor,
        "action": action,
        "from_status": from_status,
        "to_status": to_status,
        "changes": changes or {},
        "note": note,
    }


def rule_state(opening: OpeningRequest | dict[str, Any]) -> dict[str, Any]:
    """The dict the ``openings`` rule set reads."""
    get = opening.get if isinstance(opening, dict) else (lambda k, d=None: getattr(opening, k, d))
    return {
        "id": str(get("id") or ""),
        "status": get("status"),
        "shape": get("shape") or "rect",
        "width_mm": get("width_mm"),
        "height_mm": get("height_mm"),
        "diameter_mm": get("diameter_mm"),
        "clearance_mm": get("clearance_mm"),
        "host_thickness_mm": get("host_thickness_mm"),
        "host_element_type": get("host_element_type"),
        "host_fire_rating": get("host_fire_rating"),
        "fire_rating_required": get("fire_rating_required"),
        "firestop_required": bool(get("firestop_required")),
        "decision_note": get("decision_note"),
        "due_date": _json_value(get("due_date")),
    }


class OpeningService:
    """Business logic for opening / penetration requests."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = OpeningRepository(session)

    # ── Lookup ─────────────────────────────────────────────────────────────

    async def get(self, opening_id: uuid.UUID) -> OpeningRequest:
        opening = await self.repo.get(opening_id)
        if opening is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opening request not found")
        return opening

    async def _project(self, project_id: uuid.UUID) -> Any:
        from app.modules.projects.models import Project  # noqa: PLC0415

        return await self.session.get(Project, project_id)

    async def settings_for(self, project_id: uuid.UUID) -> OpeningSettings | None:
        return await self.repo.get_settings(project_id)

    async def settings_view(self, project_id: uuid.UUID) -> dict[str, Any]:
        row = await self.repo.get_settings(project_id)
        project = await self._project(project_id)
        country = getattr(project, "country_code", None)
        return {
            "project_id": project_id,
            "number_prefix": row.number_prefix if row else "OPN",
            "preset": row.preset if row else None,
            "review_days": row.review_days if row else 10,
            "effective": effective_preset(
                row.preset if row else None,
                country,
                fire_rating_classes=row.fire_rating_classes if row else None,
                seal_systems=row.seal_systems if row else None,
            ),
            "presets": list_presets(),
        }

    async def update_settings(self, project_id: uuid.UUID, data: OpeningSettingsUpdate) -> dict[str, Any]:
        row = await self.repo.get_or_create_settings(project_id)
        if data.number_prefix is not None:
            row.number_prefix = data.number_prefix.upper()
        if data.preset is not None:
            row.preset = data.preset.strip().upper() or None
        if data.review_days is not None:
            row.review_days = data.review_days
        if data.reset_overrides:
            row.fire_rating_classes = None
            row.seal_systems = None
        if data.fire_rating_classes is not None:
            row.fire_rating_classes = [c for c in data.fire_rating_classes if c.get("code")]
        if data.seal_systems is not None:
            row.seal_systems = [c for c in data.seal_systems if c.get("code")]
        await self.session.flush()
        return await self.settings_view(project_id)

    # ── Rules ──────────────────────────────────────────────────────────────

    async def _gate(
        self,
        state: dict[str, Any],
        *,
        project_id: uuid.UUID,
        operation: str,
        before: dict[str, Any] | None = None,
        warnings_only: bool = False,
    ) -> list[dict[str, Any]]:
        report = await gate_rule_set(
            rule_set=OPENINGS_RULE_SET,
            data={"opening": state},
            target_type=ENTITY_TYPE,
            target_id=state.get("id") or "",
            project_id=project_id,
            operation=operation,
            subject="opening request",
            before={"opening": before} if before is not None else None,
            warnings_only=warnings_only,
        )
        return warning_findings(report)

    # ── Create ─────────────────────────────────────────────────────────────

    async def _insert(
        self,
        opening: OpeningRequest,
        *,
        user_id: str | None,
        note: str | None = None,
        system_created: bool = False,
    ) -> OpeningRequest:
        warnings = await self._gate(
            rule_state(opening), project_id=opening.project_id, operation="create", warnings_only=system_created
        )
        settings = await self.repo.get_settings(opening.project_id)
        opening.history = [
            _history_entry(opening, actor=user_id, action="created", to_status=opening.status, note=note)
        ]
        opening = await self.repo.create(opening, settings.number_prefix if settings else "OPN")
        opening.validation_warnings = warnings  # type: ignore[attr-defined]
        await self._link_source_file(opening, user_id)
        publish_after_commit(
            self.session,
            "openings.request.created",
            {
                "project_id": str(opening.project_id),
                "opening_id": str(opening.id),
                "number": opening.number,
                "title": opening.title,
                "status": opening.status,
                "source_kind": opening.source_kind,
                "source_id": opening.source_id,
                "host_stable_id": opening.host_stable_id,
                "level": opening.level,
                "created_by": user_id,
            },
            source_module=SOURCE_MODULE,
        )
        return opening

    async def _link_source_file(self, opening: OpeningRequest, user_id: str | None) -> None:
        """A request pinned on a sheet is linked from that document, so the document lists it."""
        if not opening.document_id:
            return
        try:
            from app.modules.file_references.schemas import FileReferenceCreate  # noqa: PLC0415
            from app.modules.file_references.service import create_reference  # noqa: PLC0415

            async with self.session.begin_nested():
                await create_reference(
                    self.session,
                    FileReferenceCreate(
                        project_id=opening.project_id,
                        file_kind="document",
                        file_id=str(opening.document_id),
                        target_type=ENTITY_TYPE,
                        target_id=str(opening.id),
                        relation="pinned_on",
                        target_label=opening.number,
                    ),
                    uuid.UUID(user_id) if user_id else None,
                )
        except Exception:  # noqa: BLE001 - a missing link never blocks the request
            logger.warning("openings: could not link %s to document %s", opening.id, opening.document_id)

    def _new(self, project_id: uuid.UUID, title: str, user_id: str | None, **fields: Any) -> OpeningRequest:
        values = {k: v for k, v in fields.items() if v is not None}
        return OpeningRequest(
            project_id=project_id,
            seq=0,
            number="",
            title=title[:500],
            status="draft",
            created_by=user_id,
            **values,
        )

    async def create(self, data: OpeningCreate, user_id: str | None) -> OpeningRequest:
        fields = data.model_dump(exclude={"project_id", "title", "metadata"}, exclude_none=True)
        opening = self._new(data.project_id, data.title, user_id, **fields)
        opening.metadata_ = dict(data.metadata or {})
        return await self._insert(opening, user_id=user_id)

    async def _element(self, element_id: Any) -> Any:
        from app.modules.bim_hub.models import BIMElement  # noqa: PLC0415

        try:
            return await self.session.get(BIMElement, uuid.UUID(str(element_id)))
        except (ValueError, TypeError):
            return None

    async def _elements_by_stable_id(self, project_id: uuid.UUID, stable_ids: list[str]) -> list[Any]:
        if not stable_ids:
            return []
        from app.modules.bim_hub.models import BIMElement, BIMModel  # noqa: PLC0415

        stmt = (
            select(BIMElement)
            .join(BIMModel, BIMModel.id == BIMElement.model_id)
            .where(BIMModel.project_id == project_id, BIMElement.stable_id.in_(stable_ids[:50]))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    def _host_fields(self, element: Any, *, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
        fb = fallback or {}
        if element is None:
            return {k: v for k, v in fb.items() if v not in (None, "")}
        etype = getattr(element, "element_type", None) or fb.get("host_element_type")
        return {
            "host_model_id": str(element.model_id),
            "host_element_id": str(element.id),
            "host_stable_id": element.stable_id,
            "host_element_name": (element.name or fb.get("host_element_name") or "")[:500] or None,
            "host_element_type": etype,
            "host_discipline": (element.discipline or fb.get("host_discipline") or "")[:64],
            "host_thickness_mm": _host_thickness_mm(etype, element.bounding_box),
            "host_fire_rating": _fire_rating_of(element.properties),
            "level": element.storey or fb.get("level"),
        }

    def _penetrating_fields(self, element: Any, *, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
        fb = fallback or {}
        name = getattr(element, "name", None) or fb.get("penetrating_element_name")
        etype = getattr(element, "element_type", None) or fb.get("element_type")
        out: dict[str, Any] = {
            "penetrating_model_id": str(element.model_id) if element is not None else fb.get("penetrating_model_id"),
            "penetrating_stable_id": element.stable_id if element is not None else fb.get("penetrating_stable_id"),
            "penetrating_element_name": (name or "")[:500] or None,
            "requesting_discipline": ((getattr(element, "discipline", None) or fb.get("requesting_discipline")) or "")[
                :64
            ],
            "penetrating_system": _system_of(etype, name, fb.get("system")),
        }
        section = _section_mm(getattr(element, "bounding_box", None)) if element is not None else None
        if section is not None:
            big, small = section
            if out["penetrating_system"] in _ROUND_SYSTEMS:
                out.update(shape="round", diameter_mm=big)
            else:
                out.update(shape="rect", width_mm=big, height_mm=small)
        return out

    async def _apply_fire_defaults(self, fields: dict[str, Any]) -> None:
        """A rated host asks for a firestop by default; the rating itself is left for a person to pick."""
        if fields.get("host_fire_rating"):
            fields.setdefault("firestop_required", True)

    async def create_from_clash(self, data: OpeningFromClash, user_id: str | None) -> tuple[OpeningRequest, bool]:
        """Create from a clash result; returns ``(request, created)``, reusing a live request on the same clash."""
        from app.modules.clash.models import ClashIssue, ClashResult, ClashRun  # noqa: PLC0415

        result = await self.session.get(ClashResult, data.result_id)
        if result is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clash result not found")
        run = await self.session.get(ClashRun, result.run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clash run not found")
        project_id = run.project_id
        issue = await self.session.get(ClashIssue, result.issue_id) if result.issue_id else None
        source_id = str(issue.id) if issue is not None else str(result.id)
        existing = await self.repo.find_by_source(project_id, "clash", source_id)
        if existing is not None:
            return existing, False

        sides = {
            "a": (
                result.a_element_id,
                result.a_stable_id,
                result.a_name,
                result.a_discipline,
                result.a_element_type,
                result.a_element_system,
                result.a_storey,
                result.a_model_id,
            ),
            "b": (
                result.b_element_id,
                result.b_stable_id,
                result.b_name,
                result.b_discipline,
                result.b_element_type,
                result.b_element_system,
                result.b_storey,
                result.b_model_id,
            ),
        }
        host_side = data.host_side
        if host_side is None:
            score_a = _host_score(result.a_element_type, result.a_name, result.a_discipline)
            score_b = _host_score(result.b_element_type, result.b_name, result.b_discipline)
            host_side = "b" if score_b > score_a else "a"
        pen_side = "b" if host_side == "a" else "a"
        h, p = sides[host_side], sides[pen_side]
        host_el = await self._element(h[0])
        pen_el = await self._element(p[0])
        host = self._host_fields(
            host_el,
            fallback={
                "host_model_id": str(h[7]),
                "host_element_id": str(h[0]),
                "host_stable_id": h[1],
                "host_element_name": h[2],
                "host_discipline": h[3],
                "host_element_type": h[4],
                "level": str(h[6]) if h[6] is not None else None,
            },
        )
        pen = self._penetrating_fields(
            pen_el,
            fallback={
                "penetrating_model_id": str(p[7]),
                "penetrating_stable_id": p[1],
                "penetrating_element_name": p[2],
                "requesting_discipline": p[3],
                "element_type": p[4],
                "system": p[5],
            },
        )
        if data.penetrating_system:
            pen["penetrating_system"] = data.penetrating_system
        fields = {**pen, **host, "x": result.cx, "y": result.cy, "z": result.cz}
        fields["elevation_m"] = Decimal(str(round(result.cz, 3)))
        await self._apply_fire_defaults(fields)
        number = issue.server_assigned_id if issue is not None and issue.server_assigned_id else None
        title = (
            data.title
            or f"{pen.get('penetrating_element_name') or p[2] or p[1]} / {host.get('host_element_name') or h[2] or h[1]}"
        )
        opening = self._new(
            project_id,
            title,
            user_id,
            description=(
                f"Raised from clash {number or result.id}: {result.clash_type}, "
                f"penetration {result.penetration_m * 1000:.0f} mm."
            ),
            source_kind="clash",
            source_id=source_id,
            clash_result_id=str(result.id),
            clash_issue_id=str(issue.id) if issue is not None else None,
            clash_signature_hash=(issue.signature_hash if issue is not None else result.signature_hash) or None,
            due_date=data.due_date,
            reviewer_id=data.reviewer_id,
            **fields,
        )
        opening.metadata_ = {
            "clash": {
                "run_id": str(run.id),
                "issue_number": number,
                "penetration_m": result.penetration_m,
                "clash_type": result.clash_type,
                "host_side": host_side,
            },
            "thickness_source": "bbox" if host.get("host_thickness_mm") is not None else None,
        }
        return await self._insert(opening, user_id=user_id, system_created=True), True

    async def create_from_bcf(self, data: OpeningFromBcf, user_id: str | None) -> tuple[OpeningRequest, bool]:
        from app.modules.bcf.models import BCFTopic  # noqa: PLC0415

        topic = await self.session.get(BCFTopic, data.topic_id)
        if topic is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BCF topic not found")
        existing = await self.repo.find_by_source(topic.project_id, "bcf", str(topic.id))
        if existing is not None:
            return existing, False
        stable_ids: list[str] = []
        point: dict[str, Any] = {}
        for vp in topic.viewpoints or []:
            stable_ids.extend(str(s) for s in (vp.element_stable_ids or []))
            stable_ids.extend(str(s) for s in ((vp.components or {}).get("selection") or []))
            cam = (vp.camera or {}).get("camera_view_point") if isinstance(vp.camera, dict) else None
            if not point and isinstance(cam, dict):
                point = cam
        elements = await self._elements_by_stable_id(topic.project_id, list(dict.fromkeys(stable_ids)))
        host_el = max(elements, key=lambda e: _host_score(e.element_type, e.name, e.discipline), default=None)
        pens = [e for e in elements if e is not host_el]
        fields: dict[str, Any] = {}
        if host_el is not None:
            fields.update(self._host_fields(host_el))
        if pens:
            fields.update(self._penetrating_fields(pens[0]))
        elif host_el is None:
            fields["penetrating_system"] = _system_of(topic.title, topic.description)
        if data.penetrating_system:
            fields["penetrating_system"] = data.penetrating_system
        await self._apply_fire_defaults(fields)
        opening = self._new(
            topic.project_id,
            topic.title or "BCF topic",
            user_id,
            description=topic.description or "",
            source_kind="bcf",
            source_id=str(topic.id),
            due_date=data.due_date or (topic.due_date.date() if topic.due_date else None),
            **fields,
        )
        opening.metadata_ = {"bcf": {"topic_guid": topic.guid, "camera_point": point or None}}
        return await self._insert(opening, user_id=user_id, system_created=True), True

    async def create_from_markup(self, data: OpeningFromMarkup, user_id: str | None) -> tuple[OpeningRequest, bool]:
        from app.modules.markups.models import Markup  # noqa: PLC0415

        markup = await self.session.get(Markup, data.markup_id)
        if markup is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Markup not found")
        existing = await self.repo.find_by_source(markup.project_id, "markup", str(markup.id))
        if existing is not None:
            return existing, False
        geometry = markup.geometry if isinstance(markup.geometry, dict) else {}
        sx, sy = _markup_point(geometry)
        text = (markup.text or markup.label or "").strip()
        opening = self._new(
            markup.project_id,
            text[:120] or f"Opening on sheet p.{markup.page}",
            user_id,
            description=text,
            source_kind="markup",
            source_id=str(markup.id),
            document_id=str(markup.document_id) if markup.document_id and _is_uuid(markup.document_id) else None,
            page=markup.page,
            sheet_x=sx,
            sheet_y=sy,
            penetrating_system=data.penetrating_system or _system_of(text),
            due_date=data.due_date,
        )
        opening.metadata_ = {"markup": {"type": markup.type, "geometry": geometry}}
        return await self._insert(opening, user_id=user_id, system_created=True), True

    # ── Edit / workflow ────────────────────────────────────────────────────

    async def update(self, opening_id: uuid.UUID, data: OpeningUpdate, user_id: str | None) -> OpeningRequest:
        opening = await self.get(opening_id)
        if opening.status not in EDITABLE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An opening request in status {opening.status!r} can no longer be edited",
            )
        incoming = data.model_dump(exclude_unset=True, exclude={"note"})
        before = rule_state(opening)
        changes: dict[str, list[Any]] = {}
        for name in _EDIT_FIELDS:
            if name not in incoming:
                continue
            value = incoming[name]
            if name == "title" and not value:
                continue
            old = getattr(opening, name)
            if old != value:
                changes[name] = [_json_value(old), _json_value(value)]
        if not changes:
            opening.validation_warnings = []  # type: ignore[attr-defined]
            return opening
        after = {**before, **{k: incoming[k] for k in changes if k in before}}
        warnings = await self._gate(after, project_id=opening.project_id, operation="update", before=before)
        for name in changes:
            setattr(opening, name, incoming[name])
        opening.revision = (opening.revision or 0) + 1
        opening.history = [
            *(opening.history or []),
            _history_entry(opening, actor=user_id, action="edited", changes=changes, note=data.note),
        ]
        await self.session.flush()
        opening.validation_warnings = warnings  # type: ignore[attr-defined]
        return opening

    async def transition(
        self, opening_id: uuid.UUID, to_status: str, *, user_id: str | None, note: str | None = None
    ) -> OpeningRequest:
        opening = await self.get(opening_id)
        current = opening.status
        if to_status not in TRANSITIONS.get(current, frozenset()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot move an opening request from {current!r} to {to_status!r}",
            )
        now = _now()
        state = {**rule_state(opening), "status": to_status}
        if to_status in ("approved", "approved_with_changes", "rejected"):
            state["decision_note"] = note or opening.decision_note
        warnings = await self._gate(state, project_id=opening.project_id, operation=f"transition:{to_status}")
        if to_status == "submitted":
            opening.submitted_at = now
            if opening.due_date is None:
                settings = await self.repo.get_settings(opening.project_id)
                opening.due_date = (now + timedelta(days=settings.review_days if settings else 10)).date()
        elif to_status in ("approved", "approved_with_changes", "rejected"):
            opening.decided_at = now
            opening.decided_by = user_id
            opening.decision_note = note or opening.decision_note
        elif to_status == "draft":
            opening.revision = (opening.revision or 0) + 1
            opening.decided_at = None
        elif to_status == "built":
            opening.built_at = now
        elif to_status == "verified":
            opening.verified_at = now
            opening.verified_by = user_id
        opening.status = to_status
        opening.history = [
            *(opening.history or []),
            _history_entry(
                opening, actor=user_id, action="status", from_status=current, to_status=to_status, note=note
            ),
        ]
        await self.session.flush()
        if to_status == "built" and (
            opening.firestop_required or opening.sleeve_required or opening.fire_rating_required
        ):
            await self.handoff(opening, "inspection", user_id=user_id)
        await self._notify_transition(opening, current, to_status, user_id)
        publish_after_commit(
            self.session,
            "openings.request.status_changed",
            {
                "project_id": str(opening.project_id),
                "opening_id": str(opening.id),
                "number": opening.number,
                "from_status": current,
                "to_status": to_status,
                "actor": user_id,
                "reviewer_id": opening.reviewer_id,
                "created_by": opening.created_by,
            },
            source_module=SOURCE_MODULE,
        )
        opening.validation_warnings = warnings  # type: ignore[attr-defined]
        return opening

    async def _notify_transition(
        self, opening: OpeningRequest, current: str, to_status: str, actor: str | None
    ) -> None:
        """Submission tells the reviewer (else the project owner); a decision tells the requester."""
        recipients: list[str] = []
        if to_status == "submitted":
            if opening.reviewer_id:
                recipients.append(opening.reviewer_id)
            else:
                project = await self._project(opening.project_id)
                if project is not None and project.owner_id:
                    recipients.append(str(project.owner_id))
            title_key, body_key, kind = (
                "notification.opening_submitted_title",
                "notification.opening_submitted_body",
                "info",
            )
        elif to_status in ("approved", "approved_with_changes", "rejected"):
            if opening.created_by:
                recipients.append(opening.created_by)
            title_key, body_key = f"notification.opening_{to_status}_title", "notification.opening_decided_body"
            kind = "warning" if to_status == "rejected" else "success"
        else:
            return
        recipients = [r for r in dict.fromkeys(recipients) if r and r != actor]
        if not recipients:
            return
        try:
            from app.modules.notifications.service import NotificationService  # noqa: PLC0415

            svc = NotificationService(self.session)
            async with self.session.begin_nested():
                for uid in recipients:
                    await svc.create(
                        user_id=uid,
                        notification_type=kind,
                        title_key=title_key,
                        entity_type=ENTITY_TYPE,
                        entity_id=str(opening.id),
                        body_key=body_key,
                        body_context={
                            "number": opening.number,
                            "title": opening.title[:200],
                            "due_date": opening.due_date.isoformat() if opening.due_date else "-",
                        },
                        action_url=f"/openings/{opening.id}",
                    )
        except Exception:  # noqa: BLE001 - a notification never fails the workflow
            logger.exception("openings: notification failed for %s", opening.number)

    async def delete(self, opening_id: uuid.UUID) -> None:
        opening = await self.get(opening_id)
        if opening.status != "draft":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only a draft opening request can be deleted; withdraw it instead",
            )
        await self.repo.delete(opening)

    # ── Site hand-off ──────────────────────────────────────────────────────

    async def handoff(self, opening: OpeningRequest, target: str, *, user_id: str | None) -> OpeningRequest:
        """Create the site item that verifies the opening and its seal. Idempotent per target."""
        if opening.status not in ("approved", "approved_with_changes", "built", "verified"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Only an approved opening can be handed to site"
            )
        location = " / ".join(p for p in (opening.level, opening.host_element_name) if p) or None
        size = _size_text(opening)
        if target == "inspection":
            if opening.inspection_id:
                return opening
            from app.modules.inspections.models import QualityInspection  # noqa: PLC0415
            from app.modules.inspections.repository import InspectionRepository  # noqa: PLC0415

            inspection = QualityInspection(
                project_id=opening.project_id,
                inspection_number="",
                inspection_type="fire_stopping" if opening.firestop_required else "general",
                title=f"{opening.number}: opening and seal check"[:500],
                description=opening.title,
                location=location,
                status="scheduled",
                checklist_data=_checklist(opening, size),
                created_by=user_id,
                metadata_={
                    "source_module": SOURCE_MODULE,
                    "opening_id": str(opening.id),
                    "title_key": "openings.inspection.title",
                },
            )
            inspection = await InspectionRepository(self.session).create(inspection)
            opening.inspection_id = str(inspection.id)
        else:
            if opening.punch_item_id:
                return opening
            from app.modules.punchlist.models import PunchItem  # noqa: PLC0415

            item = PunchItem(
                project_id=opening.project_id,
                title=f"{opening.number}: {opening.title}"[:255],
                description=f"{size}. {opening.seal_system or ''}".strip(),
                priority="high" if opening.fire_rating_required else "medium",
                status="open",
                category="firestop" if opening.firestop_required else "opening",
                document_id=opening.document_id,
                page=opening.page,
                location_x=opening.sheet_x,
                location_y=opening.sheet_y,
                area=opening.level,
                asset_kind="bim_element" if opening.host_stable_id else None,
                asset_ref=opening.host_stable_id,
                asset_label=(opening.host_element_name or None) and opening.host_element_name[:255],
                created_by=user_id,
                metadata_={"source_module": SOURCE_MODULE, "opening_id": str(opening.id)},
            )
            self.session.add(item)
            await self.session.flush()
            opening.punch_item_id = str(item.id)
        opening.history = [
            *(opening.history or []),
            _history_entry(opening, actor=user_id, action=f"handoff:{target}"),
        ]
        await self.session.flush()
        publish_after_commit(
            self.session,
            "openings.request.handed_to_site",
            {
                "project_id": str(opening.project_id),
                "opening_id": str(opening.id),
                "target": target,
                "inspection_id": opening.inspection_id,
                "punch_item_id": opening.punch_item_id,
            },
            source_module=SOURCE_MODULE,
        )
        return opening

    # ── Register / KPIs ────────────────────────────────────────────────────

    async def stats(self, project_id: uuid.UUID, today: date | None = None) -> dict[str, Any]:
        rows = await self.repo.all_for_project(project_id)
        day = today or _now().date()
        by_status = Counter(r.status for r in rows)
        by_level = Counter((r.level or "") for r in rows if r.status in APPROVED_STATUSES)
        waits = [
            (r.decided_at - r.submitted_at).total_seconds() / 86400
            for r in rows
            if r.status in APPROVED_STATUSES and r.decided_at and r.submitted_at
        ]
        return {
            "total": len(rows),
            "open": sum(by_status[s] for s in OPEN_STATUSES),
            "awaiting_decision": sum(by_status[s] for s in AWAITING_DECISION),
            "overdue": sum(1 for r in rows if r.status in AWAITING_DECISION and r.due_date and r.due_date < day),
            "approved": sum(by_status[s] for s in ("approved", "approved_with_changes")),
            "rejected": by_status["rejected"],
            "built": by_status["built"],
            "verified": by_status["verified"],
            "avg_approval_days": round(sum(waits) / len(waits), 1) if waits else None,
            "by_status": dict(by_status),
            "by_level": dict(by_level),
        }

    async def approved_register(self, project_id: uuid.UUID) -> list[OpeningRequest]:
        rows = await self.repo.all_for_project(project_id, statuses=sorted(APPROVED_STATUSES))
        return sorted(rows, key=lambda r: ((r.level or "~"), (r.host_element_name or r.host_stable_id or "~"), r.seq))

    async def file_register_to_cde(
        self, project_id: uuid.UUID, content: bytes, filename: str, user_id: str, rows: list[OpeningRequest]
    ) -> Any:
        """Store the register workbook as a project document (a new revision on repeat) and link each opening."""
        import io  # noqa: PLC0415

        from starlette.datastructures import UploadFile  # noqa: PLC0415

        from app.modules.documents.models import Document  # noqa: PLC0415
        from app.modules.documents.service import DocumentService  # noqa: PLC0415
        from app.modules.file_references.schemas import FileReferenceCreate  # noqa: PLC0415
        from app.modules.file_references.service import create_reference  # noqa: PLC0415

        svc = DocumentService(self.session)
        candidates = (
            (
                await self.session.execute(
                    select(Document).where(Document.project_id == project_id, Document.name == filename)
                )
            )
            .scalars()
            .all()
        )
        existing = next(
            (d for d in candidates if isinstance(d.metadata_, dict) and d.metadata_.get("openings_register")), None
        )
        upload = UploadFile(file=io.BytesIO(content), filename=filename)
        if existing is None:
            doc = await svc.upload_document(project_id, upload, "other", user_id)
        else:
            doc = await svc.upload_document_revision(existing.id, upload, user_id, notes="Opening register")
        doc.metadata_ = {**(doc.metadata_ or {}), "openings_register": True, "count": len(rows)}
        doc.description = "Approved opening register"
        await self.session.flush()
        actor = uuid.UUID(user_id) if user_id and _is_uuid(user_id) else None
        for row in rows:
            await create_reference(
                self.session,
                FileReferenceCreate(
                    project_id=project_id,
                    file_kind="document",
                    file_id=str(doc.id),
                    target_type=ENTITY_TYPE,
                    target_id=str(row.id),
                    relation="register",
                    target_label=row.number,
                ),
                actor,
            )
        publish_after_commit(
            self.session,
            "openings.register.filed",
            {"project_id": str(project_id), "document_id": str(doc.id), "count": len(rows)},
            source_module=SOURCE_MODULE,
        )
        return doc


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
    except (ValueError, TypeError):
        return False
    return True


def _markup_point(geometry: dict[str, Any]) -> tuple[float | None, float | None]:
    """A normalised (0..1) page point from a markup geometry, when it carries one."""
    candidates: list[Any] = []
    if "x" in geometry and "y" in geometry:
        candidates.append((geometry.get("x"), geometry.get("y")))
    points = geometry.get("points")
    if isinstance(points, list) and points:
        first = points[0]
        if isinstance(first, dict):
            candidates.append((first.get("x"), first.get("y")))
        elif isinstance(first, list | tuple) and len(first) >= 2:
            candidates.append((first[0], first[1]))
    for x, y in candidates:
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError):
            continue
        if 0 <= fx <= 1 and 0 <= fy <= 1:
            return fx, fy
    return None, None


def _size_text(opening: OpeningRequest) -> str:
    def n(v: Decimal | None) -> str:
        return format(v.normalize(), "f") if v is not None else "?"

    if opening.shape == "round":
        size = f"Ø{n(opening.diameter_mm)} mm"
    else:
        size = f"{n(opening.width_mm)} x {n(opening.height_mm)} mm"
    if opening.fire_rating_required:
        size += f", {opening.fire_rating_required}"
    return size


def _checklist(opening: OpeningRequest, size: str) -> list[dict[str, Any]]:
    def line(key: str, question: str, note: str = "", critical: bool = True) -> dict[str, Any]:
        return {
            "id": key,
            "category": "openings",
            "question": question,
            "question_key": f"openings.inspection.{key}",
            "response_type": "yes_no",
            "response": None,
            "notes": note,
            "critical": critical,
        }

    items = [
        line("position", "Opening is at the approved position and level", opening.level or ""),
        line("size", "Opening size matches the approved size", size),
    ]
    if opening.sleeve_required:
        items.append(line("sleeve", "Sleeve is installed and fixed"))
    if opening.firestop_required or opening.fire_rating_required:
        items.append(
            line(
                "seal",
                "Penetration seal is installed as the approved system",
                " / ".join(p for p in (opening.fire_rating_required, opening.seal_system) if p),
            )
        )
        items.append(line("label", "Seal is labelled with system and rating", critical=False))
    return items


async def auto_resolve_for_run(session: AsyncSession, project_id: uuid.UUID, run_id: uuid.UUID | str) -> list[str]:
    """Close requests whose clash disappeared in ``run_id``; returns the ids touched.

    Undecided requests move to ``resolved``. Approved, built or verified requests keep their
    status (they stay in the register) and are stamped with the run that no longer sees the clash.
    """
    from app.modules.clash.models import ClashIssue  # noqa: PLC0415

    repo = OpeningRepository(session)
    touched: list[str] = []
    rows = await repo.linked_to_clash_issues(project_id)
    if not rows:
        return touched
    issue_ids = []
    for r in rows:
        try:
            issue_ids.append(uuid.UUID(str(r.clash_issue_id)))
        except (ValueError, TypeError):
            continue
    issues = {
        str(i.id): i
        for i in (await session.execute(select(ClashIssue).where(ClashIssue.id.in_(issue_ids)))).scalars().all()
    }
    now = _now()
    for opening in rows:
        if opening.clash_resolved_at is not None or opening.status in ("withdrawn", "resolved"):
            continue
        issue = issues.get(str(opening.clash_issue_id))
        if issue is None or issue.status not in ("resolved", "archived"):
            continue
        if issue.resolved_run_id is not None and str(issue.resolved_run_id) != str(run_id):
            # Resolved by an earlier run that this request already missed; still close it now.
            pass
        opening.clash_resolved_at = now
        opening.clash_resolved_run_id = str(run_id)
        previous = opening.status
        if previous in AUTO_RESOLVABLE:
            opening.status = "resolved"
        opening.history = [
            *(opening.history or []),
            _history_entry(
                opening,
                actor=None,
                action="clash_resolved",
                from_status=previous,
                to_status=opening.status,
                note=f"clash run {run_id}",
            ),
        ]
        touched.append(str(opening.id))
        publish_after_commit(
            session,
            "openings.request.clash_resolved",
            {
                "project_id": str(project_id),
                "opening_id": str(opening.id),
                "number": opening.number,
                "run_id": str(run_id),
                "from_status": previous,
                "to_status": opening.status,
            },
            source_module=SOURCE_MODULE,
        )
    await session.flush()
    return touched
