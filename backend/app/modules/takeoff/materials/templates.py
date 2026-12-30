# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Condition templates: a measurement plus its supporting materials as an assembly.

The payload matches ``AssemblyCreate``: one ``base`` input parameter (the
measured quantity), one constant per coverage/waste/pack figure, and one
component per material whose ``quantity_formula`` is the very formula the
packaging engine evaluated. The BOQ therefore recomputes the engine's number
from its own parameters, and an estimator can change a coverage rate in the
assembly and see the order move.

The preset figures are generic starting points, not manufacturer data; every
one is a visible, editable parameter.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.takeoff.materials.packaging import (
    SupportingMaterial,
    compute_order,
    material_from_dict,
    order_formula,
    order_variables,
)

PRESETS: dict[str, dict[str, Any]] = {
    "paint_wall": {
        "label": "Painted wall",
        "basis": "area",
        "unit": "m2",
        "materials": [
            {
                "key": "primer",
                "label": "Primer",
                "pack_unit": "can",
                "rate": "0.1",
                "rate_unit": "L",
                "pack_size": "10",
                "waste_pct": "5",
            },
            {
                "key": "paint",
                "label": "Wall paint, two coats",
                "pack_unit": "can",
                "rate": "0.12",
                "rate_unit": "L",
                "pack_size": "10",
                "layers": "2",
                "waste_pct": "5",
            },
            {
                "key": "filler",
                "label": "Filler",
                "pack_unit": "bag",
                "rate": "0.2",
                "rate_unit": "kg",
                "pack_size": "5",
                "waste_pct": "10",
            },
        ],
    },
    "tile_floor": {
        "label": "Tiled floor",
        "basis": "area",
        "unit": "m2",
        "materials": [
            {
                "key": "adhesive",
                "label": "Tile adhesive",
                "pack_unit": "bag",
                "rate": "5",
                "rate_unit": "kg",
                "pack_size": "25",
                "waste_pct": "5",
            },
            {
                "key": "grout",
                "label": "Grout",
                "pack_unit": "bag",
                "rate": "0.5",
                "rate_unit": "kg",
                "pack_size": "5",
                "waste_pct": "10",
            },
            {
                "key": "primer",
                "label": "Substrate primer",
                "pack_unit": "can",
                "rate": "0.15",
                "rate_unit": "L",
                "pack_size": "5",
                "waste_pct": "5",
            },
        ],
    },
    "plasterboard_wall": {
        "label": "Plasterboard wall",
        "basis": "area",
        "unit": "m2",
        "materials": [
            {
                "key": "screws",
                "label": "Board screws",
                "pack_unit": "box",
                "rate": "25",
                "rate_unit": "pcs",
                "pack_size": "1000",
                "waste_pct": "5",
            },
            {
                "key": "tape",
                "label": "Joint tape",
                "pack_unit": "roll",
                "rate": "1.2",
                "rate_unit": "m",
                "pack_size": "150",
                "waste_pct": "5",
            },
            {
                "key": "compound",
                "label": "Jointing compound",
                "pack_unit": "bag",
                "rate": "0.4",
                "rate_unit": "kg",
                "pack_size": "20",
                "waste_pct": "10",
            },
        ],
    },
    "skirting": {
        "label": "Skirting board",
        "basis": "length",
        "unit": "m",
        "materials": [
            {
                "key": "board",
                "label": "Skirting length",
                "pack_unit": "piece",
                "coverage_per_pack": "2.4",
                "waste_pct": "8",
                "basis": "length",
            },
            {
                "key": "adhesive",
                "label": "Fixing adhesive",
                "pack_unit": "tube",
                "rate": "0.05",
                "rate_unit": "tube",
                "pack_size": "1",
                "waste_pct": "0",
                "basis": "length",
            },
        ],
    },
}


def preset_materials(kind: str) -> list[SupportingMaterial]:
    if kind not in PRESETS:
        raise MaterialsError("unknown_preset", f"unknown condition preset {kind!r}")
    return [material_from_dict(m) for m in PRESETS[kind]["materials"]]


