# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Order-quantity and sheet-stitching endpoints (mounted under ``/materials``).

All endpoints are stateless computations over the caller's own payload. A
``project_id`` is optional context; when present it is access-checked so one
project's takeoff cannot be probed from another account. Heavy layout and
matching work runs in a worker thread, never on the event loop.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff.materials import packaging, rolls, sheets, stitch, templates
from app.modules.takeoff.materials.errors import MaterialsError

router = APIRouter(tags=["takeoff-materials"])

# metres per input length unit
_UNIT_M = {"m": 1.0, "mm": 0.001, "cm": 0.01, "ft": 0.3048, "in": 0.0254}
_MAX_POINTS = 20000
_MAX_SHEETS = 64
_MAX_SEGMENTS_PER_SHEET = 100_000

Pt = tuple[float, float]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    length_unit: Literal["m", "mm", "cm", "ft", "in"] = "m"

    @property
    def k(self) -> float:
        return _UNIT_M[self.length_unit]


def _scale_pts(pts: list[list[float]], k: float) -> list[Pt]:
    return [(float(p[0]) * k, float(p[1]) * k) for p in pts]


class MaterialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=200)
    pack_unit: str = Field(min_length=1, max_length=20)
    pack_size: Decimal = Decimal(1)
    rate: Decimal | None = None
    rate_unit: str = Field(default="", max_length=20)
    coverage_per_pack: Decimal | None = None
    layers: Decimal = Decimal(1)
    waste_pct: Decimal = Decimal(0)
    min_packs: int = Field(default=0, ge=0, le=100000)
    pack_multiple: int = Field(default=1, ge=1, le=100000)
    basis: Literal["area", "length", "count"] = "area"
    note: str = Field(default="", max_length=300)


class OrderRequest(_Base):
    base_qty: Decimal = Field(ge=0, le=Decimal("1e12"))
    base_unit: str = Field(default="m2", max_length=20)
    preset: str | None = None
    materials: list[MaterialIn] = Field(default_factory=list, max_length=60)
    assembly_code: str | None = Field(default=None, max_length=100)
    assembly_name: str | None = Field(default=None, max_length=255)

    @field_validator("materials")
    @classmethod
    def _unique_keys(cls, v: list[MaterialIn]) -> list[MaterialIn]:
        if len({m.key for m in v}) != len(v):
            raise ValueError("material keys must be unique")
        return v


class RollSpecIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    width: float = Field(gt=0)
    length: float = Field(gt=0)
    overlap: float = Field(default=0, ge=0)
    trim: float = Field(default=0, ge=0)
    pattern_repeat: float = Field(default=0, ge=0)
    min_strip_width: float = Field(default=0, ge=0)


class RollsRequest(_Base):
    polygon: list[list[float]] = Field(min_length=3, max_length=_MAX_POINTS)
    roll: RollSpecIn
    direction_deg: float | None = 0.0
    offset: float | None = Field(default=None, ge=0)
    reuse: Literal["none", "sequential", "optimal"] = "optimal"
    assembly_code: str | None = Field(default=None, max_length=100)
    description: str = Field(default="Roll goods", max_length=300)


class SheetSpecIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    width: float = Field(gt=0)
    height: float = Field(gt=0)
    gap: float = Field(default=0, ge=0)
    pattern: Literal["grid", "running"] = "grid"
    stagger: float = Field(default=0.5, ge=0, lt=1)
    min_cut: float = Field(default=0, ge=0)
    allow_rotate_offcuts: bool = False
    waste_pct: float = Field(default=0, ge=0, le=1000)
    units_per_box: int = Field(default=1, ge=1, le=100000)


class SheetsRequest(_Base):
    polygon: list[list[float]] = Field(min_length=3, max_length=_MAX_POINTS)
    holes: list[list[list[float]]] = Field(default_factory=list, max_length=500)
    unit: SheetSpecIn
    angle_deg: float | None = 0.0
    origin: list[float] | None = Field(default=None, min_length=2, max_length=2)
    assembly_code: str | None = Field(default=None, max_length=100)
    description: str = Field(default="Sheet goods", max_length=300)


class SegmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x1: float
    y1: float
    x2: float
    y2: float
    layer: str = Field(default="", max_length=80)


class SheetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=80)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    scale: float = Field(gt=0, description="metres per sheet unit")
    rotation_deg: float = 0.0
    segments: list[SegmentIn] = Field(default_factory=list, max_length=_MAX_SEGMENTS_PER_SHEET)


class JoinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a: str
    a_side: Literal["left", "right", "top", "bottom"]
    b: str
    b_side: Literal["left", "right", "top", "bottom"]
    mode: Literal["abut", "overlap"] = "abut"
    overlap_m: float = Field(default=0, ge=0)
    search_m: float = Field(default=2.0, ge=0)
    manual_along_m: float | None = None
    tol_m: float = Field(default=0.02, gt=0)
    band_m: float | None = Field(default=None, gt=0)


class StitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    sheets: list[SheetIn] = Field(min_length=1, max_length=_MAX_SHEETS)
    joins: list[JoinIn] = Field(default_factory=list, max_length=_MAX_SHEETS * 4)
    root: str | None = None


class SplitRequest(StitchRequest):
    polyline: list[list[float]] | None = Field(default=None, max_length=_MAX_POINTS)
    polygon: list[list[float]] | None = Field(default=None, max_length=_MAX_POINTS)


async def _guard(project_id: uuid.UUID | None, user_id: str, db: Any) -> None:
    if project_id is not None:
        await verify_project_access(project_id, str(user_id) if user_id else "", db)


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except MaterialsError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


