# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``changeorder.draft`` - the assistant drafts a change order with priced lines, a person creates it.

Mirrors ``POST /api/v1/changeorders/``: permission ``changeorders.create`` and project access
for the person applying, then ``ChangeOrderService.create_order`` and one ``add_item`` per
line. The order is created as a draft (its number comes from the service, never from the
model), so nothing is submitted or approved by this action.

Undo deletes the draft under the delete route's gate (``changeorders.delete``), only while it
is still a draft with the cost impact it was created with.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat.actions import labels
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
    decimal_str,
    make_field,
    make_note,
    parse_decimal,
    parse_enum,
    parse_text,
    same_value,
    to_decimal,
    to_number,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

_REASONS = tuple(labels.OPTIONS["co_reason"])
_CHANGE_TYPES = ("added", "removed", "modified")
MAX_LINES = 50


def _line_delta(line: dict[str, Any]) -> Decimal:
    """Signed money effect of one line: new quantity x new rate minus the old pair."""
    new = (to_decimal(line.get("new_quantity")) or Decimal(0)) * (to_decimal(line.get("new_rate")) or Decimal(0))
    old = (to_decimal(line.get("original_quantity")) or Decimal(0)) * (
        to_decimal(line.get("original_rate")) or Decimal(0)
    )
    return new - old


_LINE_NUMBERS = ("original_quantity", "original_rate", "new_quantity", "new_rate")


def _read_lines(raw: Any, errors: FieldErrors) -> list[dict[str, Any]]:
    """Normalise the model's lines: ``added`` priced at the new side, ``removed`` at the old side."""
    if not isinstance(raw, list) or not raw:
        errors.add("lines", "required")
        return []
    lines: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:MAX_LINES]):
        if not isinstance(item, dict):
            errors.add("lines", "invalid_option")
            continue
        if "new_quantity" in item and "original_quantity" in item:
            # A line already normalised by an earlier build (the stored payload is built again on apply).
            sub = FieldErrors()
            description = parse_text(item, "description", sub, required=True, max_length=500)
            change = parse_enum(item, "change_type", sub, allowed=_CHANGE_TYPES, default="added")
            values = {k: decimal_str(parse_decimal(item, k, sub, required=True)) for k in _LINE_NUMBERS}
            if sub:
                errors.add("lines", "validation_error", f"Line {index + 1}")
                continue
            unit = parse_text(item, "unit", sub, max_length=20) or ""
            lines.append({"description": description, "change_type": change, "unit": unit, **values})
            continue
        sub = FieldErrors()
        description = parse_text(item, "description", sub, required=True, max_length=500)
        change = parse_enum(item, "change_type", sub, allowed=_CHANGE_TYPES, default="added")
        quantity = parse_decimal(item, "quantity", sub, required=True)
        rate = parse_decimal(item, "unit_rate", sub)
        unit = parse_text(item, "unit", sub, max_length=20) or ""
        if sub:
            errors.add(
                "lines",
                "validation_error",
                f"Line {index + 1}: " + "; ".join(e["message"] for e in sub.errors.values()),
            )
            continue
        q, r = decimal_str(quantity) or "0", decimal_str(rate) or "0"
        line = {"description": description, "change_type": change, "unit": unit}
        if change == "removed":
            line.update(original_quantity=q, original_rate=r, new_quantity="0", new_rate="0")
        elif change == "modified":
            line.update(original_quantity="0", original_rate="0", new_quantity=q, new_rate=r)
        else:
            line.update(original_quantity="0", original_rate="0", new_quantity=q, new_rate=r)
        lines.append(line)
    return lines


