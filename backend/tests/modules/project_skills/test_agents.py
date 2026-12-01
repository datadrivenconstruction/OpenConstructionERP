# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills in the database: seeding, versions, agent tools, the document controller and apply."""

from __future__ import annotations

import contextlib
import uuid

import pytest
from sqlalchemy import select

from app.core import project_skills as hook
from app.modules.ai_agents import catalogue_service as cs
from app.modules.ai_agents.base import Agent, AgentRunner
from app.modules.ai_agents.models import AgentDraft, AgentRun, ProjectAgentGuard, ProjectAgentSetting
from app.modules.cde.models import DocumentContainer
from app.modules.project_skills import events, tools
from app.modules.project_skills.document_controller import (
    AGENT_NAME,
    KIND_MISSING,
    KIND_RENAME,
    KIND_SUITABILITY,
    register_document_controller,
    review_container,
)
from app.modules.project_skills.providers import register_builtin_providers
from app.modules.project_skills.schemas import SkillCreate, SkillUpdate
from app.modules.project_skills.service import ProjectSkillService, SkillsSourceImpl
from app.modules.projects.models import Project
from tests._pg import transactional_session

GOOD = "PRJ1-ABC-ZZ-01-DR-A-0001"
BAD = "prj1_abc_zz_01_dr_a_0001"


@pytest.fixture
async def session(monkeypatch):
    monkeypatch.setattr(hook, "_PROVIDERS", {})
    monkeypatch.setattr(hook, "_SOURCE", {})
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.fixture
async def project(session):
    p = Project(name="Skills test", owner_id=uuid.uuid4(), country_code="DE")
    session.add(p)
    await session.flush()
    return p


def _install() -> None:
    hook.register_skills_source(SkillsSourceImpl())
    register_builtin_providers()
    register_document_controller()


async def _seed(session, project) -> None:
    await ProjectSkillService(session).seed(project.id, "iso19650", project.owner_id)


async def _container(session, project, code: str, state: str = "wip", suitability: str | None = None):
    c = DocumentContainer(
        project_id=project.id, container_code=code, title=code, cde_state=state, suitability_code=suitability
    )
    session.add(c)
    await session.flush()
    return c


async def _enable(session, project, **config) -> None:
    session.add(ProjectAgentSetting(project_id=project.id, agent_name=AGENT_NAME, enabled=True, config=config))
    await session.flush()


@contextlib.asynccontextmanager
async def _same(session):
    yield session


async def test_seed_picks_the_country_preset_and_edits_are_versioned(session, project) -> None:
    svc = ProjectSkillService(session)
    out = await svc.seed(project.id, None, project.owner_id)
    assert out["preset"] == "DE" and out["created"]
    again = await svc.seed(project.id, None, project.owner_id)
    assert again["created"] == [] and sorted(again["skipped"]) == sorted(out["created"])
    row = next(r for r in await svc.list_skills(project.id) if r.key == "approval_stages")
    row = await svc.update(row, SkillUpdate(instructions="LPH 1-9, sign-off by the client", change_note="x"), None)
    assert row.version == 2
    assert [v.version for v in await svc.versions(row.id)] == [2, 1]
    same = await svc.update(row, SkillUpdate(instructions="LPH 1-9, sign-off by the client"), None)
    assert same.version == 2


async def test_tools_say_not_configured_without_providers_and_answer_with_them(session, project) -> None:
    for tool in tools.SKILL_TOOLS:
        got = await tools.run_skill_tool(session, project.id, tool, {"name": "x", "query": "x"})
        assert got["status"] == "not_configured"
    _install()
    await _seed(session, project)
    got = await tools.run_skill_tool(session, project.id, tools.TOOL_CHECK_NAME, {"name": BAD})
    assert got["status"] == "checked" and not got["ok"] and got["suggestion"] == GOOD
    assert got["sources"][0]["key"] == "naming"
    rules = await tools.run_skill_tool(session, project.id, tools.TOOL_LIST_RULES, {"key": "status_codes"})
    assert [r["key"] for r in rules["rules"]] == ["status_codes"]
    norms = await tools.run_skill_tool(session, project.id, tools.TOOL_FIND_NORM, {"query": "19650"})
    assert norms["status"] == "found"
    # This preset has no sheet set skill, so completeness stays unconfigured.
    got = await tools.run_skill_tool(session, project.id, tools.TOOL_COMPLETENESS, {})
    assert got["status"] == "not_configured"


async def test_agent_tool_needs_a_project_and_access(session, project, monkeypatch) -> None:
    monkeypatch.setattr(tools, "_session_factory", lambda: _same(session))
    out = await tools._agent_call(tools.TOOL_LIST_RULES, {"__agent_context__": {"user_id": str(uuid.uuid4())}})
    assert out["status"] == "no_project"
    stranger = {"user_id": str(uuid.uuid4()), "project_id": str(project.id)}
    out = await tools._agent_call(tools.TOOL_LIST_RULES, {"__agent_context__": stranger})
    assert out["status"] == "unavailable"


