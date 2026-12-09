# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Model -> quantities -> bill lines -> money, computed by code only.

An agent (or a person) supplies *mappings*: which elements (a ``rules`` selector), in which unit, priced by which
cost database row. Nothing else. Quantities come from the elements through the same
:func:`app.modules.bim_hub.link_quantity.link_quantity` every linked bill position uses; rates come from the cost row
through :func:`app.modules.design.estimate.converted_rate`; totals through the bill's own money helper. A mapping that
carries a number of its own (quantity, rate, total) is refused: the model and the cost row are the only sources.

The result is a pure function of its inputs. Elements are sorted by stable id, mappings by code, every number is a
Decimal rendered as a string, and the canonical JSON of the inputs and of the output is hashed, so the same model,
mappings and prices give byte-identical output on any machine. Every line carries its provenance: the element ids,
the cost row and its database version, the mapping (rule) code and a content hash of the mapping as its version.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core import record_provenance

from . import rules

ENGINE = "oe-model-pricing/1"
MAX_MAPPINGS = 500
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")
MAPPING_KEYS = frozenset({"code", "description", "select", "unit", "quantity_key", "cost_item_id"})
# Numbers an agent might try to slip in; refused by name so the error says why.
FORBIDDEN_NUMBER_KEYS = frozenset(
    {"quantity", "qty", "rate", "unit_rate", "total", "price", "amount", "unit_price", "cost", "value"}
)
STATUS_PRICED = "priced"
STATUS_UNPRICED = "unpriced"
STATUS_EMPTY = "empty"


class MappingError(ValueError):
    """A mapping document that cannot be priced as given (the message names the mapping and the field)."""


@dataclass(frozen=True)
class PriceRow:
    """One cost database row as the engine needs it. ``rate`` stays a string so no float touches it."""

    id: str
    code: str
    unit: str
    rate: str
    currency: str
    database: str
    description: str = ""
    source: str = ""
    region: str = ""
    version: str | None = None
    price_date: str | None = None
    mass_basis: str = ""

    @classmethod
    def from_item(cls, item: Any, database: str | None = None) -> PriceRow:
        md = item.metadata_ if isinstance(getattr(item, "metadata_", None), dict) else {}
        version = md.get("version") or md.get("catalog_version") or md.get("db_version")
        as_of = getattr(item, "price_as_of", None)
        return cls(
            id=str(item.id),
            code=str(item.code or ""),
            unit=str(item.unit or ""),
            rate=str(item.rate or "0"),
            currency=str(getattr(item, "currency", "") or "").strip().upper(),
            database=database or f"{getattr(item, 'source', '') or '-'}:{getattr(item, 'region', '') or '-'}",
            description=str(getattr(item, "description", "") or ""),
            source=str(getattr(item, "source", "") or ""),
            region=str(getattr(item, "region", "") or ""),
            version=str(version) if version else None,
            price_date=as_of.isoformat() if as_of is not None else None,
            mass_basis=str(getattr(item, "mass_basis", "") or ""),
        )

    def record(self) -> dict[str, Any]:
        return {
            "cost_item_id": self.id,
            "code": self.code,
            "unit": self.unit,
            "rate": self.rate,
            "currency": self.currency,
            "database": self.database,
            "source": self.source,
            "region": self.region,
            "version": self.version,
            "price_date": self.price_date,
        }


# ── canonical form and hashes ───────────────────────────────────────────────