class ChangeOrderDraftSpec(ActionSpec):
    """Propose a draft change order with quantities and prices."""

    action_type: ClassVar[str] = "changeorder.draft"
    tool_name: ClassVar[str] = "propose_draft_change_order"
    tool_description: ClassVar[str] = (
        "Propose a draft change order with its priced lines, e.g. 'add 2 extra light fixtures'. Give each "
        "line a description, a quantity, a unit and a unit price in the project currency, and say whether it "
        "is added, removed or modified work. The number (CO-003 ...) is assigned by the system. Nothing is "
        "saved: the user sees a card and creates, edits or rejects it. The order is a draft, never submitted."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "title": {"type": "string", "maxLength": 255, "description": "Short title of the change order."},
        "description": {"type": "string", "maxLength": 5000, "description": "Why the change is needed."},
        "reason_category": {"type": "string", "enum": list(_REASONS)},
        "lines": {
            "type": "array",
            "maxItems": MAX_LINES,
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "change_type": {"type": "string", "enum": list(_CHANGE_TYPES)},
                    "quantity": {"type": "number", "minimum": 0},
                    "unit": {"type": "string"},
                    "unit_rate": {"type": "number", "minimum": 0},
                },
                "required": ["description", "quantity"],
            },
        },
    }
    required_args: ClassVar[tuple[str, ...]] = ("title", "lines")
    entity_type: ClassVar[str] = "change_order"
    apply_permissions: ClassVar[tuple[str, ...]] = ("changeorders.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("changeorders.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_changeorders",)

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        project = await resolve_project(ctx, args)
        errors = FieldErrors()
        title = parse_text(args, "title", errors, required=True, max_length=255)
        description = parse_text(args, "description", errors, max_length=5000) or ""
        reason = parse_enum(args, "reason_category", errors, allowed=_REASONS, default="client_request")
        lines = _read_lines(args.get("lines"), errors)
        errors.raise_if_any()
        if not lines:
            raise ActionValidationError(code="lines_required")

        total = sum((_line_delta(line) for line in lines), Decimal(0))
        listing = "\n".join(
            f"{i}. {line['description']} - {line['change_type']}, "
            f"{decimal_str(line['new_quantity'] if line['change_type'] != 'removed' else line['original_quantity'])} {line['unit']}".rstrip()
            for i, line in enumerate(lines, 1)
        )
        payload = {
            "project_id": str(project.id),
            "title": title,
            "description": description,
            "reason_category": reason,
            "lines": lines,
        }
        fields = [
            make_field("title", "text", title, editable=True, required=True),
            make_field("co_reason", "enum", reason, editable=True),
            make_field("description", "longtext", description, editable=True),
            make_field("co_lines", "longtext", listing),
            make_field("cost_impact", "money", to_number(total), currency=project.currency or None),
        ]
        return ActionDraft(
            payload=payload,
            fields=fields,
            project_id=project.id,
            subtitle=project.name,
            notes=[make_note("co_number_assigned")],
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        project_id = coerce_uuid(payload.get("project_id"))
        if project_id is None:
            raise ActionNotFoundError(code="project_not_found")
        await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.changeorders.schemas import ChangeOrderCreate, ChangeOrderItemCreate
        from app.modules.changeorders.service import ChangeOrderService

        payload = draft.payload
        service = ChangeOrderService(ctx.session)
        meta = {"via": "ai_assistant", "ai_action_id": str(action.id), "approved_by": str(ctx.user_id)}
        order = await service.create_order(
            ChangeOrderCreate(
                project_id=uuid.UUID(payload["project_id"]),
                title=payload["title"],
                description=payload.get("description") or "",
                reason_category=payload["reason_category"],
                metadata=meta,
            )
        )
        order_id, code = order.id, order.code
        for index, line in enumerate(payload["lines"]):
            await service.add_item(
                order_id,
                ChangeOrderItemCreate(
                    description=line["description"],
                    change_type=line["change_type"],
                    original_quantity=line["original_quantity"],
                    new_quantity=line["new_quantity"],
                    original_rate=line["original_rate"],
                    new_rate=line["new_rate"],
                    unit=line.get("unit") or "",
                    sort_order=index,
                    metadata=meta,
                ),
                actor_id=str(ctx.user_id),
            )
        refreshed = await service.get_order(order_id)
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(order_id),
            label=f"{code} {payload['title']}"[:80],
            url=f"/changeorders/{order_id}",
            after_state={
                "code": code,
                "status": refreshed.status,
                "title": refreshed.title,
                "cost_impact": decimal_str(refreshed.cost_impact),
                "project_id": payload["project_id"],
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
        from fastapi import HTTPException

        from app.modules.changeorders.service import ChangeOrderService

        order_id = coerce_uuid(action.applied_entity_id)
        service = ChangeOrderService(ctx.session)
        try:
            order = await service.get_order(order_id) if order_id else None
        except HTTPException:
            order = None
        if order is None:
            raise ActionConflictError(code="target_missing")
        applied = (action.result or {}).get("after_state") or {}
        if order.status != "draft":
            raise ActionConflictError(code="order_not_draft")
        if order.title != applied.get("title") or not same_value(order.cost_impact, applied.get("cost_impact")):
            raise ActionConflictError(code="changed_since_apply")
        await service.delete_order(order.id)
        return None
