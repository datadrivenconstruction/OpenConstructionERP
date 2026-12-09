# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Supporting materials: measured quantity -> purchasable packs.

A condition measures a base quantity (m2 of wall, m of edge). Supporting
materials (primer, adhesive, grout, screws) are derived from it by a coverage
rate or a pack coverage, a waste allowance and a purchase rounding. The result
is a formula in the assemblies grammar, evaluated here by the shared engine, so
the BOQ line that carries the formula recomputes the exact same pack count.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from app.modules.boq.quantity_formula import FormulaError, evaluate_formula
from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.waste_factors.waste_math import resolve_factor

Basis = Literal["area", "length", "count"]

# Net quantities carry four decimals; rounding to that before ``ceil`` keeps
# 3.99999999 from becoming a phantom extra pack.
_SETTLE_PLACES = 4


def _dec(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise MaterialsError("invalid_number", f"{name} must be a number")
    try:
        out = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise MaterialsError("invalid_number", f"{name} must be a number") from exc
    if not out.is_finite():
        raise MaterialsError("invalid_number", f"{name} must be finite")
    return out


def waste_pct_from_factors(category: str, factors: Mapping[str, Decimal], default_pct: Decimal = Decimal(0)) -> Decimal:
    """Waste percentage for a category from the waste-factor library (factor 1.08 -> 8 %)."""
    factor, matched = resolve_factor(category, factors)
    return (factor - Decimal(1)) * Decimal(100) if matched else default_pct


@dataclass(frozen=True)
class SupportingMaterial:
    """One purchasable material derived from a measured base quantity.

    Give either ``rate`` (consumption per base unit, in ``rate_unit``, sold in
    packs of ``pack_size`` ``rate_unit``) or ``coverage_per_pack`` (base units
    one pack covers). ``pack_multiple`` > 1 sells packs in cartons/pallets.
    """

    key: str
    label: str
    pack_unit: str
    pack_size: Decimal = Decimal(1)
    rate: Decimal | None = None
    rate_unit: str = ""
    coverage_per_pack: Decimal | None = None
    layers: Decimal = Decimal(1)
    waste_pct: Decimal = Decimal(0)
    min_packs: int = 0
    pack_multiple: int = 1
    basis: Basis = "area"
    note: str = ""

    def validate(self) -> None:
        if (self.rate is None) == (self.coverage_per_pack is None):
            raise MaterialsError("coverage_ambiguous", f"{self.key}: give exactly one of rate or coverage_per_pack")
        if self.rate is not None and self.rate < 0:
            raise MaterialsError("negative_value", f"{self.key}: rate must be >= 0")
        if self.coverage_per_pack is not None and self.coverage_per_pack <= 0:
            raise MaterialsError("non_positive_value", f"{self.key}: coverage_per_pack must be > 0")
        if self.pack_size <= 0:
            raise MaterialsError("non_positive_value", f"{self.key}: pack_size must be > 0")
        if self.layers < 0 or self.waste_pct < 0 or self.waste_pct > 1000:
            raise MaterialsError("negative_value", f"{self.key}: layers/waste out of range")
        if self.min_packs < 0 or self.pack_multiple < 1:
            raise MaterialsError("invalid_value", f"{self.key}: min_packs >= 0 and pack_multiple >= 1 required")


@dataclass(frozen=True)
class OrderLine:
    key: str
    label: str
    base_qty: Decimal
    gross_need: Decimal
    need_unit: str
    packs: int
    pack_unit: str
    purchased_qty: Decimal
    surplus_qty: Decimal
    formula: str
    variables: dict[str, str]
    trace: str
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "base_qty": str(self.base_qty),
            "gross_need": str(self.gross_need),
            "need_unit": self.need_unit,
            "packs": self.packs,
            "pack_unit": self.pack_unit,
            "purchased_qty": str(self.purchased_qty),
            "surplus_qty": str(self.surplus_qty),
            "formula": self.formula,
            "variables": self.variables,
            "trace": self.trace,
            "warnings": list(self.warnings),
        }


def order_formula(mat: SupportingMaterial, prefix: str = "") -> str:
    """The pack-count formula (assemblies grammar) over the variables of :func:`order_variables`.

    ``prefix`` namespaces every per-material variable (``paint_layers``) so
    several materials can share one assembly; ``base`` stays shared.
    """
    v = {
        k: prefix + k
        for k in ("layers", "waste_pct", "min_packs", "pack_multiple", "rate", "pack_size", "coverage_per_pack")
    }
    gross = f"base * {v['layers']} * (1 + {v['waste_pct']} / 100)"
    need = (
        f"round({gross} * {v['rate']}, {_SETTLE_PLACES})"
        if mat.rate is not None
        else f"round({gross}, {_SETTLE_PLACES})"
    )
    per = v["pack_size"] if mat.rate is not None else v["coverage_per_pack"]
    packs = f"ceil({need} / {per})"
    if mat.pack_multiple > 1:
        packs = f"ceil({packs} / {v['pack_multiple']}) * {v['pack_multiple']}"
    return f"max({v['min_packs']} * ceil(min(base, 1)), {packs})"


