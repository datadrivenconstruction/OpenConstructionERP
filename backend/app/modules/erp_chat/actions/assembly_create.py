# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``assembly.create`` - the assistant drafts an assembly, a person creates it.

The model names the components and their quantity per assembly unit with a one-line
derivation. It never supplies a price. ``build`` prices every component from real data,
in this order, and records where each price came from:

1. the user's own resource catalog (``oe_catalog_resource``),
2. an installed cost database (``oe_costs_item``: CWICR, regional packs),
3. a price the user typed on the card (source ``user``).

A component with none of these stays unpriced and the card asks for the user's price.
When a region is given and a regional index row exists for it (``oe_regional_indices``),
the factor is applied to cost-database prices from another region and stated with its
source and date. Component totals and the rate use the assemblies module's own functions.

Apply creates the assembly through ``AssemblyService`` and, only for rows the user ticked,
a new catalog resource. Undo deletes both while the assembly still holds the applied rate.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy import select

from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    ActionDraft,
    ActionSpec,
    AppliedResult,
    FieldErrors,
    coerce_uuid,
    make_field,
    make_note,
    parse_text,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

RESOURCE_TYPES: tuple[str, ...] = ("material", "labor", "equipment", "subcontract", "other")
_MAX_COMPONENTS = 40
_WORD = re.compile(r"[\w]+", re.UNICODE)


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() and out >= 0 else None


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall((text or "").lower()) if len(w) > 1][:6]


def _same_unit(a: str | None, b: str | None) -> bool:
    norm = lambda u: (u or "").strip().lower().replace(".", "").replace(" ", "")  # noqa: E731
    return norm(a) == norm(b)


def apply_region_factor(price: Decimal, factor: dict[str, Any] | None) -> tuple[Decimal, dict[str, Any] | None]:
    """Price times a stated regional factor; without a factor the price is unchanged."""
    if not factor:
        return price, None
    value = _dec(factor.get("factor"))
    if value is None or value == 0:
        return price, None
    return price * value, factor


def price_component(
    comp: dict[str, Any],
    *,
    catalog: dict[str, Any] | None,
    cost_item: dict[str, Any] | None,
    region_factor: dict[str, Any] | None,
) -> dict[str, Any]:
    """Pick the price for one component and say where it came from. No source means no price."""
    row = dict(comp)
    row["unit_price"] = None
    row["source"] = None
    row["region_factor"] = None
    row["new_resource"] = False
    if catalog is not None:
        row["catalog_resource_id"] = catalog["id"]
        row["unit_price"] = str(catalog["price"])
        row["source"] = {
            "kind": "catalog",
            "name": catalog.get("name"),
            "region": catalog.get("region"),
            "date": catalog.get("date"),
            "unit": catalog.get("unit"),
            "currency": catalog.get("currency"),
            "label": catalog.get("source") or "catalog",
        }
        return row
    if cost_item is not None:
        price = Decimal(str(cost_item["price"]))
        factor = region_factor if cost_item.get("region") != (region_factor or {}).get("region") else None
        price, used = apply_region_factor(price, factor)
        row["cost_item_id"] = cost_item["id"]
        row["unit_price"] = str(price)
        row["region_factor"] = used
        row["source"] = {
            "kind": "cost_db",
            "name": cost_item.get("name"),
            "code": cost_item.get("code"),
            "region": cost_item.get("region"),
            "date": cost_item.get("date"),
            "unit": cost_item.get("unit"),
            "currency": cost_item.get("currency"),
            "label": cost_item.get("source") or "cost database",
        }
        return row
    user_price = _dec(comp.get("user_unit_price"))
    if user_price is not None:
        row["unit_price"] = str(user_price)
        row["source"] = {"kind": "user", "unit": comp.get("unit"), "label": "user"}
        return row
    row["new_resource"] = True
    return row


def component_total(row: dict[str, Any]) -> Decimal | None:
    """The assemblies module's own typed total for a priced row, None while unpriced."""
    from app.modules.assemblies.service import _compute_typed_total

    if row.get("unit_price") is None:
        return None
    meta = {"waste_pct": row["waste_pct"]} if row.get("waste_pct") else {}
    return Decimal(
        _compute_typed_total(
            resource_type=row.get("resource_type"),
            factor=1.0,
            quantity=float(row["quantity"]),
            unit_cost=Decimal(row["unit_price"]),
            metadata=meta,
        )
    )


