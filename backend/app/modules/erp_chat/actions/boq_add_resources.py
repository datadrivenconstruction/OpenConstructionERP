# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``boq.add_resources`` - the assistant proposes resource rows for a BOQ line.

Writes through ``BOQService.update_position`` under ``boq.update``, like an edit in the grid: the
rows are appended to ``metadata.resources`` and the service derives the unit rate from them with
the project's exchange rates. Rows come from a cost database item's own build-up, or are named one
by one; a row whose price is neither in the cost database nor in what the person wrote is refused.

Undo restores the rows and the rate the line had, only while it still holds what was applied.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat import rates
from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions._boq import (
    LineRow,
    get_bill,
    get_line,
    line_total,
    linked_count,
    position_state,
    position_url,
    verify_bill_access,
)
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
    to_number,
)
from app.modules.erp_chat.actions.boq_update_position import (
    SOURCE_ACCEPTED,
    find_line,
    provenance_of,
    restorable_provenance,
)
from app.modules.erp_chat.schemas import ActionEntityRef

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction


def _key(row: Any) -> tuple[str, str, float, float]:
    """What makes a resource row the same row, whatever keys the service stamps on it."""

    def num(value: Any) -> float:
        try:
            return round(float(value or 0), 4)
        except (TypeError, ValueError):
            return 0.0

    if not isinstance(row, dict):
        return ("", "", 0.0, 0.0)
    name, code = str(row.get("name") or ""), str(row.get("code") or "")
    return (name, code, num(row.get("quantity")), num(row.get("unit_rate")))


def _rows(metadata: Any) -> list[Any]:
    rows = metadata.get("resources") if isinstance(metadata, dict) else None
    return list(rows) if isinstance(rows, list) else []


async def _metadata(ctx: ActionContext, position_id: uuid.UUID) -> dict[str, Any]:
    from sqlalchemy import select

    from app.modules.boq.models import Position

    raw = (await ctx.session.execute(select(Position.metadata_).where(Position.id == position_id))).scalar_one_or_none()
    return dict(raw) if isinstance(raw, dict) else {}


