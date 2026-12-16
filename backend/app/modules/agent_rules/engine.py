# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Running a rule: gate, fetch, match, propose (or simulate), record.

A rule runs as its owner and nobody else. Every run re-reads the owner's role and project access,
so a rule built by someone who has since been demoted or removed stops at the gate instead of
acting on rights they no longer hold. The owner must hold, at run time:

* ``agent_rules.manage``;
* the read permission of the rule's data source;
* the apply permission of every action the rule proposes (proposing what you could not apply
  yourself would hand a reviewer work you are not entitled to start);
* access to the rule's project.

Each matched record yields one proposal per action through the normal action specs, keyed on
``(rule, action, record)`` so a finding is proposed once however often the rule fires. A dry run
builds the very same proposals inside a savepoint that is rolled back, so it validates exactly
what a live run would and leaves nothing behind.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_log import log_activity
from app.modules.agent_rules.definition import ACTION_TOOLS, Definition, evaluate, render_args, validate_definition
from app.modules.agent_rules.models import AgentRule, AgentRuleRun
from app.modules.agent_rules.sources import SOURCES, Source
from app.modules.erp_chat.actions.base import ActionContext, ActionError
from app.modules.erp_chat.models import ChatAction

logger = logging.getLogger(__name__)

RULE_SOURCE = "rule"
MANAGE_PERMISSION = "agent_rules.manage"
MAX_MATCHES_PER_RUN = 200
DEFAULT_DRY_RUN_DAYS = 30


class RuleRefused(Exception):
    """The owner may not run this rule (any more). ``code`` is stable for the UI and tests."""

    def __init__(self, code: str, message: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.params = params or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "params": self.params}


class _DryRunRollback(Exception):
    """Raised inside the savepoint to discard a simulated proposal."""


@dataclass(slots=True)
class RunOutcome:
    run: AgentRuleRun
    action_ids: list[uuid.UUID] = field(default_factory=list)


def batch_id_for(run_id: uuid.UUID) -> str:
    return f"rule-run:{run_id}"


def idempotency_key(rule_id: uuid.UUID, action_index: int, entity_id: str) -> str:
    return f"rule:{rule_id.hex}:{action_index}:{entity_id.replace('-', '')[:40]}"


def _spec_for(tool: str) -> Any:
    from app.modules.erp_chat.actions.registry import get_spec_for_tool

    return get_spec_for_tool(tool)