def order_variables(mat: SupportingMaterial, base_qty: Decimal, prefix: str = "") -> dict[str, Decimal]:
    out: dict[str, Decimal] = {
        "base": base_qty,
        prefix + "layers": mat.layers,
        prefix + "waste_pct": mat.waste_pct,
        prefix + "min_packs": Decimal(mat.min_packs),
        prefix + "pack_multiple": Decimal(mat.pack_multiple),
    }
    if mat.rate is not None:
        out[prefix + "rate"] = mat.rate
        out[prefix + "pack_size"] = mat.pack_size
    else:
        assert mat.coverage_per_pack is not None
        out[prefix + "coverage_per_pack"] = mat.coverage_per_pack
    return out


def compute_order(mat: SupportingMaterial, base_qty: Decimal | float | str) -> OrderLine:
    """Packs to buy for ``base_qty`` of the base measurement. Zero base orders nothing."""
    mat.validate()
    base = _dec(base_qty, "base_qty")
    if base < 0:
        raise MaterialsError("negative_value", "base_qty must be >= 0")
    variables = order_variables(mat, base)
    formula = order_formula(mat)
    try:
        packs = int(evaluate_formula(formula, variables))
    except (FormulaError, InvalidOperation, OverflowError) as exc:
        raise MaterialsError("out_of_range", f"{mat.key}: quantity or rate out of range") from exc
    gross = base * mat.layers * (1 + mat.waste_pct / Decimal(100))
    if mat.rate is not None:
        gross *= mat.rate
        per_pack = mat.pack_size
        need_unit = mat.rate_unit
    else:
        assert mat.coverage_per_pack is not None
        per_pack = mat.coverage_per_pack
        need_unit = {"area": "m2", "length": "m", "count": "pcs"}[mat.basis]
    purchased = per_pack * packs
    surplus = max(Decimal(0), purchased - gross)
    warnings: list[str] = []
    if packs and mat.min_packs and packs == mat.min_packs and gross > 0 and per_pack * mat.min_packs > gross * 2:
        warnings.append("minimum order dominates: more than double the need is purchased")
    trace = (
        f"{base.normalize():f} x {mat.layers.normalize():f} layer(s) x (1 + {mat.waste_pct.normalize():f}%)"
        + (f" x {mat.rate.normalize():f} {mat.rate_unit}" if mat.rate is not None else "")
        + f" = {gross.quantize(Decimal('0.0001')):f} {need_unit}; / {per_pack.normalize():f} per {mat.pack_unit}"
        + (f"; sold in multiples of {mat.pack_multiple}" if mat.pack_multiple > 1 else "")
        + f" -> {packs} {mat.pack_unit}"
    )
    return OrderLine(
        key=mat.key,
        label=mat.label,
        base_qty=base,
        gross_need=gross,
        need_unit=need_unit,
        packs=packs,
        pack_unit=mat.pack_unit,
        purchased_qty=purchased,
        surplus_qty=surplus,
        formula=formula,
        variables={k: format(v.normalize(), "f") for k, v in variables.items()},
        trace=trace,
        warnings=tuple(warnings),
    )


def material_from_dict(raw: Mapping[str, Any]) -> SupportingMaterial:
    """Build a material from an API/JSON mapping; unknown keys are rejected."""
    allowed = {
        "key", "label", "pack_unit", "pack_size", "rate", "rate_unit", "coverage_per_pack", "layers",
        "waste_pct", "min_packs", "pack_multiple", "basis", "note",
    }  # fmt: skip
    extra = set(raw) - allowed
    if extra:
        raise MaterialsError("unknown_field", f"unknown material field(s): {sorted(extra)}")
    for need in ("key", "label", "pack_unit"):
        if not raw.get(need):
            raise MaterialsError("missing_field", f"material.{need} is required")

    def opt(name: str) -> Decimal | None:
        return None if raw.get(name) is None else _dec(raw[name], name)

    basis = raw.get("basis", "area")
    if basis not in ("area", "length", "count"):
        raise MaterialsError("invalid_value", f"basis must be area, length or count, got {basis!r}")
    mat = SupportingMaterial(
        key=str(raw["key"]),
        label=str(raw["label"]),
        pack_unit=str(raw["pack_unit"]),
        pack_size=_dec(raw.get("pack_size", 1), "pack_size"),
        rate=opt("rate"),
        rate_unit=str(raw.get("rate_unit", "")),
        coverage_per_pack=opt("coverage_per_pack"),
        layers=_dec(raw.get("layers", 1), "layers"),
        waste_pct=_dec(raw.get("waste_pct", 0), "waste_pct"),
        min_packs=int(raw.get("min_packs", 0)),
        pack_multiple=int(raw.get("pack_multiple", 1)),
        basis=basis,
        note=str(raw.get("note", "")),
    )
    mat.validate()
    return mat
