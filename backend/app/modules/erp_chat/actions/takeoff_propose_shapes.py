# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``takeoff.propose_shapes`` - the assistant proposes measured shapes on a PDF page, a person accepts them.

"Measure all driveway and walkway areas on page 2": the page is read by the takeoff module's own
detectors (vector layer, or the raster fallback for a scan) without storing anything, and the
candidates come back as a preview of kind ``shapes`` that the viewer draws over the page. The
person may switch single shapes off before accepting.

Accepting stores the kept shapes as measurements through the takeoff service
(``_persist_proposals`` then ``review_measurement(accept)``), so the value of every shape is
re-derived from its geometry and the page scale, exactly as for a hand-drawn one. Needs
``takeoff.create``. Undo deletes those measurements while none of them was edited, reviewed
again or linked to a BOQ position since.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import HTTPException

from app.modules.erp_chat.actions._common import resolve_project
from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    ActionDraft,
    ActionNotFoundError,
    ActionSpec,
    ActionValidationError,
    AppliedResult,
    FieldErrors,
    coerce_uuid,
    make_field,
    make_note,
    parse_decimal,
    parse_enum,
    parse_text,
    parse_whole,
    to_number,
)
from app.modules.erp_chat.context_providers import page_scale_of, project_settings
from app.modules.erp_chat.regions import overlaps
from app.modules.erp_chat.units import px_per_metre, to_project_units

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

_TYPES = ("area", "distance", "count")
LOW_CONFIDENCE = 0.6


def _region_on(raw: Any, doc_id: Any, page: int) -> Any:
    """The turn's selected region when it lies on this document page, else ``None``."""
    from app.modules.erp_chat.schemas import ChatRegion

    if not isinstance(raw, dict):
        return None
    try:
        region = ChatRegion.model_validate(raw)
    except ValueError:
        return None
    if region.kind != "pdf" or str(region.doc_id) != str(doc_id) or (region.page or 1) != page:
        return None
    return region


def _xy(points: Any) -> list[tuple[float, float]]:
    return [(float(p["x"]), float(p["y"])) for p in points or [] if isinstance(p, dict) and "x" in p and "y" in p]


def _shown(shape: dict[str, Any], kind: str, system: str | None, excluded: set[str], label: str) -> dict[str, Any]:
    """A stored shape as the card and the viewer show it: value in project units, metric kept aside."""
    value, unit = to_project_units(shape.get("value"), kind, system)
    return {
        **shape,
        "value": round(value, 2) if value is not None else None,
        "value_metric": shape.get("value"),
        "unit": unit,
        "excluded": shape["id"] in excluded,
        "label": label,
    }