async def owner_context(session: AsyncSession, rule: AgentRule) -> ActionContext:
    """The owner's live context, or a refusal if the account is gone or disabled."""
    from app.modules.users.models import User

    user = (await session.execute(select(User).where(User.id == rule.owner_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise RuleRefused("owner_inactive", "The rule's owner no longer has an active account.")
    return ActionContext(session=session, user_id=user.id, role=str(user.role or ""), project_id=rule.project_id)


async def check_rule_permissions(ctx: ActionContext, definition: Definition, project_id: uuid.UUID) -> None:
    """Raise :class:`RuleRefused` unless ``ctx`` may run ``definition`` on ``project_id``."""
    if not ctx.has_permission(MANAGE_PERMISSION):
        raise RuleRefused("forbidden", "You need permission to manage agent rules.", {"permission": MANAGE_PERMISSION})
    source = SOURCES[definition.source]
    if not ctx.has_permission(source.read_permission):
        raise RuleRefused(
            "source_forbidden",
            f"You cannot read {source.label}, so a rule of yours cannot watch them.",
            {"permission": source.read_permission, "source": source.key},
        )
    for action in definition.actions:
        spec = _spec_for(action.tool)
        if spec is None:
            raise RuleRefused("module_unavailable", f"{ACTION_TOOLS[action.tool]['label']} is not available here.")
        for perm in spec.apply_permissions:
            if not ctx.has_permission(perm):
                raise RuleRefused(
                    "action_forbidden",
                    f"You cannot {ACTION_TOOLS[action.tool]['label'].lower()} yourself, so a rule of yours cannot propose it.",
                    {"permission": perm, "tool": action.tool},
                )
    try:
        await ctx.require_project_access(project_id)
    except ActionError as exc:
        raise RuleRefused("project_not_found", "Project not found or not accessible.") from exc


def _in_window(record: dict[str, Any], since: datetime | None) -> bool:
    if since is None:
        return True
    stamp = record.get("changed_at")
    if not stamp:
        return False
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when >= since


def _summary(rule: AgentRule, record: dict[str, Any]) -> str:
    return f"Rule '{rule.name}' v{rule.version}: {record.get('label') or record.get('id')}"[:500]


def _provenance(
    rule: AgentRule, run: AgentRuleRun, source: Source, record: dict[str, Any], trace: list
) -> dict[str, Any]:
    evidence = []
    if source.entity_type == "boq_position":
        evidence.append({"kind": "boq_position", "id": record["id"], "quote": str(record.get("label") or "")[:300]})
    return {
        "actor": {"kind": "system", "user_id": str(rule.owner_id)},
        "method": "rule_inference",
        "evidence": evidence,
        "rule": {
            "id": str(rule.id),
            "name": rule.name,
            "version": rule.version,
            "run_id": str(run.id),
            "source": source.key,
            "entity_type": source.entity_type,
            "entity_id": record["id"],
            "entity_label": record.get("label"),
            "entity_link": record.get("link"),
            "conditions": trace,
        },
    }


async def _existing_keys(session: AsyncSession, owner_id: uuid.UUID, keys: list[str]) -> dict[str, ChatAction]:
    if not keys:
        return {}
    rows = (
        (
            await session.execute(
                select(ChatAction).where(ChatAction.requested_by == owner_id, ChatAction.idempotency_key.in_(keys))
            )
        )
        .scalars()
        .all()
    )
    return {r.idempotency_key: r for r in rows if r.idempotency_key}


def _action_view(action: ChatAction) -> dict[str, Any]:
    return {
        "action_id": str(action.id) if action.id else None,
        "action_type": action.action_type,
        "title": action.title,
        "summary": action.summary,
        "status": action.status,
        "preview": action.preview,
    }


async def run_rule(
    session: AsyncSession,
    rule: AgentRule,
    *,
    mode: str,
    trigger: str,
    started_by: uuid.UUID,
    window_days: int | None = None,
    entity_ids: set[str] | None = None,
    now: datetime | None = None,
) -> RunOutcome:
    """Evaluate ``rule`` once and record the run. ``mode`` is ``live`` or ``dry_run``.

    A refusal is recorded as a run with ``status="refused"`` and re-raised so callers can answer
    with the reason; any other failure is recorded as ``failed``.
    """
    from app.modules.erp_chat.actions.service import ChatActionService

    assert mode in ("live", "dry_run")
    now = now or datetime.now(UTC)
    today: date = now.date()
    run = AgentRuleRun(
        id=uuid.uuid4(),
        rule_id=rule.id,
        version=rule.version,
        mode=mode,
        trigger=trigger[:80],
        status="ok",
        started_by=started_by,
        window_days=window_days if mode == "dry_run" else None,
        results=[],
    )
    session.add(run)
    outcome = RunOutcome(run=run)
    try:
        definition, problems = validate_definition(rule.definition)
        if definition is None:
            raise RuleRefused(
                "invalid_definition",
                "The rule's definition is not valid.",
                {"problems": [p.to_dict() for p in problems]},
            )
        if started_by != rule.owner_id:
            raise RuleRefused("not_owner", "Only the rule's owner can run it.")
        ctx = await owner_context(session, rule)
        await check_rule_permissions(ctx, definition, rule.project_id)
        source = SOURCES[definition.source]
        records = await source.fetch(session, rule.project_id, today)
        since = now - timedelta(days=window_days) if (mode == "dry_run" and window_days) else None
        records = [r for r in records if _in_window(r, since) and (entity_ids is None or r["id"] in entity_ids)]
        run.scanned = len(records)
        matches = []
        for record in records:
            ok, trace = evaluate(definition, source, record, today)
            if ok:
                matches.append((record, trace))
        run.matched = len(matches)
        matches = matches[:MAX_MATCHES_PER_RUN]
        keys = [idempotency_key(rule.id, i, r["id"]) for r, _ in matches for i in range(len(definition.actions))]
        existing = await _existing_keys(session, rule.owner_id, keys)
        service = ChatActionService(session)
        results = []
        for record, trace in matches:
            entry: dict[str, Any] = {
                "entity_id": record["id"],
                "label": record.get("label"),
                "link": record.get("link"),
                "conditions": trace,
                "values": {f.key: record.get(f.key) for f in source.fields},
                "proposals": [],
            }
            for i, action in enumerate(definition.actions):
                key = idempotency_key(rule.id, i, record["id"])
                prior = existing.get(key)
                if prior is not None:
                    run.skipped += 1
                    entry["proposals"].append({**_action_view(prior), "outcome": "already_proposed"})
                    continue
                args = render_args(action, record, today)
                args["project_id"] = str(rule.project_id)
                entry["proposals"].append(
                    await _propose_one(
                        service, session, rule, run, source, record, trace, action.tool, args, key, mode, outcome
                    )
                )
            results.append(entry)
        run.results = results
        run.proposed = sum(
            1 for e in results for p in e["proposals"] if p.get("outcome") in ("proposed", "would_propose")
        )
    except RuleRefused as exc:
        run.status = "refused"
        run.error = exc.to_dict()
        run.finished_at = datetime.now(UTC)
        await session.flush()
        raise
    except Exception as exc:
        logger.exception("Agent rule %s run failed", rule.id)
        run.status = "failed"
        run.error = {"code": "failed", "message": str(exc)[:500]}
    run.finished_at = datetime.now(UTC)
    if mode == "live":
        rule.last_run_at = now
        await log_activity(
            session,
            actor_id=rule.owner_id,
            entity_type="agent_rule_run",
            entity_id=str(run.id),
            action="run",
            module="agent_rules",
            parent_entity_type="project",
            parent_entity_id=rule.project_id,
            metadata={
                "rule_id": str(rule.id),
                "version": rule.version,
                "trigger": run.trigger,
                "status": run.status,
                "matched": run.matched,
                "proposed": run.proposed,
                "skipped": run.skipped,
            },
        )
    await session.flush()
    return outcome


async def _propose_one(
    service: Any,
    session: AsyncSession,
    rule: AgentRule,
    run: AgentRuleRun,
    source: Source,
    record: dict[str, Any],
    trace: list,
    tool: str,
    args: dict[str, Any],
    key: str,
    mode: str,
    outcome: RunOutcome,
) -> dict[str, Any]:
    view: dict[str, Any] = {"tool": tool, "args": {k: v for k, v in args.items() if k != "project_id"}}
    try:
        async with session.begin_nested():
            action = await service.propose(
                tool_name=tool,
                args=dict(args),
                user_id=rule.owner_id,
                project_id=rule.project_id,
                batch_id=batch_id_for(run.id),
                summary=_summary(rule, record),
                source=RULE_SOURCE,
                provenance=_provenance(rule, run, source, record, trace),
                idempotency_key=key if mode == "live" else None,
            )
            if action.project_id != rule.project_id:
                raise ActionError("The proposal left the rule's project.", code="project_mismatch")
            view.update(_action_view(action))
            if mode == "dry_run":
                view["action_id"] = None
                view["status"] = "simulated"
                raise _DryRunRollback
    except _DryRunRollback:
        view["outcome"] = "would_propose"
        return view
    except ActionError as exc:
        detail = exc.to_detail()
        view["outcome"] = "invalid"
        view["error"] = {
            "code": detail.get("code") or "invalid",
            "message": str(detail.get("message") or exc),
            "field_errors": detail.get("field_errors") or {},
        }
        return view
    view["outcome"] = "proposed"
    outcome.action_ids.append(action.id)
    return view
