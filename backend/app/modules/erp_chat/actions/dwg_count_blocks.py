# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``dwg.count_blocks`` - the assistant counts block inserts in a drawing and proposes BOQ positions.

"Count all light fixtures by block name": the drawing's INSERT entities are counted per block
name and layer (nested block definitions are not counted as placed symbols), and each count
becomes one BOQ position in pieces. The counts come from the parsed drawing; a block that
matches nothing is refused rather than guessed.

Applying needs ``boq.update`` and project access. Undo deletes the positions while every one of
them still holds what was applied (``boq.delete``).
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat.actions._boq import position_url, resolve_bill, verify_bill_access
from app.modules.erp_chat.actions._common import pending_payloads, resolve_project
from app.modules.erp_chat.actions._doc import (
    add_position,
    ai_metadata,
    assign_ordinals,
    check_positions_unchanged,
    default_section,
    delete_positions,
    position_ref,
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
    make_field,
    parse_text,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

MAX_LINES = 40


def count_blocks(entities: list[dict[str, Any]], *, name: str = "", layer: str = "") -> list[tuple[str, str, int]]:
    """``(block_name, layer, count)`` per placed block, biggest first, filtered by name and layer substrings."""
    counts: Counter[tuple[str, str]] = Counter()
    wanted, wanted_layer = name.casefold(), layer.casefold()
    for ent in entities:
        if ent.get("type") != "INSERT" or ent.get("block"):
            continue
        block = str(ent.get("block_name") or "").strip()
        if not block or block.startswith("*"):
            continue
        ent_layer = str(ent.get("layer") or "0")
        if wanted and wanted not in block.casefold():
            continue
        if wanted_layer and wanted_layer not in ent_layer.casefold():
            continue
        counts[(block, ent_layer)] += 1
    return [(b, ly, n) for (b, ly), n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


class DwgCountBlocksSpec(ActionSpec):
    """Propose one BOQ position per counted block of a drawing."""

    action_type: ClassVar[str] = "dwg.count_blocks"
    tool_name: ClassVar[str] = "propose_dwg_count_blocks"
    tool_description: ClassVar[str] = (
        "Count the placed blocks of a DWG/DXF drawing by block name and layer, e.g. 'count all light fixtures "
        "by block name', and propose one BOQ line (in pieces) per block. Filter with a block-name and/or layer "
        "substring. Nothing is saved until the user applies the card."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "drawing_id": {"type": "string", "description": "UUID of the drawing (the open document)."},
        "block_name": {"type": "string", "description": "Substring of the block name, e.g. 'light'."},
        "layer": {"type": "string", "description": "Substring of the layer name, e.g. 'E-LITE'."},
        "boq_id": {"type": "string", "description": "UUID of the bill of quantities."},
        "boq": {"type": "string", "description": "Name of the bill, when you do not have its id."},
    }
    required_args: ClassVar[tuple[str, ...]] = ("drawing_id",)
    entity_type: ClassVar[str] = "position"
    apply_permissions: ClassVar[tuple[str, ...]] = ("boq.update",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("boq.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_boq", "oe_dwg_takeoff")

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.dwg_takeoff.models import DwgDrawing
        from app.modules.dwg_takeoff.service import DwgTakeoffService
        from app.modules.erp_chat.regions import dwg_scope

        project = await resolve_project(ctx, args)
        drawing_id = coerce_uuid(args.get("drawing_id"))
        drawing = await ctx.session.get(DwgDrawing, drawing_id) if drawing_id else None
        if drawing is None or drawing.project_id != project.id:
            raise ActionNotFoundError(code="drawing_not_found")
        bill = await resolve_bill(ctx, project.id, args)
        if bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})

        errors = FieldErrors()
        name = parse_text(args, "block_name", errors, max_length=100) or ""
        layer = parse_text(args, "layer", errors, max_length=100) or ""
        errors.raise_if_any()

        entities = await DwgTakeoffService(ctx.session).get_entities(drawing.id)
        # The person's region wins; an edited card carries the same set in its payload.
        scope = dwg_scope(args.get("_region"), drawing.id, entities)
        if scope is None and isinstance(args.get("scope_entity_ids"), list):
            scope = {str(i) for i in args["scope_entity_ids"]}
        if scope is not None:
            entities = [e for e in entities if str(e.get("id")) in scope]
        rows = count_blocks(entities, name=name, layer=layer)[:MAX_LINES]
        if not rows:
            raise ActionValidationError(code="no_blocks")

        section, lines = await default_section(ctx, bill.id)
        reserved = {
            str(item.get("ordinal"))
            for p in await pending_payloads(
                ctx,
                action_type=self.action_type,
                project_id=project.id,
                exclude_id=prior.id if prior is not None else None,
            )
            if p.get("boq_id") == str(bill.id)
            for item in p.get("lines", [])
            if item.get("ordinal")
        }
        ordinals = assign_ordinals(section, lines, len(rows), reserved)
        items = [
            {
                "block_name": block,
                "layer": ly,
                "count": n,
                "ordinal": ordinals[i],
                "description": f"{block} ({drawing.name}, layer {ly})",
            }
            for i, (block, ly, n) in enumerate(rows)
        ]
        payload = {
            "project_id": str(project.id),
            "boq_id": str(bill.id),
            "section_id": str(section.id) if section is not None else None,
            "drawing_id": str(drawing.id),
            "block_name": name,
            "layer": layer,
            "scope_entity_ids": sorted(
                str(e.get("id")) for e in entities if e.get("type") == "INSERT" and not e.get("block")
            )
            if scope is not None
            else None,
            "lines": items,
        }
        listing = "\n".join(f"{it['ordinal']}  {it['block_name']} / {it['layer']}: {it['count']} pcs" for it in items)
        fields = [
            make_field("drawing", "ref", drawing.name),
            make_field("block_counts", "longtext", listing),
            make_field("quantity", "number", sum(it["count"] for it in items), unit="pcs"),
        ]
        return ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=bill.name)

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        boq_id = coerce_uuid(payload.get("boq_id"))
        if boq_id is None:
            raise ActionNotFoundError(code="boq_not_found")
        await verify_bill_access(ctx, boq_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        payload = draft.payload
        boq_id = uuid.UUID(payload["boq_id"])
        refs: list[dict[str, Any]] = []
        first = None
        for item in payload["lines"]:
            position = await add_position(
                ctx,
                boq_id=boq_id,
                parent_id=coerce_uuid(payload.get("section_id")),
                ordinal=item["ordinal"],
                description=item["description"],
                unit="pcs",
                quantity=str(item["count"]),
                confidence=action.confidence,
                metadata=ai_metadata(
                    ctx,
                    action.id,
                    action.requested_by,
                    dwg_drawing_id=payload["drawing_id"],
                    block_name=item["block_name"],
                    layer=item["layer"],
                ),
            )
            first = first or position
            refs.append(position_ref(position, boq_id))
        assert first is not None
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(first.id),
            label=f"{len(refs)} block counts",
            url=position_url(boq_id, first.id),
            after_state={"boq_id": str(boq_id), "positions": refs},
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        boq_id = coerce_uuid(((action.result or {}).get("after_state") or {}).get("boq_id"))
        if boq_id is None:
            raise ActionConflictError(code="target_missing")
        await verify_bill_access(ctx, boq_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        refs = ((action.result or {}).get("after_state") or {}).get("positions") or []
        await delete_positions(ctx, await check_positions_unchanged(ctx, refs))
        return None
