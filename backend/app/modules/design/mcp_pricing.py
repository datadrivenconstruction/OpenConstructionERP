# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Model pricing for agents: the agent proposes class-to-rate mappings, the server computes everything else.

``propose_boq_from_model`` stores a proposal like any other assistant change: ``build`` loads the model's elements
and the cited cost rows and runs :mod:`.model_pricing`; the person sees the lines, the total and the coverage before
anything is written. The payload pins the engine's input hash, so if the model or a cited rate changes between the
proposal and Apply the proposal is refused as stale instead of writing numbers nobody reviewed. ``apply`` adds one
bill position per mapping with the line's provenance in ``metadata.provenance`` and the element ids linked.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import select

from app.modules.erp_chat.actions.base import (
    ActionConflictError,
    ActionContext,
    ActionDraft,
    ActionNotFoundError,
    ActionSpec,
    ActionValidationError,
    AppliedResult,
    coerce_uuid,
    make_field,
    make_note,
)

from . import model_pricing as mp

SELECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "Which elements: any of ifc_class, type_key_prefix, type_key_not_prefix, material_contains (lists of "
        "strings), storey (string), phase (list of new/existing/demolished/temporary), key_matches (regex), "
        "where (list of {field, op, value}), any_of (list of selectors)."
    ),
}
MAPPING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "code": {"type": "string", "description": "Your id for the line, e.g. ext_walls."},
        "description": {"type": "string", "maxLength": 500, "description": "Line text the estimator reads."},
        "select": SELECT_SCHEMA,
        "unit": {"type": "string", "description": "Line unit, e.g. m2, m3, m, kg, pcs."},
        "quantity_key": {
            "type": "string",
            "description": "Optional element quantity to read, e.g. NetSideArea; default is the unit's SI quantity.",
        },
        "cost_item_id": {"type": "string", "format": "uuid", "description": "Cost database row that prices it."},
    },
    "required": ["code", "select", "unit", "cost_item_id"],
}


async def load_inputs(session, project, model_id: uuid.UUID, mappings: list[dict[str, Any]]):
    """Elements of a model of ``project`` and the cost rows the mappings cite, read as the caller."""
    from app.core import cost_scope
    from app.modules.bim_hub.models import BIMModel
    from app.modules.costs.models import CostCatalog

    from .estimate import load_elements

    model = await session.get(BIMModel, model_id)
    if model is None or model.project_id != project.id:
        raise ActionNotFoundError("Model not found in this project.", code="model_not_found")
    elements = await load_elements(session, model_id)
    prices: dict[str, mp.PriceRow] = {}
    for cid in sorted({m["cost_item_id"] for m in mappings}):
        item = await cost_scope.get_cost_item(session, cid)
        if item is None:
            continue  # the line is shown unpriced with cost_row_missing
        name = None
        if item.catalog_id is not None:
            name = (
                await session.execute(select(CostCatalog.name).where(CostCatalog.id == item.catalog_id))
            ).scalar_one_or_none()
        prices[cid] = mp.PriceRow.from_item(item, name)
    return elements, prices


async def element_keys(session, model_id: uuid.UUID, ids: list[uuid.UUID]) -> set[str]:
    """Stable ids of the given elements of a model, the key the pricing rules select by."""
    from app.modules.bim_hub.models import BIMElement

    rows = await session.execute(
        select(BIMElement.stable_id).where(BIMElement.model_id == model_id, BIMElement.id.in_(ids))
    )
    return set(rows.scalars())


def project_currency(project) -> str:
    return (getattr(project, "currency", None) or "").strip().upper()