class TakeoffProposeShapesSpec(ActionSpec):
    """Propose measured shapes for a PDF page; nothing is stored until the person accepts."""

    action_type: ClassVar[str] = "takeoff.propose_shapes"
    tool_name: ClassVar[str] = "propose_takeoff_shapes"
    tool_description: ClassVar[str] = (
        "Detect measurable shapes (areas, lengths, counts) on one page of a takeoff PDF and propose them as a "
        "preview drawn over the page, e.g. 'measure all driveway and walkway areas on page 2'. Detection is "
        "geometric, so name the shapes with `label` and let the user switch off wrong ones. Values need the "
        "page scale to be calibrated. Nothing is stored until the user accepts."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "document_id": {"type": "string", "description": "UUID of the takeoff PDF (the open document)."},
        "page": {"type": "integer", "minimum": 1, "description": "1-based page number."},
        "shape_type": {"type": "string", "enum": list(_TYPES), "description": "Which kind of shape; default area."},
        "label": {"type": "string", "maxLength": 100, "description": "Group name for the shapes, e.g. 'Driveway'."},
        "min_confidence": {"type": "number", "minimum": 0, "maximum": 1, "description": "Drop weaker candidates."},
    }
    required_args: ClassVar[tuple[str, ...]] = ("document_id", "page")
    entity_type: ClassVar[str] = "measurement"
    apply_permissions: ClassVar[tuple[str, ...]] = ("takeoff.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("takeoff.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_takeoff",)
    patch_aliases: ClassVar[frozenset[str]] = frozenset({"excluded"})

    def merge_patch(self, payload: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
        """Switching shapes off is a list of ids; the detected geometry itself is never edited."""
        merged = {**payload, **{k: v for k, v in patch.items() if k != "excluded"}}
        if "excluded" in patch:
            merged["excluded"] = [str(i) for i in (patch.get("excluded") or [])]
        return merged

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.takeoff.models import TakeoffDocument
        from app.modules.takeoff.service import TakeoffService

        project = await resolve_project(ctx, args)
        doc_id = coerce_uuid(args.get("document_id"))
        doc = await ctx.session.get(TakeoffDocument, doc_id) if doc_id else None
        if doc is None or doc.project_id != project.id:
            raise ActionNotFoundError(code="document_not_found")
        errors = FieldErrors()
        page = parse_whole(args, "page", errors, required=True) or 1
        shape_type = parse_enum(args, "shape_type", errors, allowed=_TYPES, default="area") or "area"
        label = parse_text(args, "label", errors, max_length=100) or ""
        min_conf = parse_decimal(args, "min_confidence", errors)
        errors.raise_if_any()
        if page > max(int(doc.pages or 0), 1):
            raise ActionValidationError(code="page_out_of_range")

        px_per_unit = px_per_metre(page_scale_of(doc, page))
        stored = (prior.payload or {}).get("shapes") if prior is not None else None
        if isinstance(stored, list):
            # An edit or an apply: the shapes the person saw, from the stored proposal. Geometry
            # in the model's arguments is never taken: only the detector's own shapes are offered.
            shapes = [dict(s) for s in stored if isinstance(s, dict)]
        else:
            try:
                result = await TakeoffService(ctx.session).recognize_candidates(
                    str(doc.id), page, px_per_unit, user_id=str(ctx.user_id), persist=False
                )
            except HTTPException as exc:
                raise ActionValidationError(str(exc.detail)[:300], code="validation_error") from exc
            region = _region_on(args.get("_region"), doc.id, page)
            shapes = []
            for i, cand in enumerate(result.get("candidates", [])):
                if cand.get("type") != shape_type:
                    continue
                if region is not None and not overlaps(region, _xy(cand.get("points"))):
                    continue  # the person asked about the selected region only
                if min_conf is not None and float(cand.get("confidence") or 0) < float(min_conf):
                    continue
                shapes.append(
                    {
                        "id": f"s{i}",
                        "type": cand.get("type"),
                        "page": page,
                        "points": cand.get("points") or [],
                        "value": cand.get("value"),
                        "count": cand.get("count"),
                        "confidence": cand.get("confidence"),
                        "reason": cand.get("reason"),
                    }
                )
        if not shapes:
            raise ActionValidationError(code="no_shapes")

        excluded = {str(i) for i in (args.get("excluded") or [])}
        kept = [s for s in shapes if s["id"] not in excluded]
        total = sum(float(s["value"]) for s in kept if s.get("value") is not None)
        system = (await project_settings(ctx.session, project.id)).measurement_system
        shown_total, unit = to_project_units(total, shape_type, system)
        low = sum(1 for s in kept if float(s.get("confidence") or 0) < LOW_CONFIDENCE)

        payload = {
            "project_id": str(project.id),
            "document_id": str(doc.id),
            "page": page,
            "shape_type": shape_type,
            "label": label,
            "scale_pixels_per_unit": px_per_unit,
            "shapes": shapes,
            "excluded": sorted(excluded),
        }
        fields = [
            make_field("document", "ref", doc.filename),
            make_field("page", "number", page),
            make_field("shape_count", "number", len(kept)),
            make_field(
                "shape_total",
                "number",
                to_number(round(shown_total, 2)) if px_per_unit and shown_total is not None else None,
                unit=unit,
            ),
        ]
        notes = []
        if px_per_unit is None:
            notes.append(make_note("shapes_uncalibrated", tone="warning"))
        if low:
            notes.append(make_note("shapes_low_confidence", params={"count": low}, tone="warning"))
        draft = ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=doc.filename, notes=notes)
        draft.shapes = [_shown(s, shape_type, system, excluded, label) for s in shapes]
        return draft

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionNotFoundError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.takeoff.models import TakeoffDocument
        from app.modules.takeoff.service import TakeoffService

        payload = draft.payload
        doc = await ctx.session.get(TakeoffDocument, uuid.UUID(payload["document_id"]))
        if doc is None:
            raise ActionNotFoundError(code="document_not_found")
        excluded = set(payload.get("excluded") or [])
        kept = [s for s in payload["shapes"] if s["id"] not in excluded]
        service = TakeoffService(ctx.session)
        stored = await service._persist_proposals(
            doc,
            int(payload["page"]),
            [{**s, "type": s["type"], "count": s.get("count")} for s in kept],
            detector="document_chat",
            scale_pixels_per_unit=payload.get("scale_pixels_per_unit"),
            user_id=str(ctx.user_id),
        )
        ids: list[str] = []
        for item in stored:
            measurement_id = uuid.UUID(item["measurement_id"])
            await service.review_measurement(
                measurement_id, action="accept", note=f"document chat action {action.id}", user_id=str(ctx.user_id)
            )
            if payload.get("label"):
                await service.measurement_repo.update_fields(
                    measurement_id, group_name=payload["label"], annotation=payload["label"]
                )
            ids.append(str(measurement_id))
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=ids[0],
            label=f"{len(ids)} shapes, page {payload['page']}",
            url=f"/takeoff?document={doc.id}&page={payload['page']}",
            after_state={"measurement_ids": ids, "document_id": str(doc.id), "project_id": payload["project_id"]},
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        project_id = coerce_uuid(((action.result or {}).get("after_state") or {}).get("project_id"))
        if project_id is None:
            raise ActionConflictError(code="target_missing")
        await ctx.require_project_access(project_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.takeoff.service import TakeoffService

        applied = (action.result or {}).get("after_state") or {}
        service = TakeoffService(ctx.session)
        rows = []
        for raw in applied.get("measurement_ids") or []:
            row = await service.measurement_repo.get_by_id(uuid.UUID(raw))
            if row is None:
                raise ActionConflictError(code="target_missing")
            meta = row.metadata_ or {}
            if row.review_status != "confirmed" or meta.get("geometry_edited") or row.linked_boq_position_id:
                raise ActionConflictError(code="changed_since_apply")
            rows.append(row)
        for row in rows:
            await service.delete_measurement(row.id, existing=row)
        return None