def _name(raw: str) -> str:
    out = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").lower()
    if not out:
        raise MaterialsError("invalid_value", f"cannot derive a parameter name from {raw!r}")
    return "_" + out if out[0].isdigit() else out


def _fmt(d: Decimal) -> Decimal:
    return Decimal(format(d.normalize(), "f")) if d != 0 else Decimal(0)


def supporting_assembly(
    code: str,
    name: str,
    base_qty: Decimal | float | str,
    base_unit: str,
    materials: Sequence[SupportingMaterial],
    base_label: str = "Measured quantity",
) -> dict[str, Any]:
    """An ``AssemblyCreate``-shaped dict for ``materials`` over a measured ``base_qty``."""
    if not materials:
        raise MaterialsError("no_materials", "at least one material is required")
    keys = [_name(m.key) for m in materials]
    if len(set(keys)) != len(keys):
        raise MaterialsError("duplicate_material", "material keys must be unique")
    params: list[dict[str, Any]] = [
        {
            "name": "base",
            "kind": "input",
            "value": str(Decimal(str(base_qty))),
            "unit": base_unit,
            "description": base_label,
        }
    ]
    comps: list[dict[str, Any]] = []
    for sort, (mat, key) in enumerate(zip(materials, keys, strict=True)):
        mat.validate()
        prefix = f"{key}_"
        line = compute_order(mat, base_qty)
        for var, val in order_variables(mat, Decimal(str(base_qty)), prefix).items():
            if var == "base":
                continue
            params.append(
                {
                    "name": var,
                    "kind": "constant",
                    "value": str(_fmt(val)),
                    "unit": "",
                    "description": f"{mat.label}: {var[len(prefix) :]}",
                }
            )
        comps.append(
            {
                "description": mat.label,
                "unit": mat.pack_unit,
                "quantity": float(line.packs),
                "factor": 1.0,
                "unit_cost": "0",
                "resource_type": "material",
                "quantity_formula": order_formula(mat, prefix),
                "sort_order": sort,
                "metadata": {
                    "waste_pct": float(mat.waste_pct),
                    "order_trace": line.trace,
                    "rounding": "up to whole packs"
                    + (f", multiples of {mat.pack_multiple}" if mat.pack_multiple > 1 else ""),
                },
            }
        )
    return {
        "code": code,
        "name": name,
        "unit": base_unit,
        "category": "supporting_materials",
        "parameters": params,
        "components": comps,
        "metadata": {"source": "takeoff_materials", "kind": "supporting"},
    }


def goods_assembly(
    code: str,
    name: str,
    description: str,
    quantity: int,
    pack_unit: str,
    trace: str,
    layout: dict[str, Any],
    layout_units: int,
    extra_params: dict[str, Decimal] | None = None,
    formula: str | None = None,
) -> dict[str, Any]:
    """One-line assembly for a layout-derived order (rolls, boxes).

    ``layout_units`` (rolls, or units laid) enters as a constant parameter; where
    the purchase is arithmetic on it (reserve, box size) that arithmetic stays
    a formula, so changing the reserve in the assembly moves the order.
    """
    params = [
        {"name": "layout_units", "kind": "constant", "value": str(layout_units),
         "unit": pack_unit, "description": "From the optimised layout"}
    ]  # fmt: skip
    for k, v in (extra_params or {}).items():
        params.append({"name": k, "kind": "constant", "value": str(_fmt(v)), "unit": "", "description": k})
    return {
        "code": code,
        "name": name,
        "unit": pack_unit,
        "category": "goods_layout",
        "parameters": params,
        "components": [
            {
                "description": description,
                "unit": pack_unit,
                "quantity": float(quantity),
                "factor": 1.0,
                "unit_cost": "0",
                "resource_type": "material",
                "quantity_formula": formula or "layout_units",
                "sort_order": 0,
                "metadata": {"order_trace": trace, "layout": layout},
            }
        ],
        "metadata": {"source": "takeoff_materials", "kind": "layout"},
    }
