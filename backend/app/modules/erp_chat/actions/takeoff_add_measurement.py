# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``takeoff.add_measurement`` - an agent proposes a measurement on a sheet, a person adds it.

Mirrors ``POST /api/v1/takeoff/measurements/``: permission ``takeoff.create`` and access to the
project for the person applying, then ``TakeoffService.create_measurement``, which derives the value
from the geometry itself. The agent supplies shapes, never results: the number on the card is
computed here from the points and the sheet's scale (the stored page scale, or the one the agent
read and the card says so). The row it creates is ``source="mcp_agent"``, carries the proposal's
confidence and its origin record (who proposed it, on what evidence, who approved it), and is
confirmed on creation because the person approving it is the review.

Undo deletes the measurement while it still holds exactly what was applied.
"""

from __future__ import annotations

import math
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy import select

from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions._common import resolve_project
from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    ActionDraft,
    ActionEntityRef,
    ActionNotFoundError,
    ActionSpec,
    ActionValidationError,
    AppliedResult,
    FieldErrors,
    coerce_uuid,
    decimal_str,
    make_field,
    make_note,
    parse_text,
    same_value,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

MEASURE_TYPES: tuple[str, ...] = ("distance", "polyline", "area", "volume", "count")
MIN_POINTS = {"distance": 2, "polyline": 2, "area": 3, "volume": 3, "count": 1}
MAX_POINTS = 2000
AGENT_SOURCE = "mcp_agent"
_TRACKED: tuple[str, ...] = (
    "group_name",
    "annotation",
    "measurement_value",
    "count_value",
    "volume",
    "linked_boq_position_id",
)
_LINEAR_UNIT_TO_AREA = {"m": "m2", "ft": "ft2", "in": "in2", "mm": "mm2", "cm": "cm2", "yd": "yd2"}
_LINEAR_UNIT_TO_VOLUME = {"m": "m3", "ft": "ft3", "in": "in3", "mm": "mm3", "cm": "cm3", "yd": "yd3"}


def sheet_url(document_id: Any, page: int, measurement_id: Any | None = None) -> str:
    """Deep link the takeoff viewer opens at the sheet, page and measurement."""
    url = f"/takeoff?tab=measurements&doc={document_id}&page={page}"
    return f"{url}&measurementId={measurement_id}" if measurement_id else url


def _unit_for(mtype: str, linear: str) -> str:
    if mtype == "count":
        return "pcs"
    if mtype == "area":
        return _LINEAR_UNIT_TO_AREA.get(linear, f"{linear}2")
    if mtype == "volume":
        return _LINEAR_UNIT_TO_VOLUME.get(linear, f"{linear}3")
    return linear


def stored_scale(page_scales: dict[str, Any] | None, page: int) -> tuple[float, str] | None:
    """``(pixels per unit, unit label)`` the sheet stores for ``page``: its own entry, else the sheet default."""
    if not isinstance(page_scales, dict):
        return None
    by_page = page_scales.get("byPage")
    entry = by_page.get(str(page)) if isinstance(by_page, dict) else None
    for candidate in (entry, page_scales.get("defaultScale")):
        if isinstance(candidate, dict):
            ppu = candidate.get("pixelsPerUnit")
            try:
                value = float(ppu)
            except (TypeError, ValueError):
                continue
            if value > 0 and math.isfinite(value):
                return value, str(candidate.get("unitLabel") or "m")
    return None


def _clean_points(raw: Any, mtype: str, errors: FieldErrors) -> list[dict[str, float]]:
    if not isinstance(raw, list):
        errors.add("points", "required")
        return []
    points: list[dict[str, float]] = []
    for item in raw[: MAX_POINTS + 1]:
        try:
            x, y = float(item["x"]), float(item["y"])
        except (KeyError, TypeError, ValueError):
            errors.add("points", "bad_geometry")
            return []
        if not (math.isfinite(x) and math.isfinite(y)):
            errors.add("points", "bad_geometry")
            return []
        points.append({"x": x, "y": y})
    if len(points) > MAX_POINTS or len(points) < MIN_POINTS[mtype]:
        errors.add("points", "bad_geometry")
        return []
    return points


class TakeoffAddMeasurementSpec(ActionSpec):
    """Propose one measurement on a takeoff sheet."""

    action_type: ClassVar[str] = "takeoff.add_measurement"
    tool_name: ClassVar[str] = "propose_measurement"
    tool_description: ClassVar[str] = (
        "Propose one takeoff measurement on a sheet page: a length (distance, polyline), an area, a volume "
        "(area times depth) or a count. Give the shape as points in the sheet's page coordinates, the way "
        "get_takeoff_sheet describes them; the value is computed on the server from the points and the sheet's "
        "scale, never taken from you. A sheet without a stored scale needs scale_pixels_per_unit (read it "
        "off the sheet and cite the quote). Mark openings (doors, windows) with is_deduction."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID."},
        "document_id": {"type": "string", "description": "Takeoff sheet id (see list_takeoff_sheets)."},
        "page": {"type": "integer", "minimum": 1, "description": "1-based page of the sheet."},
        "type": {"type": "string", "enum": list(MEASURE_TYPES)},
        "points": {
            "type": "array",
            "maxItems": MAX_POINTS,
            "items": {
                "type": "object",
                "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                "required": ["x", "y"],
            },
            "description": "Vertices in page coordinates. At least 2 for lengths, 3 for areas and volumes.",
        },
        "group_name": {
            "type": "string",
            "maxLength": 100,
            "description": "Group the quantity belongs to, e.g. 'External walls'.",
        },
        "annotation": {"type": "string", "maxLength": 500, "description": "Short label shown on the sheet."},
        "count_value": {
            "type": "integer",
            "minimum": 0,
            "description": "For a count: how many. Defaults to the number of points.",
        },
        "depth": {
            "type": "number",
            "exclusiveMinimum": 0,
            "description": "For a volume: depth in the sheet's unit. Cite where you read it.",
        },
        "is_deduction": {"type": "boolean", "description": "An opening subtracted from its group's area."},
        "scale_pixels_per_unit": {
            "type": "number",
            "exclusiveMinimum": 0,
            "description": "Only when the sheet has no stored scale: page units per metre (or per foot).",
        },
        "scale_unit": {
            "type": "string",
            "enum": ["m", "ft"],
            "description": "Unit of scale_pixels_per_unit; default m.",
        },
    }
    required_args: ClassVar[tuple[str, ...]] = ("project_id", "document_id", "type", "points")
    entity_type: ClassVar[str] = "takeoff_measurement"
    apply_permissions: ClassVar[tuple[str, ...]] = ("takeoff.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("takeoff.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_takeoff",)
    mcp_stage: ClassVar[str] = "measure"

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.takeoff.models import TakeoffDocument
        from app.modules.takeoff.service import recompute_measurement_value, recompute_volume_value

        project = await resolve_project(ctx, args)
        errors = FieldErrors()
        mtype = str(args.get("type") or "").strip().lower()
        if mtype not in MEASURE_TYPES:
            errors.add("type", "invalid_option")
            errors.raise_if_any()
        doc_id = coerce_uuid(args.get("document_id"))
        doc = await ctx.session.get(TakeoffDocument, doc_id) if doc_id else None
        if doc is None or doc.project_id != project.id:
            raise ActionNotFoundError(code="sheet_not_found")
        try:
            page = int(args.get("page") or 1)
        except (TypeError, ValueError):
            page = 0
        if page < 1 or (doc.pages and page > int(doc.pages)):
            raise ActionValidationError(code="page_out_of_range")
        points = _clean_points(args.get("points"), mtype, errors)
        group = parse_text(args, "group_name", errors, max_length=100) or "General"
        annotation = parse_text(args, "annotation", errors, max_length=500)
        errors.raise_if_any()

        scale = stored_scale(doc.page_scales, page)
        notes = []
        if scale is not None:
            ppu, linear = scale
            scale_source = "inherited"
            notes.append(make_note("scale_from_sheet", field_key="scale"))
        else:
            ppu_raw = args.get("scale_pixels_per_unit")
            try:
                ppu = float(ppu_raw) if ppu_raw not in (None, "") else 0.0
            except (TypeError, ValueError):
                ppu = 0.0
            linear = str(args.get("scale_unit") or "m")
            if linear not in ("m", "ft"):
                linear = "m"
            if mtype != "count" and not (ppu > 0 and math.isfinite(ppu)):
                raise ActionValidationError(code="scale_missing")
            scale_source = "vision_read"
            if mtype != "count":
                notes.append(make_note("scale_from_agent", field_key="scale", tone="warning"))

        count_value: int | None = None
        if mtype == "count":
            raw_count = args.get("count_value")
            count_value = int(raw_count) if raw_count not in (None, "") else len(points)
            if count_value < 0:
                errors.add("count_value", "negative")
                errors.raise_if_any()
        depth = None
        if mtype == "volume":
            try:
                depth = float(args.get("depth"))
            except (TypeError, ValueError):
                depth = 0.0
            if not (depth > 0 and math.isfinite(depth)):
                errors.add("depth", "required")
                errors.raise_if_any()
        is_deduction = bool(args.get("is_deduction")) and mtype == "area"

        base = recompute_measurement_value(
            measurement_type=mtype,
            points=points,
            scale_pixels_per_unit=ppu or None,
            count_value=count_value,
            client_value=None,
        )
        volume = (
            recompute_volume_value(
                measurement_type=mtype,
                points=points,
                scale_pixels_per_unit=ppu or None,
                depth=depth,
                client_volume=None,
            )
            if mtype == "volume"
            else None
        )
        shown = volume if mtype == "volume" else base
        if shown is None or not math.isfinite(float(shown)):
            raise ActionValidationError(code="bad_geometry")
        unit = _unit_for(mtype, linear)
        value = Decimal(str(round(float(shown), 6)))

        payload: dict[str, Any] = {
            "project_id": str(project.id),
            "document_id": str(doc.id),
            "page": page,
            "type": mtype,
            "points": points,
            "group_name": group,
            "annotation": annotation,
            "count_value": count_value,
            "depth": depth,
            "is_deduction": is_deduction,
            "scale_pixels_per_unit": ppu or None,
            "scale_unit": linear,
            "scale_source": scale_source,
        }
        fields = [
            make_field("sheet", "ref", {"id": str(doc.id), "label": doc.filename, "url": sheet_url(doc.id, page)}),
            make_field("page", "number", page),
            make_field("measurement_type", "text", mtype),
            make_field("group_name", "text", group, editable=True),
            make_field("measured_value", "number", decimal_str(value), unit=unit),
            make_field("annotation", "text", annotation, editable=True),
        ]
        if mtype == "volume":
            fields.append(make_field("depth", "number", depth, unit=linear))
        if is_deduction:
            fields.append(make_field("is_deduction", "text", "yes"))
        if ppu:
            fields.append(make_field("scale", "text", f"{ppu:g} per {linear}"))
        return ActionDraft(
            payload=payload,
            fields=fields,
            project_id=project.id,
            subtitle=f"{doc.filename} p.{page}",
            target=ActionEntityRef(
                entity_type="takeoff_sheet", entity_id=str(doc.id), label=doc.filename, url=sheet_url(doc.id, page)
            ),
            notes=notes,
        )

    def edit_view(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {k: payload.get(k) for k in ("group_name", "annotation")}

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionConflictError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.takeoff.schemas import PointSchema, TakeoffMeasurementCreate
        from app.modules.takeoff.service import TakeoffService

        p = draft.payload
        service = TakeoffService(ctx.session)
        mtype = p["type"]
        linear = p.get("scale_unit") or "m"
        data = TakeoffMeasurementCreate(
            project_id=uuid.UUID(p["project_id"]),
            document_id=p["document_id"],
            page=p["page"],
            type=mtype,
            group_name=p["group_name"],
            annotation=p.get("annotation"),
            points=[PointSchema(**pt) for pt in p["points"]],
            measurement_unit=_unit_for(mtype, linear)
            if mtype != "volume"
            else _LINEAR_UNIT_TO_AREA.get(linear, f"{linear}2"),
            depth=p.get("depth"),
            count_value=p.get("count_value"),
            scale_pixels_per_unit=p.get("scale_pixels_per_unit"),
            scale_source=p.get("scale_source"),
            is_deduction=bool(p.get("is_deduction")),
            metadata={
                "via": "mcp_agent",
                "ai_action_id": str(action.id),
                "requested_by": str(action.requested_by),
                "approved_by": str(ctx.user_id),
            },
        )
        row = await service.create_measurement(data, created_by=str(ctx.user_id))
        row.source = AGENT_SOURCE
        row.confidence = action.confidence
        row.review_status = "confirmed"
        row.origin = dict(action.provenance) if action.provenance else None
        await ctx.session.flush()
        state = await _read_state(ctx, row.id)
        return AppliedResult(
            entity_type="takeoff_measurement",
            entity_id=str(row.id),
            label=row.annotation or f"{row.group_name} ({mtype})",
            url=sheet_url(row.document_id, row.page, row.id),
            after_state=state or {},
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        if action.project_id is None:
            raise ActionConflictError(code="project_not_found")
        await ctx.require_project_access(action.project_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.takeoff.service import TakeoffService

        entity_id = coerce_uuid(action.applied_entity_id)
        applied = (action.result or {}).get("after_state") or {}
        current = await _read_state(ctx, entity_id) if entity_id else None
        if current is None:
            raise ActionConflictError(code="target_missing")
        if any(not same_value(current.get(k), applied.get(k)) for k in _TRACKED):
            raise ActionConflictError(code="changed_since_apply")
        await TakeoffService(ctx.session).delete_measurement(entity_id)
        return None

    def revert_hint_key(self, action: ChatAction) -> str | None:
        return f"{labels.REVERT_HINT_PREFIX}measurement_linked"


async def _read_state(ctx: ActionContext, measurement_id: uuid.UUID) -> dict[str, Any] | None:
    from app.modules.takeoff.models import TakeoffMeasurement as M

    columns = [getattr(M, k) for k in _TRACKED]
    row = (await ctx.session.execute(select(*columns).where(M.id == measurement_id))).one_or_none()
    if row is None:
        return None
    out: dict[str, Any] = {}
    for key, value in zip(_TRACKED, row, strict=True):
        out[key] = decimal_str(value) if isinstance(value, Decimal) else value
    return out
