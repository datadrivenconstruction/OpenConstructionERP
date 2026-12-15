# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``boq.add_markup`` - the assistant proposes a markup line on a bill, a person adds it.

Writes the canonical ``BOQMarkup`` row through ``BOQService.add_markup``, under the gates of
``POST /api/v1/boq/boqs/{boq_id}/markups/`` (permission ``boq.update`` and the bill owner
check). A markup named for one section is scoped to it (``scope_position_id``), so "add 10 %
to the demolition items" prices only that subtree; with no section it is a bill-wide line.

Undo deletes the line under the delete route's gates (``boq.delete``), only while it still
holds what was applied and the bill is not locked.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions._boq import bill_lines, get_bill, resolve_bill, verify_bill_access
from app.modules.erp_chat.actions._common import read_state, resolve_project, state_value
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
    parse_percent,
    parse_text,
    same_value,
    to_number,
)

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

_CATEGORIES = tuple(labels.OPTIONS["markup_category"])
_APPLY_TO = tuple(labels.OPTIONS["markup_apply_to"])
_TRACKED: tuple[str, ...] = ("name", "category", "percentage", "apply_to", "scope_position_id")


def _markup_columns() -> tuple[Any, tuple[str, ...]]:
    from app.modules.boq.models import BOQMarkup

    return BOQMarkup, _TRACKED


class BOQAddMarkupSpec(ActionSpec):
    """Propose an overhead, profit, tax or contingency line on a bill (or on one section of it)."""

    action_type: ClassVar[str] = "boq.add_markup"
    tool_name: ClassVar[str] = "propose_boq_markup"
    tool_description: ClassVar[str] = (
        "Propose a percentage markup (overhead, profit, tax, contingency...) on a bill of quantities, for "
        "the whole bill or only for one section, e.g. 'add 10 % markup to the demolition section'. Nothing "
        "is saved: the user sees a card and applies, edits or rejects it. If the project has several bills "
        "and the user did not say which, ask, then call again with boq_id."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "boq_id": {"type": "string", "description": "UUID of the bill of quantities."},
        "boq": {"type": "string", "description": "Name of the bill, when you do not have its id."},
        "name": {
            "type": "string",
            "maxLength": 255,
            "description": "Label of the markup, e.g. 'Demolition contingency'.",
        },
        "category": {"type": "string", "enum": list(_CATEGORIES), "description": "What the markup is for."},
        "percentage": {"type": "number", "minimum": 0, "maximum": 100, "description": "Rate in percent."},
        "apply_to": {
            "type": "string",
            "enum": list(_APPLY_TO),
            "description": "direct_cost (default) or cumulative (also on top of earlier markups).",
        },
        "section": {
            "type": "string",
            "description": "Number or name of the section the markup is confined to. Omit for the whole bill.",
        },
    }
    required_args: ClassVar[tuple[str, ...]] = ("name", "percentage")
    entity_type: ClassVar[str] = "markup"
    apply_permissions: ClassVar[tuple[str, ...]] = ("boq.update",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("boq.delete",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_boq",)

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        project = await resolve_project(ctx, args)
        bill = await resolve_bill(ctx, project.id, args)
        if bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
        errors = FieldErrors()
        name = parse_text(args, "name", errors, required=True, max_length=255)
        percentage = parse_percent(args, "percentage", errors, required=True)
        category = parse_enum(args, "category", errors, allowed=_CATEGORIES, default="overhead")
        apply_to = parse_enum(args, "apply_to", errors, allowed=_APPLY_TO, default="direct_cost")
        errors.raise_if_any()

        scope_id: uuid.UUID | None = None
        scope_label: str | None = None
        lines = await bill_lines(ctx, bill.id)
        sections = [line for line in lines if line.is_section]
        if "scope_position_id" in args and args.get("scope_position_id") not in (None, ""):
            scope_id = coerce_uuid(args["scope_position_id"])
            match = next((s for s in sections if s.id == scope_id), None)
            if match is None:
                raise ActionValidationError(code="section_not_found")
            scope_label = match.label
        elif str(args.get("section") or "").strip():
            wanted = str(args["section"]).strip()
            exact = [s for s in sections if s.ordinal.strip() == wanted]
            named = exact or [s for s in sections if wanted.casefold() in s.description.casefold()]
            if len(named) != 1:
                code = "section_ambiguous" if named else "section_not_found"
                raise ActionValidationError(
                    code=code,
                    options=[
                        {"id": str(s.id), "ordinal": s.ordinal, "name": s.description} for s in (named or sections)
                    ],
                )
            scope_id, scope_label = named[0].id, named[0].label

        payload = {
            "project_id": str(project.id),
            "boq_id": str(bill.id),
            "name": name,
            "category": category,
            "percentage": decimal_str(percentage),
            "apply_to": apply_to,
            "scope_position_id": str(scope_id) if scope_id else None,
        }
        fields = [
            make_field("markup_name", "text", name, editable=True, required=True),
            make_field("markup_category", "enum", category, editable=True),
            make_field("markup_percentage", "percent", to_number(percentage), editable=True, required=True),
            make_field("markup_apply_to", "enum", apply_to, editable=True),
            make_field("section", "ref", scope_label),
        ]
        notes = [] if scope_id else [make_note("markup_whole_bill", field_key="section")]
        return ActionDraft(payload=payload, fields=fields, project_id=project.id, subtitle=bill.name, notes=notes)

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        boq_id = coerce_uuid(payload.get("boq_id"))
        if boq_id is None:
            raise ActionNotFoundError(code="boq_not_found")
        await verify_bill_access(ctx, boq_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from app.modules.boq.schemas import MarkupCreate
        from app.modules.boq.service import BOQService

        payload = draft.payload
        boq_id = uuid.UUID(payload["boq_id"])
        data = MarkupCreate(
            name=payload["name"],
            category=payload["category"],
            percentage=float(Decimal(payload["percentage"])),
            apply_to=payload["apply_to"],
            scope_position_id=coerce_uuid(payload.get("scope_position_id")),
            metadata={"via": "ai_assistant", "ai_action_id": str(action.id), "approved_by": str(ctx.user_id)},
        )
        markup = await BOQService(ctx.session).add_markup(boq_id, data)
        model, keys = _markup_columns()
        state = await read_state(ctx, model, markup.id, keys) or {}
        state["boq_id"] = str(boq_id)
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(markup.id),
            label=f"{markup.name} {payload['percentage']} %",
            url=f"/boq/{boq_id}",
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
        from app.modules.boq.service import BOQService

        markup_id = coerce_uuid(action.applied_entity_id)
        model, keys = _markup_columns()
        current = await read_state(ctx, model, markup_id, keys)
        if current is None:
            raise ActionConflictError(code="target_missing")
        applied = (action.result or {}).get("after_state") or {}
        if any(not same_value(state_value(current[k]), applied.get(k)) for k in keys):
            raise ActionConflictError(code="changed_since_apply")
        bill = await get_bill(ctx, coerce_uuid(applied.get("boq_id")) or uuid.UUID(int=0))
        if bill is not None and bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
        await BOQService(ctx.session).delete_markup(markup_id)
        return None