def canonical(obj: Any) -> str:
    """JSON with sorted keys and no whitespace; Decimals as strings. The single form every hash is taken over."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest(obj: Any, n: int = 16) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()[:n]


def rule_version(mapping: Mapping[str, Any]) -> str:
    """Content hash of a validated mapping: two mappings that price the same way share a version."""
    return digest({k: mapping[k] for k in sorted(mapping) if k != "description"}, 12)


# ── validation ──────────────────────────────────────────────────────────────


def validate_mappings(raw: Any) -> list[dict[str, Any]]:
    """Checked mappings sorted by code. Raises :class:`MappingError` naming the first problem."""
    from app.modules.bim_hub.service import normalize_unit_token

    if not isinstance(raw, list) or not raw:
        raise MappingError("mappings: give at least one mapping")
    if len(raw) > MAX_MAPPINGS:
        raise MappingError(f"mappings: at most {MAX_MAPPINGS}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, m in enumerate(raw):
        where = f"mappings[{i}]"
        if not isinstance(m, dict):
            raise MappingError(f"{where}: must be an object")
        numbers = sorted(FORBIDDEN_NUMBER_KEYS & set(m))
        if numbers:
            raise MappingError(
                f"{where}: {', '.join(numbers)} not accepted; quantities come from the model and rates from the "
                "cost row"
            )
        extra = sorted(set(m) - MAPPING_KEYS)
        if extra:
            raise MappingError(f"{where}: unknown field(s) {', '.join(extra)}")
        code = m.get("code")
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            raise MappingError(f"{where}.code: letters, digits, '_', '.', '-' (1-64)")
        if code in seen:
            raise MappingError(f"{where}.code: {code} used twice")
        seen.add(code)
        where = f"mapping {code}"
        sel = m.get("select")
        if not isinstance(sel, dict) or not sel:
            raise MappingError(f"{where}.select: must be a non-empty selector object")
        try:
            rules._check_select(sel, f"{where}.select")
        except rules.RulesError as exc:
            raise MappingError(str(exc)) from None
        unit = normalize_unit_token(m.get("unit"))
        if not unit:
            raise MappingError(f"{where}.unit: required")
        cost_id = m.get("cost_item_id")
        if not isinstance(cost_id, str) or not cost_id.strip():
            raise MappingError(f"{where}.cost_item_id: required")
        qk = m.get("quantity_key")
        if qk is not None and (not isinstance(qk, str) or not qk.strip() or len(qk) > 80):
            raise MappingError(f"{where}.quantity_key: a quantity name of the elements, e.g. NetSideArea")
        desc = m.get("description")
        clean: dict[str, Any] = {
            "code": code,
            "description": str(desc).strip()[:500] if desc else code,
            "select": sel,
            "unit": unit,
            "cost_item_id": cost_id.strip(),
        }
        if qk:
            clean["quantity_key"] = qk.strip()
        out.append(clean)
    return sorted(out, key=lambda x: x["code"])


# ── pricing ─────────────────────────────────────────────────────────────────


def _count_units() -> frozenset[str]:
    from app.modules.bim_hub.service import _COUNT_UNITS

    return _COUNT_UNITS


def _quantity(unit: str, sel: list[rules.Element], quantity_key: str | None):
    from app.modules.bim_hub.link_quantity import UNIT_DIMENSIONS, link_quantity

    count_units = _count_units()
    if quantity_key and unit not in count_units and unit in UNIT_DIMENSIONS:
        # The named quantity is read as the SI value of the unit's dimension (the model stores SI).
        si_key = UNIT_DIMENSIONS[unit][0][0]
        pairs = [(e.key, {si_key: e.quantities.get(quantity_key)}) for e in sel]
    else:
        pairs = [(e.key, e.quantities) for e in sel]
    return link_quantity(unit, pairs, count_units=count_units)


def _rate(row: PriceRow | None, unit: str, currency: str) -> tuple[Decimal | None, list[str], dict | None]:
    from . import estimate

    if row is None:
        return None, ["cost_row_missing"], None
    if currency and row.currency != currency:
        return None, ["currency_mismatch"], None
    if row.mass_basis:
        return None, ["mass_basis"], None
    if estimate.unit_factor(row.unit, unit) is None:
        return None, ["unit_mismatch"], None
    try:
        rate, conv = estimate.converted_rate(row.rate, row.unit, unit, row.currency)
    except (InvalidOperation, ValueError, ZeroDivisionError):
        return None, ["rate_unreadable"], None
    if rate <= 0:
        return None, ["rate_zero"], None
    return rate, [], conv


def _element_record(e: rules.Element) -> dict[str, Any]:
    return {
        "key": e.key,
        "ifc_class": e.ifc_class,
        "type_key": e.type_key,
        "material": e.material,
        "storey": e.storey,
        "phase": e.phase,
        "quantities": {k: str(v) for k, v in sorted(e.quantities.items()) if v is not None},
    }


def input_hash(
    elements: Iterable[rules.Element], mappings: list[dict[str, Any]], prices: Mapping[str, PriceRow], currency: str
) -> str:
    els = sorted((_element_record(e) for e in elements), key=lambda r: r["key"])
    used = sorted({m["cost_item_id"] for m in mappings})
    rows = [prices[i].record() for i in used if i in prices]
    return digest({"engine": ENGINE, "elements": els, "mappings": mappings, "prices": rows, "currency": currency}, 24)


def price(
    elements: Iterable[rules.Element],
    mappings: list[dict[str, Any]],
    prices: Mapping[str, PriceRow],
    *,
    currency: str,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Price validated ``mappings`` over ``elements``. Pure: no clock, no randomness, no I/O.

    Returns ``{"engine", "input_hash", "output_hash", "currency", "lines", "totals", "coverage", ...}``. A line that
    cannot be priced keeps its quantity, has ``unit_rate``/``total`` None and says why in ``flags``; no rate is ever
    invented. Elements a rule set leaves out by default (existing, demolished) are outside coverage unless a mapping
    asks for their phase.
    """
    from app.modules.boq.service import _compute_total

    from . import estimate

    currency = (currency or "").strip().upper()
    els = sorted(elements, key=lambda e: e.key)
    mappings = sorted(mappings, key=lambda m: m["code"])
    ihash = input_hash(els, mappings, prices, currency)
    claimed: Counter[str] = Counter()
    priced_keys: set[str] = set()
    lines: list[dict[str, Any]] = []
    grand = Decimal(0)
    for m in mappings:
        sel = rules.select(els, m["select"])
        lq = _quantity(m["unit"], sel, m.get("quantity_key"))
        row = prices.get(m["cost_item_id"])
        flags: list[str] = []
        if not sel:
            flags.append("no_match")
        elif lq.quantity is None:
            flags.append("quantity_missing" if lq.status != "unit_unsupported" else "unit_unsupported")
        elif lq.missing_count:
            flags.append("elements_without_quantity")
        rate, rflags, conv = _rate(row, m["unit"], currency)
        flags += rflags
        qty = lq.quantity
        total: Decimal | None = None
        if qty is not None and rate is not None:
            total = Decimal(_compute_total(qty, rate))
            grand += total
            priced_keys.update(e.key for e in sel)
        status = STATUS_EMPTY if qty is None else STATUS_PRICED if total is not None else STATUS_UNPRICED
        for e in sel:
            claimed[e.key] += 1
        ids = [e.key for e in sel]
        cost_row = row.record() if row is not None else None
        if cost_row is not None and conv:
            cost_row["unit_conversion"] = conv
        prov = record_provenance.make(
            "model_pricing",
            "oe_design",
            source="design",
            engine=ENGINE,
            input_hash=ihash,
            bim_model_id=model_id,
            element_ids=ids,
            element_count=len(ids),
            quantity=lq.as_record(),
            cost_item_id=m["cost_item_id"] if row is not None else None,
            cost_row=cost_row,
            rule={
                "code": m["code"],
                "version": rule_version(m),
                "select": m["select"],
                "unit": m["unit"],
                "quantity_key": m.get("quantity_key"),
            },
        )
        lines.append(
            {
                "code": m["code"],
                "description": m["description"],
                "unit": m["unit"],
                "quantity": None if qty is None else estimate.dstr(qty),
                "unit_rate": None if rate is None else estimate.dstr(rate),
                "total": None if total is None else estimate.dstr(total),
                "status": status,
                "flags": sorted(set(flags)),
                "provenance": prov,
            }
        )
    in_scope = [e for e in els if not (e.phase in rules._NO_WORK_BY_DEFAULT and claimed[e.key] == 0)]
    unclaimed = Counter(e.ifc_class or e.fields.get("element_type") or "?" for e in in_scope if not claimed[e.key])
    priced_lines = sum(1 for ln in lines if ln["status"] == STATUS_PRICED)
    out = {
        "engine": ENGINE,
        "input_hash": ihash,
        "currency": currency,
        "bim_model_id": model_id,
        "lines": lines,
        "totals": {
            "lines": len(lines),
            "priced_lines": priced_lines,
            "unpriced_lines": len(lines) - priced_lines,
            "total": estimate.dstr(grand),
        },
        "coverage": {
            "elements": len(in_scope),
            "claimed": sum(1 for e in in_scope if claimed[e.key]),
            "priced": sum(1 for e in in_scope if e.key in priced_keys),
            "claimed_twice": sum(1 for e in in_scope if claimed[e.key] > 1),
            "share_priced": _share(sum(1 for e in in_scope if e.key in priced_keys), len(in_scope)),
        },
        "unclaimed_by_class": dict(sorted(unclaimed.items())),
    }
    out["output_hash"] = digest(out, 24)
    return out


def _share(n: int, d: int) -> str:
    return str((Decimal(n) / Decimal(d)).quantize(Decimal("0.0001"))) if d else "0"


def provenance_complete(line: Mapping[str, Any]) -> bool:
    """Whether a priced line names everything a reviewer needs to retrace it (used by tests and the benchmark)."""
    p = record_provenance.read(line.get("metadata") if "metadata" in line else {"provenance": line.get("provenance")})
    if p is None:
        return False
    rule = p.get("rule") or {}
    ids = p.get("element_ids") or []
    ok = bool(p.get("engine") and p.get("input_hash") and rule.get("code") and rule.get("version") and ids)
    if line.get("status", STATUS_PRICED) == STATUS_PRICED:
        row = p.get("cost_row") or {}
        ok = ok and bool(p.get("cost_item_id") and row.get("database") and row.get("rate"))
    return ok