async def find_catalog(session: Any, name: str, unit: str, resource_id: uuid.UUID | None) -> dict[str, Any] | None:
    """The user's own catalog resource for this component: by id, else every name word and the unit."""
    from app.modules.catalog.models import CatalogResource

    stmt = select(CatalogResource).where(CatalogResource.is_active.is_(True))
    if resource_id is not None:
        stmt = stmt.where(CatalogResource.id == resource_id)
    else:
        words = _words(name)
        if not words:
            return None
        for word in words:
            stmt = stmt.where(CatalogResource.name.ilike(f"%{word}%"))
    for res in (await session.execute(stmt.limit(10))).scalars():
        price = _dec(res.base_price)
        if price is None or price == 0 or (resource_id is None and not _same_unit(res.unit, unit)):
            continue
        return {
            "id": str(res.id),
            "name": res.name,
            "price": price,
            "unit": res.unit,
            "currency": res.currency,
            "region": res.region,
            "source": res.source,
            "date": res.updated_at.date().isoformat() if getattr(res, "updated_at", None) else None,
        }
    return None


async def find_cost_item(session: Any, name: str, unit: str, region: str | None) -> dict[str, Any] | None:
    """An installed cost-database item: every name word and the unit; the region's own row first."""
    from app.modules.costs.models import CostItem

    words = _words(name)
    if not words:
        return None
    stmt = select(CostItem).where(CostItem.is_active.is_(True))
    for word in words:
        stmt = stmt.where(CostItem.description.ilike(f"%{word}%"))
    hits = [
        c
        for c in (await session.execute(stmt.limit(25))).scalars()
        if _same_unit(c.unit, unit) and (_dec(c.rate) or 0) > 0
    ]
    if not hits:
        return None
    hits.sort(key=lambda c: 0 if region and (c.region or "").lower() == region.lower() else 1)
    c = hits[0]
    return {
        "id": str(c.id),
        "code": c.code,
        "name": c.description[:200],
        "price": _dec(c.rate),
        "unit": c.unit,
        "currency": c.currency,
        "region": c.region,
        "source": c.source,
        "date": c.updated_at.date().isoformat() if getattr(c, "updated_at", None) else None,
    }


async def find_region_factor(session: Any, region: str | None) -> dict[str, Any] | None:
    """The latest stored regional index for ``region`` (any category row named 'all' or the first)."""
    from app.modules.costs.models import RegionalIndex

    if not region:
        return None
    stmt = (
        select(RegionalIndex)
        .where(RegionalIndex.region_code.ilike(region.strip()))
        .order_by(RegionalIndex.effective_date.desc())
    )
    rows = list((await session.execute(stmt.limit(20))).scalars())
    if not rows:
        return None
    row = next((r for r in rows if (r.category or "").lower() in ("all", "total", "general")), rows[0])
    return {
        "region": row.region_code,
        "factor": str(row.factor),
        "category": row.category,
        "source": row.source,
        "date": row.effective_date.isoformat() if row.effective_date else None,
    }