class BOQAddResourcesSpec(ActionSpec):
    """Propose resource rows (materials, labour, equipment) for an existing BOQ line."""

    action_type: ClassVar[str] = "boq.add_resources"
    tool_name: ClassVar[str] = "propose_add_position_resources"
    tool_description: ClassVar[str] = (
        "Propose resources (materials, labour, equipment) for an existing line of a bill of quantities; its unit "
        "rate is then worked out from them. Give cost_item_id of a row found with search_cwicr_database to add "
        "that item's own build-up: the server reads its resources and rates. Or name rows in resources, each with "
        "the cost_item_id that prices it; a unit_rate of your own is accepted only when the person wrote it. "
        "Quantities are per one unit of the line. Nothing is saved until the user applies the card."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "position_id": {"type": "string", "description": "UUID of the line, when you have it."},
        "ordinal": {"type": "string", "description": "The line's position number, e.g. '03.012'."},
        "boq_id": {"type": "string", "description": "UUID of the bill the line is in."},
        "boq": {"type": "string", "description": "Name of the bill, when you do not have its id."},
        "cost_item_id": {"type": "string", "description": "Cost database row (id or code) whose build-up is added."},
        "resources": {
            "type": "array",
            "maxItems": rates.MAX_RESOURCES,
            "items": {
                "type": "object",
                "properties": {
                    "cost_item_id": {"type": "string", "description": "Cost database row that prices this resource."},
                    "name": {"type": "string"},
                    "type": {"type": "string", "enum": sorted(rates.RESOURCE_TYPES)},
                    "unit": {"type": "string"},
                    "quantity": {"type": "number", "minimum": 0, "description": "Per one unit of the line."},
                    "unit_rate": {"type": "number", "minimum": 0, "description": "Only a price the person wrote."},
                },
            },
        },
    }
    entity_type: ClassVar[str] = "position"
    apply_permissions: ClassVar[tuple[str, ...]] = ("boq.update",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("boq.update",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_boq",)

    async def _new_rows(
        self, ctx: ActionContext, args: dict[str, Any], region: str | None
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Grounded resource rows and one line per cost database row they come from."""

        async def item_of(ref: Any) -> Any:
            item = await rates.cost_item(ctx.session, ctx.user_id, ref, region=region)
            if item is None:
                raise ActionValidationError(code="cost_item_not_found", params={"code": str(ref)[:64]})
            sources.append(rates.source_text(item))
            return item

        rows: list[dict[str, Any]] = []
        sources: list[str] = []
        if args.get("cost_item_id"):
            rows += rates.build_up(await item_of(args["cost_item_id"]))
        named = args.get("resources")
        for entry in named[: rates.MAX_RESOURCES] if isinstance(named, list) else []:
            if not isinstance(entry, dict):
                continue
            row = dict(entry)
            name = " ".join(str(row.get("name") or "").split())[:80]
            if row.get("cost_item_id"):
                item = await item_of(row["cost_item_id"])
                # The model chose the row; the number, its unit and its currency are the database's.
                row |= {
                    "unit_rate": rates.rate_per_unit(item),
                    "currency": item.currency,
                    "code": item.code,
                    "unit": item.unit or row.get("unit"),
                    "name": name or item.description,
                }
            elif not rates.rate_was_given(row.get("unit_rate"), None, str(args.get("_user_text") or "")):
                raise ActionValidationError(code="rate_needs_source", params={"name": name})
            clean = rates.clean_row(row, "")
            if clean is not None:
                rows.append(clean)
        if not rows:
            raise ActionValidationError(code="no_resources")
        return rows[: rates.MAX_RESOURCES], list(dict.fromkeys(sources))

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        from app.modules.boq.service import (
            MODE_UNIT_PRICE,
            _derived_unit_rate_str,
            _detect_resource_fx_warnings,
            _project_fx_map,
            pricing_mode_of,
        )
        from app.modules.projects.models import Project

        line = await find_line(ctx, args)
        bill = await get_bill(ctx, line.boq_id)
        if bill is None:
            raise ActionValidationError(code="position_not_found")
        try:
            await ctx.require_project_access(bill.project_id)
        except ActionNotFoundError as exc:
            raise ActionNotFoundError(code="position_not_found") from exc
        if line.is_section:
            raise ActionValidationError(code="position_is_section")
        if bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
        project = await ctx.session.get(Project, bill.project_id)

        metadata = await _metadata(ctx, line.id)
        existing = _rows(metadata)
        if prior is not None and prior.payload:
            # The rows the person reviewed, already priced by the server.
            rows = list(prior.payload.get("resources") or [])
            sources = list(prior.payload.get("price_sources") or [])
            before = dict(prior.before_state or {})
            seen = [_key(r) for r in before.get("resources") or []]
            # Rows added since are fine (another suggestion accepted first); changed or removed ones are not.
            if [_key(r) for r in existing[: len(seen)]] != seen:
                raise ActionConflictError(code="target_changed", params={"fields": ["resources"]})
        else:
            rows, sources = await self._new_rows(ctx, args, getattr(project, "region", None))
            before = {
                **line.state(),
                "resources": existing,
                "link_role": line.link_role,
                "linked_count": await linked_count(ctx, line),
            }

        fx, currency = _project_fx_map(project), (getattr(project, "currency", "") or "").strip()
        if pricing_mode_of(metadata) == MODE_UNIT_PRICE:
            rate = line.unit_rate  # a fixed unit price keeps its rate; the rows are for information
        else:
            rate = _derived_unit_rate_str([*existing, *rows], metadata, line.quantity, fx, currency)
        listing = "\n".join(
            f"{r['name']} ({r['type']}): {r['quantity']:g} {r['unit']} x {r['unit_rate']:g} {r.get('currency', '')}"
            for r in rows
        )
        money = {"currency": currency or None}
        old_total, new_total = line_total(line.quantity, line.unit_rate), line_total(line.quantity, rate)
        fields = [
            make_field("resources", "longtext", listing),
            make_field("unit_rate", "money", to_number(rate), before=to_number(line.unit_rate), **money),
            make_field("total", "money", to_number(new_total), before=to_number(old_total), **money),
        ]
        if sources:
            fields.append(make_field("price_source", "longtext", "\n".join(sources)))
        notes = []
        missing = _detect_resource_fx_warnings(rows, fx, currency)
        if missing:
            notes.append(make_note("resources_no_fx", params={"currencies": ", ".join(missing)}, tone="warning"))
        if line.link_role == "master" and int(before.get("linked_count") or 0) > 0:
            notes.append(make_note("linked_master", params={"count": int(before["linked_count"])}, tone="warning"))
        elif line.link_role == "instance":
            notes.append(make_note("linked_instance", tone="warning"))
        return ActionDraft(
            payload={
                "project_id": str(bill.project_id),
                "boq_id": str(bill.id),
                "position_id": str(line.id),
                "resources": rows,
                "price_sources": sources,
            },
            fields=fields,
            project_id=bill.project_id,
            subtitle=bill.name,
            target=ActionEntityRef(
                entity_type=self.entity_type,
                entity_id=str(line.id),
                label=line.label,
                url=position_url(bill.id, line.id),
            ),
            before_state=before,
            notes=notes,
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        position_id = coerce_uuid(payload.get("position_id"))
        line = await get_line(ctx, position_id) if position_id is not None else None
        if line is None:
            raise ActionNotFoundError(code="position_not_found")
        await verify_bill_access(ctx, line.boq_id)

    async def _write(self, ctx: ActionContext, position_id: uuid.UUID, metadata: dict[str, Any], **values: Any) -> Any:
        from app.modules.boq.schemas import PositionUpdate
        from app.modules.boq.service import BOQService

        update = PositionUpdate(metadata=metadata, **values)
        return await BOQService(ctx.session).update_position(position_id, update, actor_id=ctx.user_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        position_id = uuid.UUID(draft.payload["position_id"])
        line = await get_line(ctx, position_id)
        if line is None:
            raise ActionNotFoundError(code="position_not_found")
        metadata = await _metadata(ctx, position_id)
        existing = _rows(metadata)
        before = {
            **line.state(),
            **await provenance_of(ctx, position_id),
            "link_role": line.link_role,
            "resources": existing,
        }
        metadata["resources"] = [*existing, *draft.payload["resources"]]
        stamp = {"source": SOURCE_ACCEPTED, "confidence": to_number(action.confidence)}
        position = await self._write(ctx, position_id, metadata, **stamp)
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=str(position.id),
            label=f"{position.ordinal} {(position.description or '')[:60]}".strip(),
            url=position_url(position.boq_id, position.id),
            after_state={**position_state(position), **stamp, "resources": _rows(position.metadata_)},
            audit_action="updated",
            before_state=before,
        )

    async def _applied_line(self, ctx: ActionContext, action: ChatAction) -> LineRow:
        position_id = coerce_uuid(action.applied_entity_id)
        line = await get_line(ctx, position_id) if position_id is not None else None
        if line is None:
            raise ActionConflictError(code="target_missing")
        return line

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        await verify_bill_access(ctx, (await self._applied_line(ctx, action)).boq_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        line = await self._applied_line(ctx, action)
        bill = await get_bill(ctx, line.boq_id)
        if bill is not None and bill.is_locked:
            raise ActionConflictError(code="locked", params={"boq": bill.name})
        applied = (action.result or {}).get("after_state") or {}
        metadata = await _metadata(ctx, line.id)
        if [_key(r) for r in _rows(metadata)] != [_key(r) for r in applied.get("resources") or []]:
            raise ActionConflictError(code="changed_since_apply")
        before = action.before_state or {}
        metadata["resources"] = list(before.get("resources") or [])
        values = {"unit_rate": before.get("unit_rate") or "0", **restorable_provenance(before)}
        return position_state(await self._write(ctx, line.id, metadata, **values))

    def revert_hint_key(self, action: ChatAction) -> str | None:
        if (action.before_state or {}).get("link_role") == "instance":
            return f"{labels.REVERT_HINT_PREFIX}position_unlinked"
        return None
