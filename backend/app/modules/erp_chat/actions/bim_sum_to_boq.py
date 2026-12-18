# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``bim.sum_to_boq`` - the assistant sums a quantity over filtered BIM elements and proposes a BOQ line.

"Concrete volume of all slabs on level 2": the elements of one model are filtered by type and
storey, the chosen quantity (volume, area, length or count) is summed from what the model
carries, and the result becomes one BOQ position linked to those elements. The sum is
computed from stored element quantities only; elements that carry no value are counted and
named in a note, never estimated.

Applying needs ``boq.update`` (the position) and ``bim.create`` (the links), as the two REST
routes do. Undo removes the links and deletes the position while it is unchanged
(``boq.delete`` and ``bim.delete``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy import select

from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions._boq import get_line, position_url, resolve_bill, verify_bill_access
from app.modules.erp_chat.actions._common import pending_payloads, resolve_project
from app.modules.erp_chat.actions._doc import (
    add_position,
    ai_metadata,
    assign_ordinals,
    check_positions_unchanged,
    default_section,
    delete_positions,
)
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
    decimal_str,
    make_field,
    make_note,
    parse_enum,
    parse_text,
    to_number,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

_KINDS = tuple(labels.OPTIONS["quantity_kind"])
_UNIT_OF = {"volume": "m3", "area": "m2", "length": "m", "count": "pcs"}
MAX_ELEMENTS = 20000


def element_quantity(quantities: Any, kind: str) -> Decimal | None:
    """One element's value of ``kind`` from its stored quantities, or None when it has none."""
    from app.modules.bim_hub.quantity_fallback import derive_quantities_from_columns

    if not isinstance(quantities, dict):
        return None
    value = derive_quantities_from_columns(quantities).get(kind)
    return Decimal(str(value)) if value is not None else None


def region_scope(args: dict[str, Any], model_id: uuid.UUID) -> list[uuid.UUID] | None:
    """Element ids a BIM region of this model limits the sum to, or ``None`` for the whole model.

    The person's region (``_region``, added by the server) wins; a stored payload carries the
    same set as ``scope_element_ids``.
    """
    raw: Any = None
    region = args.get("_region")
    if isinstance(region, dict) and region.get("kind") == "bim" and str(region.get("doc_id")) == str(model_id):
        raw = region.get("element_ids")
    elif isinstance(args.get("scope_element_ids"), list):
        raw = args["scope_element_ids"]
    if not isinstance(raw, list):
        return None
    out = [u for u in (coerce_uuid(v) for v in raw[:MAX_ELEMENTS]) if u is not None]
    return out or None


class BIMSumToBOQSpec(ActionSpec):
    """Propose one BOQ line holding the summed quantity of filtered BIM elements, linked to them."""

    action_type: ClassVar[str] = "bim.sum_to_boq"
    tool_name: ClassVar[str] = "propose_bim_sum_quantity"
    tool_description: ClassVar[str] = (
        "Sum a quantity (volume, area, length or count) over the elements of a BIM model that match an element "
        "type and/or a storey, e.g. 'concrete volume of all slabs on level 2', and propose one BOQ line with "
        "that total, linked to those elements. Nothing is saved until the user applies the card. Filters are "
        "case-insensitive substrings of the element type and storey name."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "model_id": {"type": "string", "description": "UUID of the BIM model (the open document)."},
        "element_type": {"type": "string", "description": "Element class, e.g. 'slab', 'wall', 'IfcSlab'."},
        "storey": {"type": "string", "description": "Storey name, e.g. 'Level 2'."},
        "quantity_kind": {"type": "string", "enum": list(_KINDS), "description": "What to sum."},
        "description": {"type": "string", "maxLength": 5000, "description": "Text of the BOQ line."},
        "boq_id": {"type": "string", "description": "UUID of the bill of quantities."},
        "boq": {"type": "string", "description": "Name of the bill, when you do not have its id."},
    }
    required_args: ClassVar[tuple[str, ...]] = ("model_id", "quantity_kind")
    entity_type: ClassVar[str] = "position"
    apply_permissions: ClassVar[tuple[str, ...]] = ("boq.update", "bim.create")
    revert_permissions: ClassVar[tuple[str, ...]] = ("boq.delete", "bim.delete")
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_boq", "oe_bim_hub")

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.bim_hub.models import BIMElement, BIMModel

        project = await resolve_project(ctx, args)
        model_id = coerce_uuid(args.get("model_id"))
        model = await ctx.session.get(BIMModel, model_id) if model_id else None
        if model is None or model.project_id != project.id:
            raise ActionNotFoundError(code="model_not_found")
        bill = await resolve_bill(ctx, project.id, args)
        if bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})

        errors = FieldErrors()
        kind = parse_enum(args, "quantity_kind", errors, allowed=_KINDS, default="volume") or "volume"
        element_type = parse_text(args, "element_type", errors, max_length=100) or ""
        storey = parse_text(args, "storey", errors, max_length=255) or ""
        errors.raise_if_any()

        stmt = select(BIMElement.id, BIMElement.quantities).where(BIMElement.model_id == model.id)
        scope = region_scope(args, model.id)
        if scope is not None:
            stmt = stmt.where(BIMElement.id.in_(scope))
        if element_type:
            stmt = stmt.where(BIMElement.element_type.ilike(f"%{element_type}%"))
        if storey:
            stmt = stmt.where(BIMElement.storey.ilike(f"%{storey}%"))
        rows = (await ctx.session.execute(stmt.limit(MAX_ELEMENTS))).all()
        if not rows:
            raise ActionValidationError(code="no_elements")

        total = Decimal(0)
        ids: list[str] = []
        missing = 0
        for element_id, quantities in rows:
            ids.append(str(element_id))
            if kind == "count":
                total += 1
                continue
            value = element_quantity(quantities, kind)
            if value is None:
                missing += 1
            else:
                total += value
        if kind != "count" and missing == len(rows):
            raise ActionValidationError(code="no_quantity")
        total = total.quantize(Decimal("0.0001"))

        unit = parse_text(args, "unit", FieldErrors(), max_length=20) or _UNIT_OF[kind]
        label = " / ".join(x for x in (element_type, storey) if x) or model.name
        description = parse_text(args, "description", FieldErrors(), max_length=5000) or f"{label} ({model.name})"

        section, lines = await default_section(ctx, bill.id)
        if "section_id" in args and args.get("section_id"):
            section = next((s for s in lines if str(s.id) == str(args["section_id"])), section)
        reserved = {
            str(p.get("ordinal"))
            for p in await pending_payloads(
                ctx,
                action_type=self.action_type,
                project_id=project.id,
                exclude_id=prior.id if prior is not None else None,
            )
            if p.get("boq_id") == str(bill.id) and p.get("ordinal")
        }
        ordinal = str(args.get("ordinal") or "").strip() or assign_ordinals(section, lines, 1, reserved)[0]

        payload = {
            "project_id": str(project.id),
            "boq_id": str(bill.id),
            "section_id": str(section.id) if section is not None else None,
            "model_id": str(model.id),
            "element_type": element_type,
            "storey": storey,
            "quantity_kind": kind,
            "element_ids": ids,
            # Kept so apply, which rebuilds from this payload, sums the same selected elements.
            "scope_element_ids": [str(i) for i in scope] if scope is not None else None,
            "quantity": decimal_str(total),
            "unit": unit,
            "description": description,
            "ordinal": ordinal,
        }
        fields = [
            make_field("model", "ref", model.name),
            make_field("element_filter", "text", label),
            make_field("element_count", "number", len(ids)),
            make_field("quantity_kind", "enum", kind),
            make_field("description", "longtext", description, editable=True, required=True),
            make_field("quantity", "number", to_number(total), unit=unit),
            make_field("unit", "text", unit, editable=True, required=True),
            make_field("ordinal", "text", ordinal),
        ]
        notes = (
            [make_note("elements_without_quantity", params={"count": missing, "kind": kind}, tone="warning")]
            if missing
            else []
        )
        return ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=bill.name, notes=notes)

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        boq_id = coerce_uuid(payload.get("boq_id"))
        if boq_id is None:
            raise ActionNotFoundError(code="boq_not_found")
        await verify_bill_access(ctx, boq_id)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionNotFoundError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.bim_hub.models import BIMElement
        from app.modules.bim_hub.service import BIMHubService

        payload = draft.payload
        boq_id = uuid.UUID(payload["boq_id"])
        position = await add_position(
            ctx,
            boq_id=boq_id,
            parent_id=coerce_uuid(payload.get("section_id")),
            ordinal=payload["ordinal"],
            description=payload["description"],
            unit=payload["unit"],
            quantity=payload["quantity"],
            confidence=action.confidence,
            metadata=ai_metadata(
                ctx,
                action.id,
                action.requested_by,
                bim_model_id=payload["model_id"],
                bim_element_count=len(payload["element_ids"]),
            ),
        )
        element_ids = [uuid.UUID(i) for i in payload["element_ids"]]
        elements = (await ctx.session.execute(select(BIMElement).where(BIMElement.id.in_(element_ids)))).scalars().all()
        await BIMHubService(ctx.session).create_links_bulk(
            position.id, elements, link_type="chat", user_id=str(ctx.user_id)
        )
        # Linking syncs the position's quantity from its elements; read the state after it.
        line = await get_line(ctx, position.id)
        state = {**(line.state() if line else {}), "id": str(position.id), "boq_id": str(boq_id)}
        state["element_count"] = len(elements)
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(position.id),
            label=f"{position.ordinal} {(position.description or '')[:60]}".strip(),
            url=position_url(boq_id, position.id),
            after_state=state,
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        boq_id = coerce_uuid(((action.result or {}).get("after_state") or {}).get("boq_id"))
        if boq_id is None:
            raise ActionConflictError(code="target_missing")
        await verify_bill_access(ctx, boq_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.bim_hub.service import BIMHubService

        position_id = coerce_uuid(action.applied_entity_id)
        applied = (action.result or {}).get("after_state") or {}
        if position_id is None or await get_line(ctx, position_id) is None:
            raise ActionConflictError(code="target_missing")
        # Checked first so a refused undo leaves the links in place.
        ref = {k: applied.get(k) for k in ("id", "ordinal", "description", "unit", "quantity")}
        service = BIMHubService(ctx.session)
        links = await service.list_links_for_position(position_id)
        lines = await check_positions_unchanged(ctx, [ref])
        for link in links:
            await service.delete_link(link.id)
        await delete_positions(ctx, lines)
        return None


__all__ = ["BIMSumToBOQSpec", "element_quantity"]
