# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``ai_settings.update`` - change AI takeoff or chat settings in plain language.

The person types "count all path lights on pages 3-5", "pavers: use 8 in base depth, report in
SF", "ignore the existing hardscape hatch" or "save this as our landscape profile". The words are
turned into a concrete change by :mod:`._settings_intent` and shown as a card; nothing changes
until the person clicks Confirm. Three targets, each with the REST route's own gate:

* ``run`` - a one-off run on the open document with the overrides on top of the active profile
  (``takeoff.create`` and project access). Undo takes the runs back.
* ``profile`` - edit the active recognition profile or save a new one (``takeoff.profiles.manage``,
  admin). Undo restores the previous profile or removes the new one.
* ``company`` - the company's chat or takeoff defaults (``ai.tenant.update``, admin). Undo
  restores the previous version.

Every apply and undo is written to the chat action audit like any other action.
"""

from __future__ import annotations

import copy
import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from app.modules.erp_chat.actions import _settings_intent as intent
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

if TYPE_CHECKING:
    from app.modules.erp_chat.models import ChatAction

TARGETS = ("run", "profile", "company")
_PERMS = {
    "run": ("takeoff.create",),
    "profile": ("takeoff.profiles.manage",),
    "company": ("ai.tenant.update",),
}


def _company_patch(cfg: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Apply a parsed company patch; ``key+`` appends a line to an instructions text."""
    from app.modules.ai import assistant_settings

    flat: dict[str, Any] = {}
    for key, value in patch.items():
        if key.endswith("+"):
            path = key[:-1]
            block, field = path.split(".", 1)
            old = str(cfg.get(block, {}).get(field) or "").strip()
            flat[path] = f"{old}\n{value}".strip() if old else value
        else:
            flat[key] = value
    return assistant_settings.apply_patch(cfg, flat)


