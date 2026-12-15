# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rules end to end on PostgreSQL: proposals only, owner's rights only, dry run, rollback, events."""

from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.audit_log import ActivityLog
from app.core.permissions import Role, permission_registry
from app.modules.agent_rules.engine import batch_id_for
from app.modules.agent_rules.events import handle_event
from app.modules.agent_rules.models import AgentRuleRun
from app.modules.agent_rules.service import AgentRuleService, RuleError
from app.modules.agent_rules.templates import TEMPLATES
from app.modules.erp_chat.models import ChatAction
from tests.modules.agent_rules.conftest import make_boq_lines, make_budget, make_project, make_rfi, make_user

pytestmark = pytest.mark.asyncio


async def _actions(session, run_id=None):
    q = select(ChatAction).where(ChatAction.source == "rule")
    if run_id is not None:
        q = q.where(ChatAction.batch_id == batch_id_for(run_id))
    return list((await session.execute(q)).scalars().all())


async def _setup(session, role="editor"):
    user = await make_user(session, role=role)
    project = await make_project(session, user.id)
    return user, project


async def test_unpriced_lines_become_task_proposals_once(session) -> None:
    user, project = await _setup(session)
    await make_boq_lines(
        session,
        project.id,
        [
            ("01", "", "0", "0"),
            ("01.01", "m3", "12.5", "0"),
            ("01.02", "m2", "40", "18.20"),
            ("01.03", "pcs", "0", "0"),
        ],
    )
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Unpriced", template_key="unpriced_boq_lines")

    run = await svc.run(rule.id, user.id)
    actions = await _actions(session, run.id)
    assert run.status == "ok" and run.matched == 1 and run.proposed == 1
    assert [a.status for a in actions] == ["proposed"]
    action = actions[0]
    assert action.action_type == "task.create" and action.requested_by == user.id and action.project_id == project.id
    assert action.payload["title"] == "Price BOQ line 01.01"
    assert action.provenance["rule"]["version"] == 1 and action.provenance["method"] == "rule_inference"
    assert action.provenance["rule"]["conditions"][2] == {
        "field": "is_priced",
        "op": "is_false",
        "expected": None,
        "seen": False,
        "held": True,
    }

    again = await svc.run(rule.id, user.id)
    assert again.proposed == 0 and again.skipped == 1
    assert len(await _actions(session)) == 1


async def test_dry_run_writes_nothing_and_respects_the_window(session) -> None:
    user, project = await _setup(session)
    fresh, old = await make_rfi(session, project.id, user.id, number="RFI-1", due="2020-01-01"), None
    old = await make_rfi(session, project.id, user.id, number="RFI-2", due="2020-01-01")
    old.updated_at = datetime.now(UTC) - timedelta(days=90)
    old.created_at = old.updated_at
    await session.flush()
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Overdue", template_key="rfi_overdue")
    activity_before = (await session.execute(select(func.count()).select_from(ActivityLog))).scalar_one()

    run = await svc.run(rule.id, user.id, dry_run=True, window_days=30)

    assert run.mode == "dry_run" and run.window_days == 30
    assert run.scanned == 1 and run.matched == 1
    proposal = run.results[0]["proposals"][0]
    assert proposal["outcome"] == "would_propose" and proposal["action_id"] is None
    assert proposal["args"]["title"].startswith("Chase RFI RFI-1 (")
    assert proposal["args"]["priority"] == "high"
    assert await _actions(session) == []
    assert (await session.execute(select(func.count()).select_from(ActivityLog))).scalar_one() == activity_before
    assert fresh.id  # the fresh RFI is the one in the window

    wide = await svc.run(rule.id, user.id, dry_run=True, window_days=120)
    assert wide.matched == 2 and await _actions(session) == []


async def test_budget_overrun_raises_a_financial_risk_with_the_amount(session) -> None:
    user, project = await _setup(session)
    await make_budget(session, project.id, category="Concrete", budget="100000", forecast="112000")
    await make_budget(session, project.id, category="Steel", budget="50000", forecast="51000")
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Overrun", template_key="budget_overrun")
    run = await svc.run(rule.id, user.id)
    actions = await _actions(session, run.id)
    assert run.matched == 1 and len(actions) == 1
    assert actions[0].action_type == "risk.create"
    assert actions[0].payload["title"] == "Budget overrun: Concrete (+12 %)"
    assert str(actions[0].payload["impact_cost"]).startswith("12000")