class AssemblyCreateSpec(ActionSpec):
    """Propose a new assembly priced from the user's catalog and installed cost databases."""

    action_type: ClassVar[str] = "assembly.create"
    tool_name: ClassVar[str] = "propose_create_assembly"
    tool_description: ClassVar[str] = (
        "Propose a new assembly (a reusable priced recipe per unit), e.g. 'paver driveway per SF' or "
        "'gunite pool shell per SF'. List every component with its resource type, unit, quantity per ONE "
        "assembly unit and a one-line derivation (e.g. '8 in base = 0.667 ft x 1 SF / 27 = 0.0247 CY, +10% "
        "compaction'), plus waste % for materials. Never give prices: the system prices each component from "
        "the user's catalog, then installed cost databases, and states the source; components without data "
        "are shown as needing the user's price. Use imperial units when the project is imperial, metric "
        "otherwise. If the assembly unit or a key specification is missing, ask ONE short question instead "
        "of calling this tool. Pass the region the user named (e.g. 'US-CA-SF') so a stated regional factor "
        "can be applied."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID, optional (assemblies are company-wide)."},
        "name": {"type": "string", "maxLength": 255, "description": "Assembly name."},
        "unit": {"type": "string", "maxLength": 20, "description": "Assembly unit, e.g. SF, m2, CY, EA."},
        "category": {"type": "string", "maxLength": 100, "description": "Category, e.g. Hardscape, Pools."},
        "currency": {"type": "string", "maxLength": 10, "description": "Currency code of the project."},
        "region": {"type": "string", "maxLength": 64, "description": "Region code or name the user named."},
        "assumptions": {"type": "array", "items": {"type": "string", "maxLength": 300}, "maxItems": 10},
        "components": {
            "type": "array",
            "maxItems": _MAX_COMPONENTS,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "maxLength": 300},
                    "resource_type": {"type": "string", "enum": list(RESOURCE_TYPES)},
                    "unit": {"type": "string", "maxLength": 20},
                    "quantity": {"type": "number", "minimum": 0},
                    "derivation": {"type": "string", "maxLength": 300},
                    "waste_pct": {"type": "number", "minimum": 0, "maximum": 100},
                    "catalog_resource_id": {"type": "string"},
                },
                "required": ["name", "resource_type", "unit", "quantity"],
            },
        },
    }
    required_args: ClassVar[tuple[str, ...]] = ("name", "unit", "components")
    entity_type: ClassVar[str] = "assembly"
    apply_permissions: ClassVar[tuple[str, ...]] = ("assemblies.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("assemblies.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_assemblies",)
    patch_aliases: ClassVar[frozenset[str]] = frozenset({"components", "create_resources"})

    async def build(
        self,
        ctx: ActionContext,
        args: dict[str, Any],
        *,
        prior: ChatAction | None = None,
    ) -> ActionDraft:
        errors = FieldErrors()
        name = parse_text(args, "name", errors, required=True, max_length=255)
        unit = parse_text(args, "unit", errors, required=True, max_length=20)
        category = parse_text(args, "category", errors, max_length=100) or ""
        currency = (parse_text(args, "currency", errors, max_length=10) or "").upper()
        region = parse_text(args, "region", errors, max_length=64)
        raw = args.get("components")
        if not isinstance(raw, list) or not raw or len(raw) > _MAX_COMPONENTS:
            errors.add("components", "required")
        errors.raise_if_any()

        comps: list[dict[str, Any]] = []
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                errors.add(f"components.{i}", "required")
                continue
            qty = _dec(item.get("quantity"))
            cname = str(item.get("name") or "").strip()[:300]
            cunit = str(item.get("unit") or "").strip()[:20]
            rtype = str(item.get("resource_type") or "other").lower()
            if qty is None or not cname or not cunit:
                errors.add(f"components.{i}", "required")
                continue
            comps.append(
                {
                    "name": cname,
                    "resource_type": rtype if rtype in RESOURCE_TYPES else "other",
                    "unit": cunit,
                    "quantity": str(qty),
                    "derivation": str(item.get("derivation") or "")[:300],
                    "waste_pct": str(_dec(item.get("waste_pct")) or "") or None,
                    "catalog_resource_id": item.get("catalog_resource_id"),
                    "user_unit_price": item.get("user_unit_price"),
                }
            )
        errors.raise_if_any()

        factor = await find_region_factor(ctx.session, region)
        rows: list[dict[str, Any]] = []
        for comp in comps:
            catalog = await find_catalog(
                ctx.session, comp["name"], comp["unit"], coerce_uuid(comp.get("catalog_resource_id"))
            )
            cost = None if catalog else await find_cost_item(ctx.session, comp["name"], comp["unit"], region)
            row = price_component(comp, catalog=catalog, cost_item=cost, region_factor=factor)
            total = component_total(row)
            row["cost"] = str(total) if total is not None else None
            rows.append(row)

        priced = [Decimal(r["cost"]) for r in rows if r["cost"] is not None]
        missing = [r["name"] for r in rows if r["unit_price"] is None]
        rate = str(sum(priced, Decimal("0"))) if not missing else None
        create_resources = [int(i) for i in (args.get("create_resources") or []) if str(i).isdigit()]
        create_resources = [i for i in create_resources if 0 <= i < len(rows) and rows[i]["new_resource"]]
        if not currency:
            currency = next((r["source"].get("currency") for r in rows if r["source"]), None) or ""
        assumptions = [str(a)[:300] for a in (args.get("assumptions") or [])][:10]

        payload: dict[str, Any] = {
            "project_id": str(ctx.project_id) if ctx.project_id else None,
            "name": name,
            "unit": unit,
            "category": category,
            "currency": currency,
            "region": region,
            "components": rows,
            "create_resources": create_resources,
            "rate": rate,
            "region_factor": factor,
            "assumptions": assumptions,
        }
        notes = []
        if missing:
            notes.append(make_note("assembly_needs_prices", params={"names": ", ".join(missing)}, tone="warning"))
        if region and factor is None:
            notes.append(make_note("assembly_no_region_factor", params={"region": region}, tone="warning"))
        fields = [
            make_field("name", "text", name, editable=True, required=True),
            make_field("unit", "text", unit, editable=True, required=True),
            make_field("category", "text", category, editable=True),
            make_field("unit_rate", "money", rate, currency=currency, unit=unit),
        ]
        return ActionDraft(
            payload=payload,
            fields=fields,
            project_id=coerce_uuid(payload["project_id"]),
            subtitle=name,
            notes=notes,
            kind="assembly",
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        missing = [r for r in payload.get("components") or [] if r.get("unit_price") is None]
        if missing:
            raise ActionConflictError(code="assembly_unpriced")

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.assemblies.schemas import AssemblyCreate, ComponentCreate
        from app.modules.assemblies.service import AssemblyService
        from app.modules.catalog.models import CatalogResource

        payload = draft.payload
        created_resources: list[str] = []
        rows = payload["components"]
        for i in payload.get("create_resources") or []:
            row = rows[i]
            res = CatalogResource(
                resource_code=f"AI-{uuid.uuid4().hex[:10].upper()}",
                name=row["name"][:500],
                resource_type=row["resource_type"],
                category=payload.get("category") or "General",
                unit=row["unit"],
                base_price=row["unit_price"],
                currency=payload.get("currency") or "",
                source="user",
                region=payload.get("region"),
                metadata_={"via": "ai_assistant", "ai_action_id": str(action.id)},
            )
            ctx.session.add(res)
            await ctx.session.flush()
            row["catalog_resource_id"] = str(res.id)
            created_resources.append(str(res.id))

        service = AssemblyService(ctx.session)
        assembly = await service.create_assembly(
            AssemblyCreate(
                code=f"AI-{uuid.uuid4().hex[:8].upper()}",
                name=payload["name"],
                unit=payload["unit"],
                category=payload.get("category") or "",
                currency=payload.get("currency") or "EUR",
                description="; ".join(payload.get("assumptions") or []),
                metadata={"via": "ai_assistant", "ai_action_id": str(action.id), "region": payload.get("region")},
            ),
            owner_id=str(ctx.user_id),
        )
        for row in rows:
            await service.add_component(
                assembly.id,
                ComponentCreate(
                    description=row["name"][:500],
                    unit=row["unit"],
                    quantity=float(row["quantity"]),
                    unit_cost=Decimal(row["unit_price"]),
                    resource_type=row["resource_type"],
                    catalog_resource_id=coerce_uuid(row.get("catalog_resource_id")),
                    cost_item_id=coerce_uuid(row.get("cost_item_id")),
                    metadata={
                        "waste_pct": row.get("waste_pct"),
                        "derivation": row.get("derivation"),
                        "price_source": row.get("source"),
                        "region_factor": row.get("region_factor"),
                    },
                ),
            )
        fresh = await service.get_assembly(assembly.id)
        return AppliedResult(
            entity_type="assembly",
            entity_id=str(assembly.id),
            label=assembly.name,
            url=f"/assemblies/{assembly.id}",
            after_state={"total_rate": str(fresh.total_rate), "created_resources": created_resources},
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.assemblies.service import AssemblyService
        from app.modules.catalog.models import CatalogResource

        assembly_id = coerce_uuid(action.applied_entity_id)
        state = (action.result or {}).get("after_state") or {}
        service = AssemblyService(ctx.session)
        if assembly_id is None:
            raise ActionConflictError(code="target_missing")
        assembly = await service.get_assembly(assembly_id)
        if str(assembly.total_rate) != str(state.get("total_rate")):
            raise ActionConflictError(code="changed_since_apply")
        await service.delete_assembly(assembly_id)
        for rid in state.get("created_resources") or []:
            res = await ctx.session.get(CatalogResource, coerce_uuid(rid))
            if res is not None:
                await ctx.session.delete(res)
        await ctx.session.flush()
        return None