class ModelPricingSpec(ActionSpec):
    """Bill lines from a BIM model, priced from the cost database; the agent supplies only the mappings."""

    action_type: ClassVar[str] = "boq.model_pricing"
    tool_name: ClassVar[str] = "propose_boq_from_model"
    entity_type: ClassVar[str] = "boq"
    apply_permissions: ClassVar[tuple[str, ...]] = ("boq.update",)
    modules: ClassVar[tuple[str, ...]] = ("oe_boq", "oe_bim_hub")
    tool_description: ClassVar[str] = (
        "Propose bill lines priced from a BIM model. Give one mapping per line: which elements (select), the unit, "
        "and the cost database row (cost_item_id) that prices it. Do NOT give quantities, rates or totals: the "
        "server reads quantities from the model and rates from the cost row and refuses any number you send. "
        "Call preview_boq_from_model first to see the result and which element classes are still unmapped. "
        "Nothing is written until a person applies the proposal."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID."},
        "model_id": {"type": "string", "description": "BIM model UUID in that project."},
        "boq_id": {"type": "string", "description": "Bill the lines go into."},
        "mappings": {"type": "array", "minItems": 1, "maxItems": mp.MAX_MAPPINGS, "items": MAPPING_SCHEMA},
        "input_hash": {
            "type": "string",
            "description": "Optional: the input_hash from the preview; refused if the model or rates changed since.",
        },
    }
    required_args: ClassVar[tuple[str, ...]] = ("project_id", "model_id", "boq_id", "mappings")

    async def _compute(self, ctx: ActionContext, args: dict[str, Any]):
        from app.modules.erp_chat.actions._boq import resolve_bill
        from app.modules.erp_chat.actions._common import resolve_project
        from app.modules.erp_chat.regions import region_scope

        project = await resolve_project(ctx, args)
        model_id = coerce_uuid(args.get("model_id"))
        if model_id is None:
            raise ActionValidationError("model_id must be a model UUID.", code="validation_error")
        try:
            mappings = mp.validate_mappings(args.get("mappings"))
        except mp.MappingError as exc:
            raise ActionValidationError(str(exc)[:500], code="validation_error") from exc
        bill = await resolve_bill(ctx, project.id, args)
        if bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
        elements, prices = await load_inputs(ctx.session, project, model_id, mappings)
        scope = region_scope(args, model_id)
        if scope is not None:
            keys = await element_keys(ctx.session, model_id, scope)
            elements = [e for e in elements if e.key in keys]
        result = mp.price(elements, mappings, prices, currency=project_currency(project), model_id=str(model_id))
        pinned = args.get("input_hash")
        if pinned and pinned != result["input_hash"]:
            raise ActionConflictError(
                "The model or a cited rate changed since this was computed; preview again.", code="stale_input"
            )
        return project, bill, model_id, mappings, result, scope

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior=None) -> ActionDraft:
        project, bill, model_id, mappings, result, scope = await self._compute(ctx, args)
        cur = project_currency(project) or None
        cov = result["coverage"]
        fields = [
            make_field("lines", "number", result["totals"]["lines"]),
            make_field("priced_lines", "number", result["totals"]["priced_lines"]),
            make_field("total", "money", float(Decimal(result["totals"]["total"])), currency=cur),
            make_field("coverage", "text", f"{cov['priced']}/{cov['elements']}"),
        ]
        notes = [make_note("unpriced_lines")] if result["totals"]["unpriced_lines"] else []
        return ActionDraft(
            payload={
                "project_id": str(project.id),
                "model_id": str(model_id),
                "boq_id": str(bill.id),
                "mappings": mappings,
                "input_hash": result["input_hash"],
                "scope_element_ids": [str(i) for i in scope] if scope is not None else None,
            },
            fields=fields,
            project_id=project.id,
            subtitle=bill.name,
            notes=notes,
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        from app.modules.erp_chat.actions._boq import verify_bill_access

        ctx.require_permissions(self.apply_permissions)
        boq_id = coerce_uuid(payload.get("boq_id"))
        if boq_id is None:
            raise ActionNotFoundError(code="boq_not_found")
        await verify_bill_access(ctx, boq_id)

    async def apply(self, ctx: ActionContext, action, draft: ActionDraft) -> AppliedResult:
        from app.modules.boq.schemas import PositionCreate
        from app.modules.boq.service import BOQService, _compute_total
        from app.modules.erp_chat.actions._boq import AI_SOURCE, bill_lines, next_ordinal

        # build ran again on the stored payload just before this, so the pinned hash still holds.
        project, bill, model_id, _mappings, result, _scope = await self._compute(ctx, draft.payload)
        svc = BOQService(ctx.session)
        taken = {ln.ordinal for ln in await bill_lines(ctx, bill.id)}
        ids: list[str] = []
        for ln in result["lines"]:
            ordinal = next_ordinal(None, taken)
            taken.add(ordinal)
            prov = {**ln["provenance"], "ai_action_id": str(action.id), "approved_by": str(ctx.user_id)}
            pos = await svc.add_position(
                PositionCreate(
                    boq_id=bill.id,
                    ordinal=ordinal,
                    description=ln["description"],
                    unit=ln["unit"],
                    quantity=0,
                    unit_rate=Decimal(0),
                    source=AI_SOURCE,
                    confidence=action.confidence,
                    cad_element_ids=list(prov["element_ids"]),
                    metadata={"provenance": prov, "model_pricing_flags": ln["flags"]},
                )
            )
            # Exact strings, not the float the create schema takes.
            qs, rs = ln["quantity"] or "0", ln["unit_rate"] or "0"
            await svc.position_repo.update_fields(
                pos.id, quantity=qs, unit_rate=rs, total=_compute_total(qs, rs), cad_model_id=str(model_id)
            )
            ids.append(str(pos.id))
        await ctx.session.flush()
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(bill.id),
            label=bill.name,
            url=f"/boq/{bill.id}",
            after_state={
                "positions": ids,
                "input_hash": result["input_hash"],
                "output_hash": result["output_hash"],
                "total": result["totals"]["total"],
            },
            audit_action="updated",
        )
