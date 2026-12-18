# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The assistant draws polylines, areas and count markers on a PDF page or a DWG drawing.

``propose_draw_area`` / ``propose_draw_polyline`` / ``propose_place_counts`` take numbered
features from ``read_region`` (``L3``, ``S1``, ``C2``), points in drawing space, or a symbol
to count by example. Nothing the model sends is stored as it is: a feature id names geometry
the server read from the drawing, points are snapped onto the drawing's own vertices and
segments, and a symbol search runs on the drawing's vector layer. A feature id that does not
exist is refused, never guessed. Each shape's confidence is the weakest of the model's own,
the snap and the detector, and the card shows its value in the project's units.

Accepting stores real measurements: on a PDF through the takeoff service (metric values
re-derived from the points and the page scale), on a DWG as annotations in raw drawing units
like a hand-drawn one (the viewer applies the drawing scale). An optional BOQ position is
linked on apply. Undo deletes them while none was edited, reviewed or relinked since.
"""

from __future__ import annotations

import math
import uuid
from typing import TYPE_CHECKING, Any, ClassVar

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
    parse_text,
    parse_whole,
    to_number,
)
from app.modules.erp_chat.context_providers import page_scale_of, project_settings
from app.modules.erp_chat.units import px_per_metre, to_project_units
from app.modules.takeoff.vector_snap import combined_confidence

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

Pt = tuple[float, float]
LOW_CONFIDENCE = 0.6
MAX_POINTS = 500
MAX_SHAPES = 60
#: Fewer snapped points than this share of the drawn ones and the shape is refused.
MIN_SNAPPED_SHARE = 0.5
#: Virtual DWG layers of hand-drawn marks: primitives and counts, and distances and areas.
MARKUP_LAYER = "USER_MARKUP"
MEASURE_LAYER = "ANNOTATIONS"
#: Snap reach on a DWG, as a share of the searched extent's diagonal.
DWG_SNAP_SHARE = 0.005

_FEATURE_KINDS = {"area": ("outline",), "polyline": ("segment", "outline"), "count": ("symbols",)}


def _xy(points: Any) -> list[Pt]:
    out: list[Pt] = []
    for p in points or []:
        if isinstance(p, dict) and "x" in p and "y" in p:
            try:
                out.append((float(p["x"]), float(p["y"])))
            except (TypeError, ValueError):
                continue
        elif isinstance(p, list | tuple) and len(p) >= 2:
            out.append((float(p[0]), float(p[1])))
    return [p for p in out if all(math.isfinite(v) for v in p)]


def _pts(xy: list[Pt]) -> list[dict[str, float]]:
    return [{"x": round(x, 4), "y": round(y, 4)} for x, y in xy]


def _area(pts: list[Pt]) -> float:
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0


def _length(pts: list[Pt], *, closed: bool = False) -> float:
    total = sum(math.dist(pts[i - 1], pts[i]) for i in range(1, len(pts)))
    return total + (math.dist(pts[-1], pts[0]) if closed and len(pts) > 2 else 0.0)


def raw_measure(kind: str, pts: list[Pt], *, closed: bool = False) -> float:
    """Area, length or count of points in drawing units (unscaled)."""
    if kind == "area":
        return _area(pts)
    if kind == "polyline":
        return _length(pts, closed=closed)
    return float(len(pts))


class _DrawSpec(ActionSpec):
    """Shared build, apply and undo of the three draw actions."""

    shape_kind: ClassVar[str]
    entity_type: ClassVar[str] = "measurement"
    apply_permissions: ClassVar[tuple[str, ...]] = ("takeoff.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("takeoff.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_takeoff",)
    patch_aliases: ClassVar[frozenset[str]] = frozenset({"excluded"})
    required_args: ClassVar[tuple[str, ...]] = ("document_id",)
    takes_model_confidence: ClassVar[bool] = True

    common_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "document_id": {"type": "string", "description": "UUID of the takeoff PDF or of the DWG drawing."},
        "page": {"type": "integer", "minimum": 1, "description": "1-based page of a PDF; omit for a DWG."},
        "feature_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ids from read_region (L.. outlines, S.. segments, C.. symbol groups). Preferred.",
        },
        "points": {
            "type": "array",
            "items": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
            "description": "Points in drawing space (PDF points or DWG units), snapped to the drawing on the server.",
        },
        "label": {"type": "string", "maxLength": 100, "description": "Name of what is measured, e.g. 'Driveway'."},
        "boq_position_id": {"type": "string", "description": "UUID of a BOQ position to link on apply."},
    }

    def merge_patch(self, payload: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
        """Only switching shapes off is an edit; the geometry is never edited here."""
        merged = {**payload, **{k: v for k, v in patch.items() if k != "excluded"}}
        if "excluded" in patch:
            merged["excluded"] = [str(i) for i in (patch.get("excluded") or [])]
        return merged

    # ── build ───────────────────────────────────────────────────────────────

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        project = await resolve_project(ctx, args)
        errors = FieldErrors()
        label = parse_text(args, "label", errors, max_length=100) or ""
        page_arg = parse_whole(args, "page", errors)
        errors.raise_if_any()
        target = await self._target(ctx, project.id, args.get("document_id"))
        stored = (prior.payload or {}).get("shapes") if prior is not None else None
        if isinstance(stored, list):
            # Edit or apply: the shapes the person reviewed, from the stored proposal.
            shapes = [dict(s) for s in stored if isinstance(s, dict)]
            page = int((prior.payload or {}).get("page") or 1) if prior is not None else 1
            factor = (prior.payload or {}).get("metres_per_unit") if prior is not None else None
        elif target[0] == "pdf":
            page = page_arg or 1
            shapes, factor = await self._pdf_shapes(ctx, target[1], page, args)
        else:
            page = 0
            shapes, factor = await self._dwg_shapes(ctx, target[1], args)
        if not shapes:
            raise ActionValidationError(code="nothing_to_draw")
        if prior is None:
            model = args.get("_model_confidence")
            for s in shapes:
                s["confidence"] = combined_confidence(model, s.get("confidence"))
        boq_ref = await self._position(ctx, project.id, args.get("boq_position_id"))

        system = (await project_settings(ctx.session, project.id)).measurement_system
        excluded = {str(i) for i in (args.get("excluded") or [])}
        kept = [s for s in shapes if s["id"] not in excluded]
        total = sum(float(s["value"]) for s in kept if s.get("value") is not None)
        kind = "distance" if self.shape_kind == "polyline" else self.shape_kind
        shown_total, unit = to_project_units(total, kind, system)
        cap = min((float(s.get("confidence") or 0) for s in kept), default=0.0)
        low = sum(1 for s in kept if float(s.get("confidence") or 0) < LOW_CONFIDENCE)
        doc_kind, doc = target
        payload = {
            "project_id": str(project.id),
            "document_kind": doc_kind,
            "document_id": str(doc.id),
            "page": page,
            "label": label,
            "boq_position_id": boq_ref["id"] if boq_ref else None,
            "metres_per_unit": factor,
            "shapes": shapes,
            "excluded": sorted(excluded),
        }
        name = getattr(doc, "filename", None) or getattr(doc, "name", None) or ""
        calibrated = factor is not None or self.shape_kind == "count"
        fields = [
            make_field("document", "ref", name),
            *([make_field("page", "number", page)] if doc_kind == "pdf" else []),
            make_field("shape_count", "number", len(kept)),
            make_field(
                "shape_total",
                "number",
                to_number(round(shown_total, 2)) if calibrated and shown_total is not None else None,
                unit=unit,
            ),
            *([make_field("boq_position", "ref", boq_ref["label"])] if boq_ref else []),
        ]
        notes = []
        if not calibrated:
            notes.append(make_note("shapes_uncalibrated", tone="warning"))
        if low:
            notes.append(make_note("shapes_low_confidence", params={"count": low}, tone="warning"))
        draft = ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=name, notes=notes)
        draft.shapes = [self._shown(s, kind, system, excluded, label) for s in shapes]
        draft.confidence_cap = cap
        return draft

    @staticmethod
    def _shown(shape: dict[str, Any], kind: str, system: str | None, excluded: set[str], label: str) -> dict[str, Any]:
        value, unit = to_project_units(shape.get("value"), kind, system)
        return {
            **shape,
            "value": round(value, 2) if value is not None else None,
            "value_metric": shape.get("value"),
            "unit": unit,
            "excluded": shape["id"] in excluded,
            "label": label,
        }

    async def _target(self, ctx: ActionContext, project_id: uuid.UUID, raw: Any) -> tuple[str, Any]:
        from app.modules.dwg_takeoff.models import DwgDrawing
        from app.modules.takeoff.models import TakeoffDocument

        doc_id = coerce_uuid(raw)
        if doc_id is None:
            raise ActionNotFoundError(code="document_not_found")
        doc = await ctx.session.get(TakeoffDocument, doc_id)
        if doc is not None and doc.project_id == project_id:
            return "pdf", doc
        drawing = await ctx.session.get(DwgDrawing, doc_id)
        if drawing is not None and drawing.project_id == project_id:
            return "dwg", drawing
        raise ActionNotFoundError(code="document_not_found")

    async def _position(self, ctx: ActionContext, project_id: uuid.UUID, raw: Any) -> dict[str, str] | None:
        """A BOQ position of this project to link on apply; another project's is not found."""
        if raw in (None, ""):
            return None
        from sqlalchemy import select

        from app.modules.boq.models import BOQ, Position

        position_id = coerce_uuid(raw)
        row = (
            (
                await ctx.session.execute(
                    select(Position.id, Position.ordinal, Position.description, BOQ.project_id)
                    .join(BOQ, BOQ.id == Position.boq_id)
                    .where(Position.id == position_id)
                )
            ).one_or_none()
            if position_id
            else None
        )
        if row is None or row[3] != project_id:
            raise ActionNotFoundError(code="position_not_found")
        return {"id": str(row[0]), "label": f"{row[1] or ''} {str(row[2] or '')[:60]}".strip()}

    # ── geometry: PDF ───────────────────────────────────────────────────────

    async def _pdf_shapes(
        self, ctx: ActionContext, doc: Any, page: int, args: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], float | None]:
        from app.modules.erp_chat.regions import (
            _pdf_path,
            _read_pdf_page,
            overlaps,
            pdf_features,
            region_for,
            whole_region,
        )
        from app.modules.takeoff import recognize
        from app.modules.takeoff.vector_snap import DEFAULT_TOLERANCE, geometry_of

        if page > max(int(doc.pages or 0), 1):
            raise ActionValidationError(code="page_out_of_range")
        ppm = px_per_metre(page_scale_of(doc, page))
        region = region_for(args.get("_region"), "pdf", doc.id, page) or whole_region("pdf", doc.id, page)
        path = _pdf_path(doc)
        if path is None:
            raise ActionValidationError(code="no_vector_layer")
        try:
            drawings, words, _ = _read_pdf_page(path, page, region, want_image=False)
        except Exception as exc:
            raise ActionValidationError(code="no_vector_layer") from exc
        if not drawings:
            raise ActionValidationError(code="no_vector_layer")
        features, _ = pdf_features(region, drawings, words, ppm)
        prims = [p for p in recognize.primitives_from_drawings(drawings) if overlaps(region, list(p.points))]
        vertices, segments = geometry_of(prims)

        def symbol_search(seed: Any) -> tuple[list[Pt], float]:
            if isinstance(seed, dict) and "x" in seed and "y" in seed:
                found = recognize.find_similar_symbols(drawings, float(seed["x"]), float(seed["y"]))
                if not found.get("seed_found"):
                    raise ActionValidationError(code="no_symbol_at_point")
                hits = [h for h in found["hits"] if overlaps(region, [(h["x"], h["y"])])]
                conf = min((h["confidence"] for h in hits), default=0.0)
                return [(h["x"], h["y"]) for h in hits], conf
            raise ActionValidationError(code="unknown_feature", params={"ids": str(seed)[:40]})

        shapes = self._shapes_from(args, features, vertices, segments, DEFAULT_TOLERANCE, symbol_search, ppm, "pdf_pt")
        for s in shapes:
            s["page"] = page
            s["document_id"] = str(doc.id)
        return shapes, (1.0 / ppm if ppm else None)

    # ── geometry: DWG ───────────────────────────────────────────────────────

    async def _dwg_shapes(
        self, ctx: ActionContext, drawing: Any, args: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], float]:
        from app.modules.erp_chat.regions import (
            dwg_entities_in,
            dwg_features,
            entity_points,
            load_dwg,
            region_for,
            whole_region,
        )

        entities, factor = await load_dwg(ctx.session, drawing)
        region = region_for(args.get("_region"), "dwg", drawing.id) or whole_region("dwg", drawing.id)
        found = dwg_entities_in(region, entities)
        features = dwg_features(found, factor)
        # Entity ids name geometry too: a closed polyline is an outline, an open one or a line a segment.
        by_id = {str(e.get("id")): e for e in found}
        for raw in args.get("entity_ids") or []:
            ent = by_id.get(str(raw))
            if ent is None:
                raise ActionValidationError(code="unknown_feature", params={"ids": str(raw)[:40]})
            match = next((k for k, f in features.items() if f.get("entity_id") == str(raw)), None)
            if match is None:
                raise ActionValidationError(code="unknown_feature", params={"ids": str(raw)[:40]})
            args = {**args, "feature_ids": [*(args.get("feature_ids") or []), match]}
        vertices: list[Pt] = []
        segments: list[tuple[Pt, Pt]] = []
        for ent in found:
            pts = _xy(ent.get("vertices")) or entity_points(ent)[:2]
            vertices.extend(pts)
            segments.extend(zip(pts, pts[1:], strict=False))
            if ent.get("closed") and len(pts) > 2:
                segments.append((pts[-1], pts[0]))
        if vertices:
            xs, ys = [p[0] for p in vertices], [p[1] for p in vertices]
            tolerance = max(math.hypot(max(xs) - min(xs), max(ys) - min(ys)) * DWG_SNAP_SHARE, 1e-6)
        else:
            tolerance = 1.0

        def symbol_search(seed: Any) -> tuple[list[Pt], float]:
            name = str(seed or "").strip().casefold()
            hits = [
                entity_points(e)[0]
                for e in found
                if e.get("type") == "INSERT" and str(e.get("block_name") or "").casefold() == name and entity_points(e)
            ]
            if not hits:
                raise ActionValidationError(code="unknown_feature", params={"ids": str(seed)[:40]})
            return hits, 0.95

        shapes = self._shapes_from(
            args, features, vertices, segments, tolerance, symbol_search, 1.0 / factor, "dwg_world"
        )
        for s in shapes:
            s["page"] = 0
            s["document_id"] = str(drawing.id)
        return shapes, factor

    # ── geometry: shared ────────────────────────────────────────────────────

    def _shapes_from(
        self,
        args: dict[str, Any],
        features: dict[str, dict[str, Any]],
        vertices: list[Pt],
        segments: list[tuple[Pt, Pt]],
        tolerance: float,
        symbol_search: Any,
        units_per_metre: float | None,
        space: str,
    ) -> list[dict[str, Any]]:
        """Shapes from feature ids, snapped points and a symbol seed; values in metres when scaled."""
        from app.modules.takeoff import recognize
        from app.modules.takeoff.vector_snap import snap_points

        kind = self.shape_kind
        upm = units_per_metre if units_per_metre and units_per_metre > 0 else None
        shapes: list[dict[str, Any]] = []

        def add(pts: list[Pt], *, closed: bool, confidence: float, reason: str, source: str) -> None:
            raw = raw_measure(kind, pts, closed=closed)
            if kind == "count":
                value: float | None = raw
            elif upm is None:
                value = None
            else:
                value = raw / (upm * upm) if kind == "area" else raw / upm
            draw = [*pts, pts[0]] if kind == "polyline" and closed else pts
            shapes.append(
                {
                    "id": f"d{len(shapes)}",
                    "type": {"area": "area", "count": "count"}.get(kind, "distance" if len(draw) == 2 else "polyline"),
                    "points": _pts(draw),
                    "value": value,
                    "count": len(pts) if kind == "count" else None,
                    "confidence": round(confidence, 3),
                    "reason": reason,
                    "source": source,
                    "space": space,
                }
            )

        ids = [str(i).strip().upper() for i in (args.get("feature_ids") or []) if str(i).strip()]
        unknown = [i for i in ids if i not in features]
        if unknown:
            raise ActionValidationError(code="unknown_feature", params={"ids": ", ".join(unknown[:10])})
        for fid in dict.fromkeys(ids):
            f = features[fid]
            if f["kind"] not in _FEATURE_KINDS[kind]:
                raise ActionValidationError(code="feature_kind_mismatch", params={"ids": fid})
            pts = _xy(f.get("points"))
            if f["kind"] == "outline":
                detector = 0.85 if recognize._is_axis_rectangular(pts) else 0.62
            elif f["kind"] == "segment":
                detector = 0.75
            else:
                detector = 0.8
            add(pts, closed=f["kind"] == "outline", confidence=detector, reason=f"feature {fid}", source=fid)

        raw_points = _xy(args.get("points"))[:MAX_POINTS]
        if raw_points:
            if kind == "count":
                centroids = [_xy(f.get("points")) for f in features.values() if f["kind"] == "symbols"]
                snap = snap_points(raw_points, [p for c in centroids for p in c], [], tolerance=tolerance * 2)
            else:
                snap = snap_points(raw_points, vertices, segments, tolerance=tolerance)
            needed = 1 if kind == "count" else 2 if kind == "polyline" else 3
            if len(snap.points) < needed:
                raise ActionValidationError(code="too_few_points")
            if snap.snapped < max(1, math.ceil(len(raw_points) * MIN_SNAPPED_SHARE)):
                raise ActionValidationError(code="points_off_drawing")
            kept = (
                [p for p, s in zip(snap.points, snap.scores, strict=True) if s > 0] if kind == "count" else snap.points
            )
            add(kept, closed=False, confidence=snap.score, reason="points snapped to the drawing", source="points")

        seed = args.get("like_symbol")
        if seed not in (None, "", {}):
            if isinstance(seed, str) and seed.strip().upper() in features:
                fid = seed.strip().upper()
                f = features[fid]
                if f["kind"] != "symbols":
                    raise ActionValidationError(code="feature_kind_mismatch", params={"ids": fid})
                add(_xy(f.get("points")), closed=False, confidence=0.8, reason=f"symbols like {fid}", source=fid)
            else:
                hits, conf = symbol_search(seed)
                if not hits:
                    raise ActionValidationError(code="no_symbol_at_point")
                add(hits, closed=False, confidence=conf, reason="symbols found by example", source="like_symbol")
        return shapes[:MAX_SHAPES]

    # ── apply / undo ────────────────────────────────────────────────────────

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionNotFoundError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        payload = draft.payload
        excluded = set(payload.get("excluded") or [])
        kept = [s for s in payload["shapes"] if s["id"] not in excluded]
        if not kept:
            raise ActionValidationError(code="nothing_to_draw")
        if payload.get("document_kind") == "dwg":
            return await self._apply_dwg(ctx, action, payload, kept)
        return await self._apply_pdf(ctx, action, payload, kept)

    async def _apply_pdf(
        self, ctx: ActionContext, action: ChatAction, payload: dict[str, Any], kept: list[dict[str, Any]]
    ) -> AppliedResult:
        from app.modules.takeoff.models import TakeoffDocument
        from app.modules.takeoff.service import TakeoffService

        doc = await ctx.session.get(TakeoffDocument, uuid.UUID(payload["document_id"]))
        if doc is None:
            raise ActionNotFoundError(code="document_not_found")
        page = int(payload["page"])
        # The page's scale now, not at proposal time: a page calibrated after the proposal measures right,
        # and a length or area on a page that still has no scale would be a guess, so it is refused.
        ppm = px_per_metre(page_scale_of(doc, page))
        if ppm is None and any(s.get("type") != "count" for s in kept):
            raise ActionValidationError(code="draw_needs_scale")
        service = TakeoffService(ctx.session)
        stored = await service._persist_proposals(
            doc,
            page,
            [
                {
                    **s,
                    "metadata": {
                        "chat_action": str(action.id),
                        "source": s.get("source"),
                        # As a hand-drawn row on a calibrated page, so a reload restores the page scale from it.
                        "scale_calibrated": ppm is not None,
                    },
                }
                for s in kept
            ],
            detector="document_chat",
            scale_pixels_per_unit=ppm,
            user_id=str(ctx.user_id),
        )
        ids: list[str] = []
        for item in stored:
            measurement_id = uuid.UUID(item["measurement_id"])
            await service.review_measurement(
                measurement_id, action="accept", note=f"chat action {action.id}", user_id=str(ctx.user_id)
            )
            extra: dict[str, Any] = {}
            if payload.get("label"):
                extra.update(group_name=payload["label"], annotation=payload["label"])
            if item.get("type") == "polyline":
                # The hand-drawn polyline keeps its length in ``perimeter`` too.
                row = await service.measurement_repo.get_by_id(measurement_id)
                extra["perimeter"] = row.measurement_value if row is not None else None
            if extra:
                await service.measurement_repo.update_fields(measurement_id, **extra)
            if payload.get("boq_position_id"):
                await service.link_measurement_to_boq(measurement_id, payload["boq_position_id"])
            ids.append(str(measurement_id))
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=ids[0],
            label=f"{len(ids)} shapes, page {page}",
            url=f"/takeoff?document={doc.id}&page={page}",
            after_state={
                "measurement_ids": ids,
                "document_kind": "pdf",
                "document_id": str(doc.id),
                "project_id": payload["project_id"],
                "boq_position_id": payload.get("boq_position_id"),
            },
            audit_action="created",
        )

    async def _apply_dwg(
        self, ctx: ActionContext, action: ChatAction, payload: dict[str, Any], kept: list[dict[str, Any]]
    ) -> AppliedResult:
        from app.modules.dwg_takeoff.schemas import DwgAnnotationCreate
        from app.modules.dwg_takeoff.service import DwgTakeoffService

        service = DwgTakeoffService(ctx.session)
        ids: list[str] = []
        for shape in kept:
            pts = _xy(shape.get("points"))
            base = {
                "project_id": payload["project_id"],
                "drawing_id": payload["document_id"],
                "text": payload.get("label") or None,
                "linked_boq_position_id": payload.get("boq_position_id"),
                "metadata": {"chat_action": str(action.id), "source": shape.get("source")},
            }
            if shape["type"] == "count":
                # One marker per item, worth 1, like the viewer's count tool.
                rows = [
                    DwgAnnotationCreate(
                        **base,
                        layer_name=MARKUP_LAYER,
                        annotation_type="count",
                        geometry={"points": _pts([p])},
                        measurement_value=1,
                        measurement_unit="nr",
                    )
                    for p in pts
                ]
            else:
                area = shape["type"] == "area"
                mark = "area" if area else "polyline" if len(pts) > 2 else "distance"
                rows = [
                    DwgAnnotationCreate(
                        **base,
                        # The layers the viewer's own tools file these marks under.
                        layer_name=MARKUP_LAYER if mark == "polyline" else MEASURE_LAYER,
                        annotation_type=mark,
                        geometry={"points": _pts(pts)},
                        # Raw drawing units, as a hand-drawn annotation: the viewer applies the scale.
                        measurement_value=raw_measure("area" if area else "polyline", pts),
                        measurement_unit="m\u00b2" if area else "m",
                    )
                ]
            for data in rows:
                ann = await service.create_annotation(data, str(ctx.user_id))
                ids.append(str(ann.id))
        return AppliedResult(
            entity_type="annotation",
            entity_id=ids[0],
            label=f"{len(ids)} drawing marks",
            url=f"/dwg-takeoff?drawing={payload['document_id']}",
            after_state={
                "annotation_ids": ids,
                "document_kind": "dwg",
                "document_id": payload["document_id"],
                "project_id": payload["project_id"],
                "boq_position_id": payload.get("boq_position_id"),
            },
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        project_id = coerce_uuid(((action.result or {}).get("after_state") or {}).get("project_id"))
        if project_id is None:
            raise ActionConflictError(code="target_missing")
        await ctx.require_project_access(project_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        applied = (action.result or {}).get("after_state") or {}
        linked = applied.get("boq_position_id")
        if applied.get("document_kind") == "dwg":
            from app.modules.dwg_takeoff.models import DwgAnnotation
            from app.modules.dwg_takeoff.service import DwgTakeoffService

            dwg = DwgTakeoffService(ctx.session)
            anns = []
            for raw in applied.get("annotation_ids") or []:
                ann = await ctx.session.get(DwgAnnotation, uuid.UUID(raw))
                if ann is None:
                    raise ActionConflictError(code="target_missing")
                if (ann.linked_boq_position_id or None) != (linked or None):
                    raise ActionConflictError(code="changed_since_apply")
                anns.append(ann)
            for ann in anns:
                await dwg.delete_annotation(ann.id)
            return None
        from app.modules.takeoff.service import TakeoffService

        service = TakeoffService(ctx.session)
        rows = []
        for raw in applied.get("measurement_ids") or []:
            row = await service.measurement_repo.get_by_id(uuid.UUID(raw))
            if row is None:
                raise ActionConflictError(code="target_missing")
            meta = row.metadata_ or {}
            if (
                row.review_status != "confirmed"
                or meta.get("geometry_edited")
                or (row.linked_boq_position_id or None) != (linked or None)
            ):
                raise ActionConflictError(code="changed_since_apply")
            rows.append(row)
        for row in rows:
            await service.delete_measurement(row.id, existing=row)
        return None


class TakeoffDrawAreaSpec(_DrawSpec):
    """Propose areas (closed outlines) on a PDF page or DWG drawing."""

    action_type: ClassVar[str] = "takeoff.draw_area"
    tool_name: ClassVar[str] = "propose_draw_area"
    shape_kind: ClassVar[str] = "area"
    tool_description: ClassVar[str] = (
        "Draw one or more areas on the open PDF page or DWG drawing as a proposal, e.g. 'measure the driveway "
        "in the selected area'. Name closed outlines from read_region by id (feature_ids: ['L2']), or give the "
        "corner points in drawing space; points are snapped to the drawing and refused when they miss it. "
        "Values are shown in project units and stored as real takeoff measurements only when the user accepts. "
        "Optionally link a BOQ position."
    )
    input_properties: ClassVar[dict[str, Any]] = dict(_DrawSpec.common_properties)


class TakeoffDrawPolylineSpec(_DrawSpec):
    """Propose lengths (polylines) on a PDF page or DWG drawing."""

    action_type: ClassVar[str] = "takeoff.draw_polyline"
    tool_name: ClassVar[str] = "propose_draw_polyline"
    shape_kind: ClassVar[str] = "polyline"
    tool_description: ClassVar[str] = (
        "Draw lengths (polylines) on the open PDF page or DWG drawing as a proposal, e.g. 'measure the fence "
        "along this edge'. Name segments or outlines from read_region by id (an outline gives its perimeter), "
        "or give points in drawing space; points are snapped to the drawing. Nothing is stored until the user "
        "accepts."
    )
    input_properties: ClassVar[dict[str, Any]] = dict(_DrawSpec.common_properties)


class TakeoffPlaceCountsSpec(_DrawSpec):
    """Propose count markers on a PDF page or DWG drawing."""

    action_type: ClassVar[str] = "takeoff.place_counts"
    tool_name: ClassVar[str] = "propose_place_counts"
    shape_kind: ClassVar[str] = "count"
    tool_description: ClassVar[str] = (
        "Place count markers on the open PDF page or DWG drawing as a proposal, e.g. 'count the light fixtures "
        "here'. Name symbol groups from read_region by id (feature_ids: ['C1']), or count by example with "
        "like_symbol: a group id, a point {x, y} on one symbol of a PDF, or a block name on a DWG. Nothing is "
        "stored until the user accepts."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        **_DrawSpec.common_properties,
        "like_symbol": {
            "anyOf": [
                {"type": "string"},
                {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
            ],
            "description": "A symbol group id (C1), a point {x, y} on one PDF symbol, or a DWG block name.",
        },
    }