@router.get("/presets/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def list_presets() -> dict[str, Any]:
    """Condition presets with their typical (editable) supporting-material figures."""
    return {"presets": PRESETS_VIEW()}


def PRESETS_VIEW() -> list[dict[str, Any]]:
    return [
        {"key": k, "label": v["label"], "basis": v["basis"], "unit": v["unit"], "materials": v["materials"]}
        for k, v in templates.PRESETS.items()
    ]


def _order(req: OrderRequest) -> dict[str, Any]:
    if req.preset and req.materials:
        raise MaterialsError("preset_and_materials", "give a preset or materials, not both")
    if req.preset:
        mats = templates.preset_materials(req.preset)
    elif req.materials:
        mats = [packaging.material_from_dict(m.model_dump(exclude_none=True)) for m in req.materials]
    else:
        raise MaterialsError("no_materials", "give a preset or at least one material")
    lines = [packaging.compute_order(m, req.base_qty) for m in mats]
    out: dict[str, Any] = {
        "lines": [ln.as_dict() for ln in lines],
        "base_qty": str(req.base_qty),
        "base_unit": req.base_unit,
    }
    if req.assembly_code:
        out["assembly"] = _jsonable(
            templates.supporting_assembly(
                req.assembly_code, req.assembly_name or req.assembly_code, req.base_qty, req.base_unit, mats
            )
        )
    return out


@router.post("/order/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def order_quantities(req: OrderRequest, db: SessionDep = None, user_id: CurrentUserId = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Packs to buy for a measured quantity, with the formula the BOQ line will carry."""
    await _guard(req.project_id, user_id, db)
    return await _run(_order, req)


def _rolls(req: RollsRequest) -> dict[str, Any]:
    k = req.k
    r = req.roll
    spec = rolls.RollSpec(
        r.width * k, r.length * k, r.overlap * k, r.trim * k, r.pattern_repeat * k, r.min_strip_width * k
    )
    plan = rolls.plan_rolls(
        _scale_pts(req.polygon, k), spec, req.direction_deg, None if req.offset is None else req.offset * k, req.reuse
    )
    if req.assembly_code:
        plan["assembly"] = _jsonable(
            templates.goods_assembly(
                req.assembly_code, req.description, req.description, plan["rolls"], "roll", plan["trace"],
                {"kind": "rolls", "direction_deg": plan["direction_deg"], "offset": plan["offset"], "strips": plan["strip_count"]},
                plan["rolls"],
            )
        )  # fmt: skip
    return _jsonable(plan)


@router.post("/rolls/plan/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def plan_roll_goods(req: RollsRequest, db: SessionDep = None, user_id: CurrentUserId = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Strip layout, seams, cut list and roll count for a region (lengths in ``length_unit``)."""
    await _guard(req.project_id, user_id, db)
    return await _run(_rolls, req)


def _sheets(req: SheetsRequest) -> dict[str, Any]:
    k = req.k
    u = req.unit
    spec = sheets.SheetSpec(
        u.width * k,
        u.height * k,
        u.gap * k,
        u.pattern,
        u.stagger,
        u.min_cut * k,
        u.allow_rotate_offcuts,
        u.waste_pct,
        u.units_per_box,
    )
    origin = (req.origin[0] * k, req.origin[1] * k) if req.origin else None
    plan = sheets.plan_sheets(
        _scale_pts(req.polygon, k), spec, req.angle_deg, origin, [_scale_pts(h, k) for h in req.holes]
    )
    if req.assembly_code:
        plan["assembly"] = _jsonable(
            templates.goods_assembly(
                req.assembly_code, req.description, req.description, plan["boxes"], "box", plan["trace"],
                {"kind": "sheets", "angle_deg": plan["angle_deg"], "cuts": plan["cut_pieces_count"]},
                plan["units"],
                {"waste_pct": Decimal(str(u.waste_pct)), "units_per_box": Decimal(u.units_per_box)},
                "ceil(layout_units * (1 + waste_pct / 100) / units_per_box)",
            )
        )  # fmt: skip
    return _jsonable(plan)


@router.post("/sheets/plan/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def plan_sheet_goods(req: SheetsRequest, db: SessionDep = None, user_id: CurrentUserId = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Tile/board layout with cut list and offcut reuse for a region (lengths in ``length_unit``)."""
    await _guard(req.project_id, user_id, db)
    return await _run(_sheets, req)


def _to_stitch(req: StitchRequest) -> tuple[list[stitch.Sheet], list[stitch.Join]]:
    sh = [
        stitch.Sheet(
            s.id,
            s.width,
            s.height,
            s.scale,
            tuple(stitch.Segment(g.x1, g.y1, g.x2, g.y2, g.layer) for g in s.segments),
            s.rotation_deg,
        )
        for s in req.sheets
    ]
    jn = [
        stitch.Join(j.a, j.a_side, j.b, j.b_side, j.mode, j.overlap_m, j.search_m, j.manual_along_m, j.tol_m, j.band_m)
        for j in req.joins
    ]
    return sh, jn


def _stitch(req: StitchRequest) -> dict[str, Any]:
    sh, jn = _to_stitch(req)
    return stitch.stitch(sh, jn, req.root).as_dict()


@router.post("/stitch/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def stitch_sheets(req: StitchRequest, db: SessionDep = None, user_id: CurrentUserId = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Place sheets in one takeoff space; every seam carries a verified / unverified / failed check."""
    await _guard(req.project_id, user_id, db)
    return await _run(_stitch, req)


def _split(req: SplitRequest) -> dict[str, Any]:
    if (req.polyline is None) == (req.polygon is None):
        raise MaterialsError("shape_ambiguous", "give exactly one of polyline or polygon")
    sh, jn = _to_stitch(req)
    res = stitch.stitch(sh, jn, req.root)
    out: dict[str, Any] = {"stitch": res.as_dict()}
    if req.polyline is not None:
        out["measurement"] = stitch.split_polyline(req.polyline, sh, res.poses)
    else:
        assert req.polygon is not None
        out["measurement"] = stitch.split_polygon(req.polygon, sh, res.poses)
    out["measurement_on_verified_stitch"] = res.verified
    return out


@router.post("/stitch/split/", dependencies=[Depends(RequirePermission("takeoff.read"))])
async def split_measurement(req: SplitRequest, db: SessionDep = None, user_id: CurrentUserId = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Split a takeoff-space measurement into per-sheet parts; reports whether the stitch it rests on is verified."""
    await _guard(req.project_id, user_id, db)
    return await _run(_split, req)
