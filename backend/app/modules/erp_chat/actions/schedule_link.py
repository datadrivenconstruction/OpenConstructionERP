# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``schedule.add_link`` - propose a logic link between two activities.

Raised by the model-derived logic check ("the pipe is installed before the
wall it passes through") and by the assistant. Mirrors
``POST /api/v1/schedule/schedules/{id}/relationships/``: permission
``schedule.update``, project access, then the shared relationship writer
(self link, foreign activity and cycle refused the same way).

An edge that already exists between the pair is kept in ``before_state``;
undo restores its type and lag, or removes the edge when the proposal created
it - only while the edge still holds what was applied.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy import select

from app.modules.erp_chat.actions import labels
from app.modules.erp_chat.actions import schedule_progress as activities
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
from app.modules.erp_chat.schemas import ActionEntityRef

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

LINK_TYPES = ("FS", "SS", "FF", "SF")
MAX_LAG = 3650


async def _edge(ctx: ActionContext, schedule_id: uuid.UUID, pred: uuid.UUID, succ: uuid.UUID) -> tuple[str, int] | None:
    from app.modules.schedule.models import ScheduleRelationship

    row = (
        await ctx.session.execute(
            select(ScheduleRelationship.relationship_type, ScheduleRelationship.lag_days).where(
                ScheduleRelationship.schedule_id == schedule_id,
                ScheduleRelationship.predecessor_id == pred,
                ScheduleRelationship.successor_id == succ,
            )
        )
    ).one_or_none()
    return (str(row[0]), int(row[1] or 0)) if row is not None else None


class ScheduleAddLinkSpec(ActionSpec):
    """Propose a finish-to-start (or other) link between two activities of one schedule."""

    action_type: ClassVar[str] = "schedule.add_link"
    tool_name: ClassVar[str] = "propose_schedule_link"
    tool_description: ClassVar[str] = (
        "Propose a logic link between two activities of the same schedule, for example 'the walls must be finished "
        "before the pipes through them are installed'. Give predecessor_activity_id and successor_activity_id (from "
        "get_schedule), and optionally relationship_type (FS, SS, FF, SF; default FS) and lag_days. Nothing is saved: "
        "the user sees the link on a card and applies, edits or rejects it."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the project open in the app."},
        "predecessor_activity_id": {"type": "string", "description": "UUID of the activity that must come first."},
        "successor_activity_id": {"type": "string", "description": "UUID of the activity that depends on it."},
        "relationship_type": {"type": "string", "enum": list(LINK_TYPES), "description": "Link type, FS by default."},
        "lag_days": {"type": "integer", "minimum": -MAX_LAG, "maximum": MAX_LAG, "description": "Lag in days."},
    }
    entity_type: ClassVar[str] = "activity"
    apply_permissions: ClassVar[tuple[str, ...]] = ("schedule.update",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("schedule.update",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_schedule",)

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        pred = await activities.get_activity(ctx, coerce_uuid(args.get("predecessor_activity_id")))
        succ = await activities.get_activity(ctx, coerce_uuid(args.get("successor_activity_id")))
        if pred is None or succ is None:
            raise ActionNotFoundError(code="activity_not_found")
        await ctx.require_project_access(pred.project_id)
        if pred.schedule_id != succ.schedule_id:
            raise ActionValidationError(code="link_other_schedule")
        if pred.id == succ.id:
            raise ActionValidationError(code="link_self")
        link_type = str(args.get("relationship_type") or "FS").upper()
        if link_type not in LINK_TYPES:
            raise ActionValidationError(code="link_type")
        try:
            lag = int(args.get("lag_days") or 0)
        except (TypeError, ValueError) as exc:
            raise ActionValidationError(code="validation_error") from exc
        if abs(lag) > MAX_LAG:
            raise ActionValidationError(code="validation_error")

        from app.modules.schedule.relationship_write import would_cycle

        if await would_cycle(ctx.session, pred.schedule_id, pred.id, succ.id):
            raise ActionConflictError(code="link_cycle")
        existing = await _edge(ctx, pred.schedule_id, pred.id, succ.id)
        if prior is not None and prior.before_state is not None:
            before = dict(prior.before_state)
            had = before.get("existing")
            if (tuple(had) if had else None) != existing:
                raise ActionConflictError(code="target_changed", params={"fields": ["relationship_type", "lag_days"]})
        else:
            before = {"existing": list(existing) if existing else None, "schedule_id": str(pred.schedule_id)}
        if existing == (link_type, lag):
            raise ActionValidationError(code="no_change")

        notes = [make_note("link_recalculate")]
        if existing:
            notes.insert(0, make_note("link_exists", params={"type": existing[0], "lag": existing[1]}, tone="warning"))
        payload = {
            "project_id": str(pred.project_id),
            "schedule_id": str(pred.schedule_id),
            "predecessor_activity_id": str(pred.id),
            "successor_activity_id": str(succ.id),
            "relationship_type": link_type,
            "lag_days": lag,
        }
        fields = [
            make_field("predecessor", "text", pred.label),
            make_field("successor", "text", succ.label),
            make_field(
                "relationship_type",
                "enum",
                link_type,
                before=existing[0] if existing else None,
                editable=True,
                required=True,
                options_for="relationship_type",
            ),
            make_field("lag_days", "number", lag, before=existing[1] if existing else None, editable=True),
        ]
        return ActionDraft(
            payload=payload,
            fields=fields,
            project_id=pred.project_id,
            subtitle=pred.schedule_name,
            target=ActionEntityRef(
                entity_type=self.entity_type,
                entity_id=str(succ.id),
                label=succ.label,
                url=activities.schedule_url(pred.project_id),
            ),
            before_state=before,
            notes=notes,
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.apply_permissions)
        pred = await activities.get_activity(ctx, coerce_uuid(payload.get("predecessor_activity_id")))
        if pred is None:
            raise ActionNotFoundError(code="activity_not_found")
        await ctx.require_project_access(pred.project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        from fastapi import HTTPException

        from app.modules.schedule.relationship_write import upsert_relationship
        from app.modules.schedule.service import ScheduleService

        p = draft.payload
        try:
            result = await upsert_relationship(
                ctx.session,
                ScheduleService(ctx.session),
                uuid.UUID(p["schedule_id"]),
                uuid.UUID(p["predecessor_activity_id"]),
                uuid.UUID(p["successor_activity_id"]),
                p["relationship_type"],
                int(p["lag_days"]),
            )
        except HTTPException as exc:
            if exc.status_code == 400:
                raise ActionConflictError(code="link_cycle") from exc
            raise ActionNotFoundError(code="activity_not_found") from exc
        succ_label = draft.target.label if draft.target else ""
        return AppliedResult(
            entity_type=self.entity_type,
            entity_id=p["successor_activity_id"],
            label=succ_label,
            url=activities.schedule_url(p["project_id"]),
            after_state={
                "relationship_type": result.snapshot["relationship_type"],
                "lag_days": result.snapshot["lag_days"],
            },
            audit_action="updated",
            before_state=draft.before_state,
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.revert_permissions)
        pred = await activities.get_activity(ctx, coerce_uuid((action.payload or {}).get("predecessor_activity_id")))
        if pred is None:
            raise ActionConflictError(code="target_missing")
        await ctx.require_project_access(pred.project_id)

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        from app.modules.schedule.relationship_write import remove_relationship, upsert_relationship
        from app.modules.schedule.service import ScheduleService

        p = action.payload or {}
        schedule_id = uuid.UUID(p["schedule_id"])
        pred, succ = uuid.UUID(p["predecessor_activity_id"]), uuid.UUID(p["successor_activity_id"])
        applied = (action.result or {}).get("after_state") or {}
        current = await _edge(ctx, schedule_id, pred, succ)
        if current != (applied.get("relationship_type"), applied.get("lag_days")):
            raise ActionConflictError(code="changed_since_apply")
        had = (action.before_state or {}).get("existing")
        service = ScheduleService(ctx.session)
        if had:
            await upsert_relationship(ctx.session, service, schedule_id, pred, succ, str(had[0]), int(had[1]))
            return {"relationship_type": had[0], "lag_days": had[1]}
        await remove_relationship(ctx.session, service, schedule_id, pred, succ)
        return {"relationship_type": None, "lag_days": None}

    def revert_hint_key(self, action: ChatAction) -> str | None:
        return f"{labels.REVERT_HINT_PREFIX}schedule_link"