async def test_every_agent_run_gets_the_rules_and_the_rule_tools(session, project) -> None:
    from app.modules.ai_agents.base import FunctionTool, global_tool_registry, register_always_available_tool

    _install()
    await _seed(session, project)
    brief = await hook.build_skills_context(session, project.id, query="naming", budget_tokens=hook.skills_budget(8000))
    assert "[naming v1]" in brief and hook.estimate_tokens(brief) <= 1500

    async def noop(**_):
        return {}

    global_tool_registry.register(FunctionTool("list_project_rules", "d", {"type": "object"}, noop))
    register_always_available_tool("list_project_rules")
    seen: dict = {}

    class Bridge:
        async def next_step(self, *, system_prompt, messages, tools):
            seen["prompt"], seen["tools"] = system_prompt, {t.name for t in tools}
            return {"type": "final", "text": "ok"}, 10

    agent = Agent(name="custom_x", system_prompt="Base.", allowed_tools=["some_other_tool"])
    await AgentRunner(Bridge()).run(agent, "hi", skills_brief=brief)
    assert seen["prompt"].startswith("Base.") and "[naming v1]" in seen["prompt"]
    assert "list_project_rules" in seen["tools"]


async def test_controller_drafts_rename_and_status_with_sources_then_dedupes(session, project) -> None:
    _install()
    await _seed(session, project)
    await _enable(session, project)
    c = await _container(session, project, BAD, "wip", "S2")
    seen: dict = {}

    class Bridge:
        async def next_step(self, *, system_prompt, messages, tools):
            seen["prompt"] = system_prompt
            return {"type": "final", "text": "Rename and fix the status."}, 40

    run, drafts = await review_container(
        session,
        project_id=project.id,
        container_id=c.id,
        revision_id="r1",
        trigger="event:cde_revision",
        llm=Bridge(),
    )
    kinds = {d.draft_kind: d for d in drafts}
    assert set(kinds) == {KIND_RENAME, KIND_SUITABILITY}
    rename = kinds[KIND_RENAME]
    assert rename.payload["suggestion"] == GOOD and rename.confidence >= 0.8
    assert {s["kind"] for s in rename.sources} == {"project_skill", "cde_container"}
    assert kinds[KIND_SUITABILITY].payload["suggestion"] == "S0"
    assert rename.payload["narrative"] == "Rename and fix the status." and run.total_tokens == 40
    assert "Project rules" in seen["prompt"]
    assert run.trigger_source == "event:cde_revision" and run.status == "completed"
    again = await review_container(session, project_id=project.id, container_id=c.id, revision_id="r2", use_ai=False)
    assert again == (None, [])


async def test_controller_skips_when_disabled_unconfigured_or_halted(session, project) -> None:
    _install()
    c = await _container(session, project, "bad name")
    assert await review_container(session, project_id=project.id, container_id=c.id, use_ai=False) == (None, [])
    await _enable(session, project)
    assert await review_container(session, project_id=project.id, container_id=c.id, use_ai=False) == (None, [])
    await _seed(session, project)
    session.add(ProjectAgentGuard(project_id=project.id, halted=True))
    await session.flush()
    assert await review_container(session, project_id=project.id, container_id=c.id, use_ai=False) == (None, [])
    runs = (await session.execute(select(AgentRun).where(AgentRun.project_id == project.id))).scalars().all()
    assert runs == []


async def test_missing_sheets_come_from_a_sheet_set_skill(session, project) -> None:
    _install()
    await _enable(session, project, check_name=False, check_status=False)
    await ProjectSkillService(session).create(
        SkillCreate(
            project_id=project.id,
            key="sheets",
            kind="sheet_set",
            title="Required sheets",
            rule={"required_sheets": ["A-101", "A-102"]},
        ),
        project.owner_id,
    )
    await _container(session, project, "A-101")
    _, drafts = await review_container(session, project_id=project.id, package_id="pkg-1", use_ai=False)
    assert [d.draft_kind for d in drafts] == [KIND_MISSING]
    assert drafts[0].payload["missing"] == ["A-102"]
    out = await cs.CatalogueService(session).review(
        drafts[0].id, project_id=project.id, decision="accepted", user_id=project.owner_id, apply=True
    )
    assert out.status == "accepted" and out.applied_record_id is None


async def test_event_runs_the_controller_and_accept_applies_through_cde(session, project) -> None:
    _install()
    await _seed(session, project)
    await _enable(session, project, check_status=False, check_sheets=False)
    c = await _container(session, project, BAD, "wip", "S0")
    data = {"project_id": str(project.id), "container_id": str(c.id), "to_state": "wip"}
    assert await events.handle("cde.container.promoted", data, lambda: _same(session)) == 0
    data["revision_id"] = str(uuid.uuid4())
    assert await events.handle("cde.revision.published", data, lambda: _same(session)) == 1
    stmt = select(AgentDraft).where(AgentDraft.project_id == project.id)
    draft = (await session.execute(stmt)).scalar_one()
    assert draft.draft_kind == KIND_RENAME and draft.created_by == project.owner_id

    out = await cs.CatalogueService(session).review(
        draft.id, project_id=project.id, decision="accepted", user_id=project.owner_id, apply=True
    )
    await session.refresh(c)
    assert out.status == "accepted" and out.applied_record_id == str(c.id)
    assert c.container_code == GOOD


async def test_a_refused_apply_keeps_the_draft_pending(session, project) -> None:
    _install()
    c = await _container(session, project, "OLD", "archived")
    draft = AgentDraft(
        project_id=project.id,
        agent_name=AGENT_NAME,
        draft_kind=KIND_RENAME,
        title="Rename",
        payload={"container_id": str(c.id), "suggestion": "NEW"},
        confidence=0.9,
        sources=[],
        status="pending",
        created_by=project.owner_id,
    )
    session.add(draft)
    await session.flush()
    with pytest.raises(cs.CatalogueError) as exc:
        await cs.CatalogueService(session).review(
            draft.id, project_id=project.id, decision="accepted", user_id=project.owner_id, apply=True
        )
    assert exc.value.code == "apply_failed" and draft.status == "pending"
