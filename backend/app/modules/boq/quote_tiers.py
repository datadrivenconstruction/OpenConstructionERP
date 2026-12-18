# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Three-tier quote export: low, mid and high variants of one bill side by side.

A tier is a BOQ variant (a branch of the main bill, see :mod:`branch_service`)
priced with a different material grade. The export puts the variants next to
each other in two views: the cost split of each tier (main material, auxiliary
material, labour, equipment, subcontract, site costs, markups and taxes) and a
position-by-position table.

The split is read from the resource rows of each position (per-unit norms times
the position quantity). A material row is auxiliary when it says so in
``material_role`` (on the row or in its ``metadata``); every other material is
main. Whatever the resources do not explain stays in ``other``, so the
categories always add up to the bill.

Country rules plug in with :func:`register_site_cost_rule`: a rule takes the
position metadata and says whether the whole position is a site cost (a lump
sum measure item, for instance). The neutral rule is ``cost_nature == "site"``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.core.i18n import t
from app.core.regional_format import format_timestamp, number_style
from app.core.register_export import RegisterColumn, RegisterDocument, country_date_format, format_amount
from app.modules.boq.branch_diff import lineage_of, to_decimal

SPLIT_CATEGORIES: tuple[str, ...] = (
    "material_main",
    "material_auxiliary",
    "labour",
    "equipment",
    "subcontract",
    "site_costs",
    "other",
)
MARKUPS = "markups"
TIER_KEYS: tuple[str, ...] = ("low", "mid", "high")

SiteCostRule = Callable[[Mapping[str, Any]], bool]
_SITE_RULES: dict[str, SiteCostRule] = {}

_LABOUR = {"labor", "labour", "operator", "work", "lohn", "arbeit"}
_EQUIPMENT = {"equipment", "plant", "machinery", "machine"}
_SUBCONTRACT = {"subcontractor", "subcontract"}
_ZERO = Decimal(0)


def register_site_cost_rule(name: str, rule: SiteCostRule) -> None:
    """Register (or replace) a country rule that marks a whole position as a site cost."""
    _SITE_RULES[name] = rule


def is_site_cost(metadata: Mapping[str, Any]) -> bool:
    if str(metadata.get("cost_nature") or "").lower() == "site":
        return True
    return any(rule(metadata) for rule in _SITE_RULES.values())


def resource_category(resource: Mapping[str, Any]) -> str:
    """The split category of one resource row."""
    kind = str(resource.get("type") or resource.get("resource_type") or "").strip().lower()
    if kind in _LABOUR:
        return "labour"
    if kind in _EQUIPMENT:
        return "equipment"
    if kind in _SUBCONTRACT:
        return "subcontract"
    if kind in {"material", "materials"}:
        nested = resource.get("metadata")
        role = resource.get("material_role") or (nested.get("material_role") if isinstance(nested, Mapping) else None)
        return "material_auxiliary" if str(role or "").lower() == "auxiliary" else "material_main"
    return "other"


def split_position(metadata: Mapping[str, Any] | None, quantity: Any, total: Any) -> dict[str, Decimal]:
    """Split one priced position into the categories; the parts add up to ``total``."""
    meta = metadata if isinstance(metadata, Mapping) else {}
    amount = to_decimal(total)
    if is_site_cost(meta):
        return {"site_costs": amount}
    resources = [r for r in meta.get("resources") or [] if isinstance(r, Mapping)]
    qty = to_decimal(quantity)
    out: dict[str, Decimal] = {}
    for res in resources:
        per_unit = to_decimal(res.get("total")) or to_decimal(res.get("quantity") or 1) * to_decimal(
            res.get("unit_rate")
        )
        category = resource_category(res)
        out[category] = out.get(category, _ZERO) + per_unit * qty
    rest = amount - sum(out.values(), _ZERO)
    if rest:
        out["other"] = out.get("other", _ZERO) + rest
    return out


@dataclass
class Tier:
    """One variant of the bill, ready to print."""

    key: str
    name: str
    split: dict[str, Decimal] = field(default_factory=dict)
    markups: Decimal = _ZERO
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def total(self) -> Decimal:
        return sum(self.split.values(), _ZERO) + self.markups