async def test_every_template_is_a_valid_rule_for_an_editor(session) -> None:
    user, project = await _setup(session)
    svc = AgentRuleService(session)
    for key in TEMPLATES:
        rule = await svc.create(user.id, project_id=project.id, name=key, template_key=key)
        assert rule.version == 1 and rule.enabled is False
        dry = await svc.run(rule.id, user.id, dry_run=True)
        assert dry.status == "ok", (key, dry.error)


# ── permissions and escalation ─────────────────────────────────────────────


async def test_viewer_cannot_create_a_rule(session) -> None:
    user, project = await _setup(session, role="viewer")
    with pytest.raises(RuleError) as exc:
        await AgentRuleService(session).create(user.id, project_id=project.id, name="x", template_key="rfi_overdue")
    assert exc.value.status == 403 and exc.value.code == "forbidden"


async def test_rule_cannot_propose_what_the_owner_could_not_apply(session, monkeypatch) -> None:
    user, project = await _setup(session)
    monkeypatch.setitem(permission_registry._permissions, "risk.create", Role.MANAGER)
    with pytest.raises(RuleError) as exc:
        await AgentRuleService(session).create(user.id, project_id=project.id, name="x", template_key="budget_overrun")
    assert exc.value.code == "action_forbidden" and exc.value.extra["params"]["permission"] == "risk.create"


async def test_rule_on_a_project_the_user_cannot_open_is_refused(session) -> None:
    owner = await make_user(session)
    stranger = await make_user(session)
    project = await make_project(session, owner.id)
    with pytest.raises(RuleError) as exc:
        await AgentRuleService(session).create(stranger.id, project_id=project.id, name="x", template_key="rfi_overdue")
    assert exc.value.status == 404


async def test_other_users_even_admins_cannot_see_edit_or_run_a_rule(session) -> None:
    user, project = await _setup(session)
    admin = await make_user(session, role="admin")
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Mine", template_key="rfi_overdue")
    for call in (
        lambda: svc.get(rule.id, admin.id),
        lambda: svc.run(rule.id, admin.id),
        lambda: svc.update(rule.id, admin.id, name="hijack"),
        lambda: svc.set_enabled(rule.id, admin.id, True),
        lambda: svc.delete(rule.id, admin.id),
    ):
        with pytest.raises(RuleError) as exc:
            await call()
        assert exc.value.status == 404
    assert await svc.list_rules(admin.id) == ([], 0)


async def test_demoted_owner_rule_is_refused_and_recorded(session) -> None:
    user, project = await _setup(session)
    await make_rfi(session, project.id, user.id, number="RFI-9", due="2020-01-01")
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Overdue", template_key="rfi_overdue")
    await svc.set_enabled(rule.id, user.id, True)
    user.role = "viewer"
    await session.flush()

    from app.modules.agent_rules.service import fire_rules

    assert await fire_rules(session, [rule], trigger="schedule") == 0
    runs, _ = await svc.runs(rule.id, user.id)
    assert runs[0].status == "refused" and runs[0].error["code"] == "forbidden"
    assert await _actions(session) == []


async def test_owner_who_lost_the_project_is_refused(session) -> None:
    user, project = await _setup(session)
    other = await make_user(session)
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Overdue", template_key="rfi_overdue")
    project.owner_id = other.id
    await session.flush()
    with pytest.raises(RuleError) as exc:
        await svc.run(rule.id, user.id)
    assert exc.value.code == "project_not_found"


async def test_definition_cannot_reach_another_project_or_foreign_fields(session) -> None:
    user, project = await _setup(session)
    svc = AgentRuleService(session)
    bad = copy.deepcopy(TEMPLATES["rfi_overdue"]["definition"])
    bad["actions"][0]["args"]["project_id"] = str(uuid.uuid4())
    with pytest.raises(RuleError) as exc:
        await svc.create(user.id, project_id=project.id, name="x", definition=bad)
    assert exc.value.code == "invalid_definition"
    assert {p["code"] for p in exc.value.extra["problems"]} == {"unknown_argument"}

    leak = copy.deepcopy(TEMPLATES["rfi_overdue"]["definition"])
    leak["actions"][0]["args"]["description"] = "budget {{overrun_amount}}"
    with pytest.raises(RuleError) as exc:
        await svc.create(user.id, project_id=project.id, name="x", definition=leak)
    assert [p["code"] for p in exc.value.extra["problems"]] == ["unknown_placeholder"]


