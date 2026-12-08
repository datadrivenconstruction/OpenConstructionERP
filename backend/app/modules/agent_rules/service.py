# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rule lifecycle: create, edit (new version), enable, run, dry-run, roll back, history.

Rules are private to their owner. Another user, even an admin, cannot read, edit or run someone
else's rule through this service: a rule acts with its owner's rights, so letting a second person
drive it would let them act with rights that are not theirs.
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_log import log_activity
from app.modules.agent_rules.definition import validate_definition
from app.modules.agent_rules.engine import (
    DEFAULT_DRY_RUN_DAYS,
    RuleRefused,
    batch_id_for,
    check_rule_permissions,
    run_rule,
)
from app.modules.agent_rules.models import AgentRule, AgentRuleRun, AgentRuleVersion
from app.modules.agent_rules.templates import TEMPLATES
from app.modules.erp_chat.actions.base import ActionError
from app.modules.erp_chat.models import ChatAction

MAX_RULES_PER_PROJECT = 50
MAX_DRY_RUN_DAYS = 365


class RuleError(Exception):
    """A request the service turns down; ``status`` is the HTTP status the router answers with."""

    def __init__(self, status: int, code: str, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}

    def to_detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


def _next_run(definition: dict[str, Any], enabled: bool) -> datetime | None:
    trigger = definition.get("trigger") or {}
    if not enabled or trigger.get("type") != "schedule":
        return None
    from app.modules.ai_agents.scheduler import compute_next_run_at

    return datetime.fromisoformat(compute_next_run_at(str(trigger.get("cron") or "")))


def _apply_trigger_columns(rule: AgentRule) -> None:
    trigger = (rule.definition or {}).get("trigger") or {}
    rule.trigger_type = str(trigger.get("type") or "manual")
    rule.trigger_event = trigger.get("event") if rule.trigger_type == "event" else None
    rule.next_run_at = _next_run(rule.definition, rule.enabled)


class AgentRuleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── access ──────────────────────────────────────────────────────────────

    async def _owned(self, rule_id: uuid.UUID, user_id: uuid.UUID) -> AgentRule:
        rule = await self.session.get(AgentRule, rule_id)
        # Someone else's rule reads as missing: its existence is not theirs to learn.
        if rule is None or rule.owner_id != user_id:
            raise RuleError(404, "not_found", "Rule not found.")
        return rule

    async def _gate(self, user_id: uuid.UUID, project_id: uuid.UUID, definition: dict[str, Any]) -> dict[str, Any]:
        parsed, problems = validate_definition(definition)
        if parsed is None:
            raise RuleError(
                422, "invalid_definition", "The rule has problems.", {"problems": [p.to_dict() for p in problems]}
            )
        from app.modules.erp_chat.actions.base import ActionContext

        ctx = await ActionContext.load(self.session, user_id, project_id=project_id)
        try:
            await check_rule_permissions(ctx, parsed, project_id)
        except RuleRefused as exc:
            status = 404 if exc.code == "project_not_found" else 403
            raise RuleError(status, exc.code, exc.message, {"params": exc.params}) from exc
        return parsed.model_dump(mode="json")

    # ── catalogue ───────────────────────────────────────────────────────────

    @staticmethod
    def templates() -> list[dict[str, Any]]:
        return [{"key": k, **copy.deepcopy(v)} for k, v in TEMPLATES.items()]

    # ── CRUD ────────────────────────────────────────────────────────────────

    async def _page(self, q: Any, order: Any, offset: int, limit: int) -> tuple[list[Any], int]:
        total = (await self.session.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
        rows = (await self.session.execute(q.order_by(order).offset(offset).limit(limit))).scalars().all()
        return list(rows), int(total)

    async def list_rules(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None = None, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[AgentRule], int]:
        q = select(AgentRule).where(AgentRule.owner_id == user_id)
        if project_id is not None:
            q = q.where(AgentRule.project_id == project_id)
        return await self._page(q, AgentRule.created_at.desc(), offset, limit)

    async def get(self, rule_id: uuid.UUID, user_id: uuid.UUID) -> AgentRule:
        return await self._owned(rule_id, user_id)

    async def create(
        self,
        user_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        name: str,
        description: str = "",
        definition: dict[str, Any] | None = None,
        template_key: str | None = None,
    ) -> AgentRule:
        if definition is None:
            template = TEMPLATES.get(template_key or "")
            if template is None:
                raise RuleError(422, "unknown_template", "Choose a template or give a definition.")
            definition = copy.deepcopy(template["definition"])
        clean = await self._gate(user_id, project_id, definition)
        count = (
            await self.session.execute(
                select(func.count())
                .select_from(AgentRule)
                .where(AgentRule.project_id == project_id, AgentRule.owner_id == user_id)
            )
        ).scalar_one()
        if count >= MAX_RULES_PER_PROJECT:
            raise RuleError(409, "too_many_rules", f"At most {MAX_RULES_PER_PROJECT} rules per project.")
        rule = AgentRule(
            id=uuid.uuid4(),
            owner_id=user_id,
            project_id=project_id,
            name=name.strip()[:120] or "Untitled rule",
            description=(description or "").strip()[:2000],
            template_key=template_key if template_key in TEMPLATES else None,
            enabled=False,
            version=1,
            definition=clean,
        )
        _apply_trigger_columns(rule)
        self.session.add(rule)
        await self.session.flush()
        self.session.add(
            AgentRuleVersion(
                rule_id=rule.id, version=1, name=rule.name, definition=clean, saved_by=user_id, note="created"
            )
        )
        await self._audit(rule, user_id, "created")
        await self.session.flush()
        return rule

    async def update(
        self,
        rule_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
        definition: dict[str, Any] | None = None,
        note: str = "",
    ) -> AgentRule:
        rule = await self._owned(rule_id, user_id)
        if name is not None:
            rule.name = name.strip()[:120] or rule.name
        if description is not None:
            rule.description = description.strip()[:2000]
        if definition is not None:
            clean = await self._gate(user_id, rule.project_id, definition)
            if clean != rule.definition:
                rule.version += 1
                rule.definition = clean
                self.session.add(
                    AgentRuleVersion(
                        rule_id=rule.id,
                        version=rule.version,
                        name=rule.name,
                        definition=clean,
                        saved_by=user_id,
                        note=(note or "").strip()[:255],
                    )
                )
        _apply_trigger_columns(rule)
        await self._audit(rule, user_id, "updated")
        await self.session.flush()
        return rule

    async def set_enabled(self, rule_id: uuid.UUID, user_id: uuid.UUID, enabled: bool) -> AgentRule:
        rule = await self._owned(rule_id, user_id)
        if enabled:
            await self._gate(user_id, rule.project_id, rule.definition)
        rule.enabled = enabled
        _apply_trigger_columns(rule)
        await self._audit(rule, user_id, "enabled" if enabled else "disabled")
        await self.session.flush()
        return rule

    async def restore_version(self, rule_id: uuid.UUID, user_id: uuid.UUID, version: int) -> AgentRule:
        rule = await self._owned(rule_id, user_id)
        row = (
            await self.session.execute(
                select(AgentRuleVersion).where(AgentRuleVersion.rule_id == rule.id, AgentRuleVersion.version == version)
            )
        ).scalar_one_or_none()
        if row is None:
            raise RuleError(404, "version_not_found", "Version not found.")
        return await self.update(
            rule_id, user_id, definition=copy.deepcopy(row.definition), note=f"restored v{version}"
        )

    async def delete(self, rule_id: uuid.UUID, user_id: uuid.UUID) -> None:
        rule = await self._owned(rule_id, user_id)
        await self._audit(rule, user_id, "deleted")
        await self.session.delete(rule)
        await self.session.flush()

    async def versions(
        self, rule_id: uuid.UUID, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[AgentRuleVersion], int]:
        rule = await self._owned(rule_id, user_id)
        q = select(AgentRuleVersion).where(AgentRuleVersion.rule_id == rule.id)
        return await self._page(q, AgentRuleVersion.version.desc(), offset, limit)

    # ── runs ────────────────────────────────────────────────────────────────

    async def run(
        self, rule_id: uuid.UUID, user_id: uuid.UUID, *, dry_run: bool = False, window_days: int | None = None
    ) -> AgentRuleRun:
        rule = await self._owned(rule_id, user_id)
        if dry_run:
            window_days = max(1, min(int(window_days or DEFAULT_DRY_RUN_DAYS), MAX_DRY_RUN_DAYS))
        try:
            outcome = await run_rule(
                self.session,
                rule,
                mode="dry_run" if dry_run else "live",
                trigger="manual",
                started_by=user_id,
                window_days=window_days if dry_run else None,
            )
        except RuleRefused as exc:
            status = 404 if exc.code == "project_not_found" else 403
            raise RuleError(status, exc.code, exc.message, {"params": exc.params}) from exc
        return outcome.run

    async def runs(
        self, rule_id: uuid.UUID, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[AgentRuleRun], int]:
        rule = await self._owned(rule_id, user_id)
        q = select(AgentRuleRun).where(AgentRuleRun.rule_id == rule.id)
        return await self._page(q, AgentRuleRun.created_at.desc(), offset, limit)

    async def run_detail(
        self, rule_id: uuid.UUID, run_id: uuid.UUID, user_id: uuid.UUID
    ) -> tuple[AgentRuleRun, list[ChatAction]]:
        rule = await self._owned(rule_id, user_id)
        run = await self.session.get(AgentRuleRun, run_id)
        if run is None or run.rule_id != rule.id:
            raise RuleError(404, "run_not_found", "Run not found.")
        actions = await self._run_actions(run)
        return run, actions

    async def _run_actions(self, run: AgentRuleRun) -> list[ChatAction]:
        q = select(ChatAction).where(ChatAction.batch_id == batch_id_for(run.id)).order_by(ChatAction.created_at)
        return list((await self.session.execute(q)).scalars().all())

    async def rollback_run(self, rule_id: uuid.UUID, run_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
        """Undo a live run: reject what is still waiting, revert what was applied.

        Reverting goes through each action's own revert gates for the person clicking, so rollback
        never undoes something that person could not undo by hand; those are reported, not forced.
        """
        from app.modules.erp_chat.actions.service import ChatActionService

        rule = await self._owned(rule_id, user_id)
        run = await self.session.get(AgentRuleRun, run_id)
        if run is None or run.rule_id != rule.id:
            raise RuleError(404, "run_not_found", "Run not found.")
        if run.mode != "live":
            raise RuleError(409, "nothing_to_roll_back", "A dry run made no changes.")
        service = ChatActionService(self.session)
        viewer = await service.viewer(user_id)
        report: dict[str, list[dict[str, Any]]] = {"rejected": [], "reverted": [], "unchanged": [], "failed": []}
        for action in await self._run_actions(run):
            try:
                async with self.session.begin_nested():
                    if action.status == "proposed":
                        await service.reject(action.id, viewer, note="Rolled back with its rule run")
                        report["rejected"].append({"action_id": str(action.id)})
                    elif action.status == "applied":
                        await service.revert(action.id, viewer, note="Rolled back with its rule run")
                        report["reverted"].append({"action_id": str(action.id)})
                    else:
                        report["unchanged"].append({"action_id": str(action.id), "status": action.status})
            except ActionError as exc:
                report["failed"].append({"action_id": str(action.id), "code": exc.code, "message": exc.message})
        if not report["failed"]:
            run.status = "rolled_back"
        await log_activity(
            self.session,
            actor_id=user_id,
            entity_type="agent_rule_run",
            entity_id=str(run.id),
            action="rolled_back",
            module="agent_rules",
            parent_entity_type="project",
            parent_entity_id=rule.project_id,
            metadata={"rule_id": str(rule.id), **{k: len(v) for k, v in report.items()}},
        )
        await self.session.flush()
        return report

    async def _audit(self, rule: AgentRule, user_id: uuid.UUID, action: str) -> None:
        await log_activity(
            self.session,
            actor_id=user_id,
            entity_type="agent_rule",
            entity_id=str(rule.id),
            action=action,
            module="agent_rules",
            parent_entity_type="project",
            parent_entity_id=rule.project_id,
            metadata={"version": rule.version, "name": rule.name, "enabled": rule.enabled},
        )


async def fire_rules(
    session: AsyncSession,
    rules: list[AgentRule],
    *,
    trigger: str,
    entity_ids: set[str] | None = None,
    now: datetime | None = None,
) -> int:
    """Run each rule live as its owner (scheduler and event bus); a refusal is recorded on the rule's history."""
    fired = 0
    for rule in rules:
        try:
            await run_rule(
                session, rule, mode="live", trigger=trigger, started_by=rule.owner_id, entity_ids=entity_ids, now=now
            )
            fired += 1
        except RuleRefused:
            pass  # run_rule already recorded the refused run with its reason
        if rule.trigger_type == "schedule" and rule.enabled:
            rule.next_run_at = _next_run(rule.definition, True)
    await session.flush()
    return fired