def tier_from_structured(key: str, name: str, structured: Any) -> Tier:
    """Build a tier from a ``BOQWithSections`` (or its dict form)."""

    def get(obj: Any, attr: str, default: Any = None) -> Any:
        return obj.get(attr, default) if isinstance(obj, Mapping) else getattr(obj, attr, default)

    positions: list[Any] = list(get(structured, "positions", []) or [])
    for section in get(structured, "sections", []) or []:
        positions.extend(get(section, "positions", []) or [])
    parents = {str(get(p, "parent_id")) for p in positions if get(p, "parent_id") is not None}
    tier = Tier(key=key, name=name)
    for pos in positions:
        meta = get(pos, "metadata", {}) or {}
        if str(get(pos, "id")) in parents or meta.get("type") == "section":
            continue
        qty, total = get(pos, "quantity"), get(pos, "total")
        for category, amount in split_position(meta, qty, total).items():
            tier.split[category] = tier.split.get(category, _ZERO) + amount
        row_key = lineage_of(meta, str(get(pos, "id")))
        tier.rows[row_key] = {
            "ordinal": str(get(pos, "ordinal") or ""),
            "description": str(get(pos, "description") or ""),
            "unit": str(get(pos, "unit") or ""),
            "quantity": to_decimal(qty),
            "total": to_decimal(total),
        }
    tier.markups = sum((to_decimal(get(m, "amount")) for m in get(structured, "markups", []) or []), _ZERO)
    return tier


def summary_rows(tiers: Sequence[Tier]) -> list[list[Any]]:
    """One row per category with each tier's amount; categories no tier uses are left out."""
    rows: list[list[Any]] = []
    for category in (*SPLIT_CATEGORIES, MARKUPS):
        values = [tier.markups if category == MARKUPS else tier.split.get(category, _ZERO) for tier in tiers]
        if any(values):
            rows.append([category, *values])
    return rows


def comparison_document(
    tiers: Sequence[Tier],
    *,
    view: str,
    project_name: str,
    country: str | None,
    currency: str,
    locale: str,
) -> RegisterDocument:
    """The register for the summary or the positions view of the tiers."""

    def tr(key: str, **kwargs: Any) -> str:
        return t(f"boq.quote_tiers.{key}", locale=locale, **kwargs)

    def shared(key: str) -> str:
        return t(f"boq.branch.export.{key}", locale=locale)

    style = number_style(country, currency)
    heads = [tr(f"tier_{tier.key}") for tier in tiers]
    if view == "positions":
        columns = [
            RegisterColumn(shared("col_ordinal"), nobreak=True, xlsx_width=12),
            RegisterColumn(shared("col_description"), weight=3.0, wrap=True, xlsx_width=48),
            RegisterColumn(shared("col_unit"), xlsx_width=8),
            *[RegisterColumn(h, kind="money", total=True) for h in heads],
        ]
        keys: list[str] = []
        for tier in tiers:
            keys.extend(k for k in tier.rows if k not in keys)
        rows = []
        for key in keys:
            ref = next(tier.rows[key] for tier in tiers if key in tier.rows)
            rows.append(
                [ref["ordinal"], ref["description"], ref["unit"]]
                + [tier.rows[key]["total"] if key in tier.rows else None for tier in tiers]
            )
        title = tr("title_positions")
    else:
        columns = [
            RegisterColumn(tr("col_category"), weight=3.0, wrap=True, xlsx_width=34),
            *[RegisterColumn(h, kind="money", total=True) for h in heads],
        ]
        rows = [[tr(f"cat_{row[0]}"), *row[1:]] for row in summary_rows(tiers)]
        title = tr("title_summary")
    details = [(shared("project"), project_name or "-")]
    details += [
        (h, f"{tier.name}: {format_amount(tier.total, style, currency)}") for h, tier in zip(heads, tiers, strict=True)
    ]
    return RegisterDocument(
        title=title,
        columns=columns,
        rows=rows,
        details=details,
        locale=locale,
        number_style=style,
        generated=format_timestamp(datetime.now(UTC), country),
        date_format=country_date_format(country) or "%Y-%m-%d",
        empty_text=tr("empty"),
        sheet_title=title,
        totals_label=shared("total"),
        currency=currency,
    )


def tiers_in_order(named: Iterable[tuple[str, Any, str]]) -> list[Tier]:
    """``(key, structured, name)`` triples to tiers, low to high."""
    order = {k: i for i, k in enumerate(TIER_KEYS)}
    return [tier_from_structured(k, n, s) for k, s, n in sorted(named, key=lambda x: order[x[0]])]