# ── versions, rollback, events ─────────────────────────────────────────────


async def test_editing_creates_a_version_and_runs_record_it(session) -> None:
    user, project = await _setup(session)
    await make_rfi(session, project.id, user.id, number="RFI-3", due="2020-01-01")
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Overdue", template_key="rfi_overdue")
    edited = copy.deepcopy(rule.definition)
    edited["conditions"][1]["value"] = 100000
    await svc.update(rule.id, user.id, definition=edited, note="stricter")
    assert rule.version == 2
    run = await svc.run(rule.id, user.id, dry_run=True, window_days=30)
    assert run.version == 2 and run.matched == 0
    original = (await svc.versions(rule.id, user.id))[0][-1].definition
    await svc.restore_version(rule.id, user.id, 1)
    assert rule.version == 3 and rule.definition == original
    assert [v.version for v in (await svc.versions(rule.id, user.id))[0]] == [3, 2, 1]


async def test_rollback_reverts_applied_and_rejects_waiting_proposals(session) -> None:
    from app.modules.erp_chat.actions.service import ChatActionService
    from app.modules.tasks.models import Task

    user, project = await _setup(session, role="manager")  # undoing a created task needs tasks.delete
    await make_boq_lines(session, project.id, [("1", "m", "3", "0"), ("2", "m", "4", "0")])
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Unpriced", template_key="unpriced_boq_lines")
    run = await svc.run(rule.id, user.id)
    first, second = await _actions(session, run.id)
    chat = ChatActionService(session)
    await chat.apply(first.id, await chat.viewer(user.id))
    assert first.status == "applied"
    task_id = uuid.UUID(str(first.applied_entity_id))
    assert await session.get(Task, task_id) is not None

    report = await svc.rollback_run(rule.id, run.id, user.id)

    assert len(report["reverted"]) == 1 and len(report["rejected"]) == 1 and not report["failed"], report
    await session.refresh(first)
    await session.refresh(second)
    assert first.status == "reverted" and second.status == "rejected"
    run_id = run.id
    session.expire_all()
    assert await session.get(Task, task_id) is None
    assert (await session.get(AgentRuleRun, run_id)).status == "rolled_back"


async def test_event_fires_only_rules_of_that_project_for_that_record(session) -> None:
    user, project = await _setup(session)
    _, other_project = await _setup(session)
    late = await make_rfi(session, project.id, user.id, number="RFI-A", due="2020-01-01")
    also_late = await make_rfi(session, project.id, user.id, number="RFI-B", due="2020-01-01")
    svc = AgentRuleService(session)
    definition = copy.deepcopy(TEMPLATES["rfi_overdue"]["definition"])
    definition["trigger"] = {"type": "event", "event": "rfi.updated"}
    rule = await svc.create(user.id, project_id=project.id, name="On update", definition=definition)
    await svc.set_enabled(rule.id, user.id, True)

    assert (
        await handle_event("rfi.updated", {"project_id": str(other_project.id), "rfi_id": str(late.id)}, session) == 0
    )
    assert await _actions(session) == []

    assert await handle_event("rfi.updated", {"project_id": str(project.id), "rfi_id": str(late.id)}, session) == 1
    actions = await _actions(session)
    assert len(actions) == 1 and "RFI-A" in actions[0].payload["title"]
    assert also_late.id  # not named by the event, so not proposed


async def test_rollback_never_undoes_what_the_user_could_not_undo_by_hand(session) -> None:
    from app.modules.erp_chat.actions.service import ChatActionService

    user, project = await _setup(session, role="editor")
    await make_boq_lines(session, project.id, [("1", "m", "3", "0")])
    svc = AgentRuleService(session)
    rule = await svc.create(user.id, project_id=project.id, name="Unpriced", template_key="unpriced_boq_lines")
    run = await svc.run(rule.id, user.id)
    (action,) = await _actions(session, run.id)
    chat = ChatActionService(session)
    await chat.apply(action.id, await chat.viewer(user.id))

    report = await svc.rollback_run(rule.id, run.id, user.id)

    assert [f["code"] for f in report["failed"]] == ["forbidden"] and not report["reverted"]
    assert action.status == "applied"
    assert (await session.get(AgentRuleRun, run.id)).status == "ok"