class AISettingsUpdateSpec(ActionSpec):
    """Propose a change to AI takeoff or document chat settings, or a one-off takeoff run."""

    action_type: ClassVar[str] = "ai_settings.update"
    tool_name: ClassVar[str] = "propose_ai_settings_change"
    tool_description: ClassVar[str] = (
        "Turn the user's plain-language request about AI takeoff or chat behaviour into a change they confirm. "
        "Examples: 'count all path lights on pages 3-5', 'pavers: use 8 in base depth, report in SF', 'ignore the "
        "existing hardscape hatch', 'save this as our landscape profile', 'takeoff instructions: quantities in "
        "SF/LF/CY/EA', 'strictness 0.8'. Pass the user's words unchanged in `request`. Use target 'run' for this "
        "document only, 'profile' to change or save a takeoff profile, 'company' for company defaults; omit it to "
        "let the request decide. Nothing changes until the user confirms."
    )
    input_properties: ClassVar[dict[str, Any]] = {
        "request": {"type": "string", "maxLength": 1000, "description": "The user's words, unchanged."},
        "target": {"type": "string", "enum": list(TARGETS), "description": "run, profile or company."},
        "project_id": {"type": "string", "description": "Project UUID. Omit to use the open project."},
        "document_id": {"type": "string", "description": "UUID of the open takeoff PDF, for a run."},
        "page": {"type": "integer", "minimum": 1, "description": "The page open now, for a run."},
        "profile_key": {"type": "string", "maxLength": 48, "description": "Profile to start from; default active."},
    }
    required_args: ClassVar[tuple[str, ...]] = ("request",)
    entity_type: ClassVar[str] = "ai_settings"
    apply_permissions: ClassVar[tuple[str, ...]] = ("takeoff.create",)
    revert_permissions: ClassVar[tuple[str, ...]] = ("takeoff.create",)
    reversible: ClassVar[bool] = True
    modules: ClassVar[tuple[str, ...]] = ("oe_takeoff",)

    def permissions_for(self, payload: dict[str, Any]) -> tuple[str, ...]:
        return _PERMS.get(str(payload.get("target")), _PERMS["company"])

    async def build(self, ctx: ActionContext, args: dict[str, Any], *, prior: ChatAction | None = None) -> ActionDraft:
        if prior is not None:
            return self._draft(dict(prior.payload), prior.before_state)
        request = str(args.get("request") or "").strip()[:1000]
        parsed = intent.parse(request)
        if not parsed["lines"]:
            raise ActionValidationError(code="settings_request_unclear")
        target = args.get("target") if args.get("target") in TARGETS else parsed["target"]
        payload: dict[str, Any] = {
            "request": request,
            "target": target,
            "overrides": parsed["overrides"],
            "pages": parsed["pages"],
            "save_as": parsed["save_as"],
            "company_patch": parsed["company_patch"],
            "lines": parsed["lines"],
            "project_id": str(coerce_uuid(args.get("project_id")) or ctx.project_id or "") or None,
            "document_id": str(args.get("document_id") or "") or None,
            "page": int(args.get("page") or 1),
            "profile_key": str(args.get("profile_key") or "") or None,
        }
        before = await self._before(ctx, payload)
        return self._draft(payload, before)

    async def _before(self, ctx: ActionContext, payload: dict[str, Any]) -> dict[str, Any] | None:
        from app.modules.ai import assistant_settings

        cfg = await assistant_settings.load(ctx.session)
        if payload["target"] == "company":
            return {"company": cfg}
        if payload["target"] == "profile":
            from app.modules.takeoff.ai_pipeline_service import AiPipelineService

            svc = AiPipelineService(ctx.session)
            base_key = payload["profile_key"] or cfg["ai_takeoff"]["default_profile_key"] or "landscape"
            key = payload["save_as"] or base_key
            existing = await svc.get_profile(key)
            payload["profile_key"] = base_key
            payload["profile_target_key"] = key
            return {"profile": existing.to_dict() if existing else None}
        return None

    def _draft(self, payload: dict[str, Any], before: dict[str, Any] | None) -> ActionDraft:
        target = payload["target"]
        fields = [
            make_field("settings_target", "enum", target),
            make_field("settings_request", "longtext", payload["request"]),
            make_field("settings_changes", "longtext", "\n".join(payload["lines"])),
        ]
        if target == "profile":
            fields.append(make_field("profile", "text", payload.get("profile_target_key")))
        if target == "run" and payload.get("pages"):
            fields.append(make_field("page", "text", ", ".join(str(p) for p in payload["pages"])))
        notes = []
        if target != "run":
            notes.append(make_note("settings_admin_only", tone="warning"))
        if target == "company" and before:
            from app.modules.ai import assistant_settings

            after = _company_patch(before["company"], payload["company_patch"])
            for change in assistant_settings.diff(before["company"], after):
                notes.append(make_note("settings_change", params=change))
        return ActionDraft(
            payload=payload,
            fields=fields,
            project_id=coerce_uuid(payload.get("project_id")),
            subtitle=payload["request"][:120],
            before_state=copy.deepcopy(before),
            notes=notes,
        )

    async def check_apply_gates(self, ctx: ActionContext, payload: dict[str, Any]) -> None:
        ctx.require_permissions(self.permissions_for(payload))
        if payload["target"] == "run":
            project_id = coerce_uuid(payload.get("project_id"))
            if project_id is None:
                raise ActionNotFoundError(code="project_not_found")
            await ctx.require_project_access(project_id)

    async def apply(self, ctx: ActionContext, action: ChatAction, draft: ActionDraft) -> AppliedResult:
        payload = draft.payload
        target = payload["target"]
        if target == "company":
            return await self._apply_company(ctx, payload)
        if target == "profile":
            return await self._apply_profile(ctx, payload)
        return await self._apply_run(ctx, payload)

    async def _apply_company(self, ctx: ActionContext, payload: dict[str, Any]) -> AppliedResult:
        from app.modules.ai import assistant_settings

        before = await assistant_settings.load(ctx.session)
        after = _company_patch(before, payload["company_patch"])
        errors = assistant_settings.validate(after)
        if errors:
            raise ActionValidationError(code="validation_error", params={"errors": errors})
        await assistant_settings.save(ctx.session, after, user_id=str(ctx.user_id))
        return AppliedResult(
            entity_type="ai_settings",
            entity_id="company",
            label="AI settings",
            url="/settings?tab=ai",
            after_state={"company": after, "previous": before},
            before_state={"company": before},
            audit_action="updated",
        )

    async def _apply_profile(self, ctx: ActionContext, payload: dict[str, Any]) -> AppliedResult:
        from app.modules.takeoff import ai_run_config as runcfg
        from app.modules.takeoff.ai_pipeline_service import AiPipelineService

        svc = AiPipelineService(ctx.session)
        base = await svc.get_profile(payload["profile_key"])
        if base is None:
            raise ActionNotFoundError(code="not_found")
        overrides = dict(payload["overrides"])
        if not overrides and payload.get("save_as"):
            overrides = await self._last_run_overrides(ctx, payload)
        prof = runcfg.apply_overrides(base, overrides)
        prof.key = payload["profile_target_key"]
        if payload.get("save_as") and prof.key != base.key:
            prof.name = prof.key.replace("_", " ").capitalize()
        before = await svc.get_profile(prof.key)
        saved, errors = await svc.save_profile(prof.to_dict(), user_id=str(ctx.user_id))
        if saved is None:
            raise ActionValidationError(code="validation_error", params={"errors": errors})
        return AppliedResult(
            entity_type="takeoff_profile",
            entity_id=saved.key,
            label=saved.name,
            url="/settings?tab=ai",
            after_state={"profile": saved.to_dict(), "previous": before.to_dict() if before else None},
            before_state={"profile": before.to_dict() if before else None},
            audit_action="updated" if before else "created",
        )

    async def _last_run_overrides(self, ctx: ActionContext, payload: dict[str, Any]) -> dict[str, Any]:
        """``save this``: the overrides of the person's latest run on this document."""
        from sqlalchemy import select

        from app.modules.takeoff.models import AiTakeoffRun

        stmt = select(AiTakeoffRun).where(AiTakeoffRun.user_id == ctx.user_id)
        if payload.get("document_id"):
            stmt = stmt.where(AiTakeoffRun.document_id == payload["document_id"])
        run = (await ctx.session.execute(stmt.order_by(AiTakeoffRun.created_at.desc()).limit(1))).scalar_one_or_none()
        return dict((run.metadata_ or {}).get("overrides") or {}) if run else {}

    async def _apply_run(self, ctx: ActionContext, payload: dict[str, Any]) -> AppliedResult:
        from app.modules.takeoff.ai_pipeline_service import AiPipelineService, PipelineError

        if not payload.get("document_id"):
            raise ActionValidationError(code="document_not_found")
        svc = AiPipelineService(ctx.session)
        pages = payload.get("pages")
        try:
            runs = await svc.start_runs(
                project_id=uuid.UUID(payload["project_id"]),
                document_id=payload["document_id"],
                profile_key=payload.get("profile_key"),
                page_scope="selected" if pages else "current",
                current_page=int(payload.get("page") or 1),
                pages=pages,
                manual_scales={},
                user_id=str(ctx.user_id),
                overrides=payload["overrides"],
            )
        except PipelineError as exc:
            raise ActionConflictError(code=exc.code, params=exc.params) from exc
        ids = [str(r.id) for r in runs]
        _schedule_runs(ids, str(ctx.user_id))
        return AppliedResult(
            entity_type="ai_takeoff_run",
            entity_id=ids[0],
            label=f"AI takeoff, {len(ids)} page(s)",
            url=f"/projects/{payload['project_id']}/takeoff?document={payload['document_id']}",
            after_state={"run_ids": ids, "overrides": payload["overrides"]},
            audit_action="created",
        )

    async def check_revert_gates(self, ctx: ActionContext, action: ChatAction) -> None:
        ctx.require_permissions(self.permissions_for(action.payload or {}))

    async def revert(self, ctx: ActionContext, action: ChatAction) -> dict[str, Any] | None:
        payload = action.payload or {}
        after = (action.result or {}).get("after_state") or {}
        if payload.get("target") == "company":
            from app.modules.ai import assistant_settings

            current = await assistant_settings.load(ctx.session)
            if current != after.get("company"):
                raise ActionConflictError(code="changed_since_apply")
            await assistant_settings.save(ctx.session, after["previous"], user_id=str(ctx.user_id))
            return {"company": after["previous"]}
        if payload.get("target") == "profile":
            from app.modules.takeoff.ai_pipeline_service import AiPipelineService

            svc = AiPipelineService(ctx.session)
            key = payload["profile_target_key"]
            if after.get("previous") is None:
                await svc.delete_profile(key)
                return None
            await svc.save_profile(after["previous"], user_id=str(ctx.user_id))
            return {"profile": after["previous"]}
        from app.modules.takeoff.ai_pipeline_service import AiPipelineService

        svc = AiPipelineService(ctx.session)
        for rid in after.get("run_ids") or []:
            await svc.undo_run(uuid.UUID(rid))
        return None


def _schedule_runs(run_ids: list[str], user_id: str) -> None:
    """Start the runs after the confirming request commits, like the REST route does."""
    try:
        from app.modules.takeoff.ai_pipeline_router import _schedule
    except ImportError:  # pragma: no cover - takeoff router missing means the module is off
        return
    for rid in run_ids:
        _schedule(uuid.UUID(rid), user_id)
