"""Event-triggered agent runs against PostgreSQL (transaction-isolated).

Worked examples:

* an RFI is created on project P: the owner's subscribed agent gets one run on
  P tagged ``event:rfi_created``; a stranger's subscribed agent gets none; a
  team member's and an admin's agents do run;
* the owner has no AI credentials: the run is ``skipped`` with ``no_llm``;
* 30 positions of one BOQ are edited at once: one run per agent, not 30;
* an agent over its hourly cap: one ``skipped`` run with ``rate_limited``,
  then nothing more in that window;
* publishing through the real event bus queues the event and the flush
  creates the run, without the publisher seeing an error.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import event_bus
from app.modules.ai_agents import events as agent_events
from app.modules.ai_agents.events import AgentRateLimiter, TriggerDispatcher
from app.modules.ai_agents.models import AgentRun
from app.modules.ai_agents.permissions import register_ai_agents_permissions
from app.modules.ai_agents.service import AgentService
from app.modules.boq.models import BOQ
from app.modules.projects.models import Project
from app.modules.teams.models import Team, TeamMembership
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.fixture(autouse=True)
def _no_ai_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Behave as if no AI provider is configured, whatever the machine's environment holds."""

    async def _none(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("app.modules.ai_agents.service._resolve_production_llm", _none)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    register_ai_agents_permissions()
    async with transactional_session() as s:
        yield s


def _factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    """Session factory handing the dispatcher the test's own session."""

    @contextlib.asynccontextmanager
    async def _open() -> AsyncIterator[AsyncSession]:
        yield session

    return _open


async def _user(session: AsyncSession, role: str = "editor", *, active: bool = True) -> uuid.UUID:
    user = User(
        email=f"trig-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="x",
        full_name="Trigger user",
        role=role,
        is_active=active,
    )
    session.add(user)
    await session.flush()
    return user.id


async def _project(session: AsyncSession, owner: uuid.UUID) -> uuid.UUID:
    project = Project(name=f"Trig {uuid.uuid4().hex[:6]}", currency="EUR", owner_id=owner)
    session.add(project)
    await session.flush()
    return project.id


async def _agent(session: AsyncSession, owner: uuid.UUID, trigger: str) -> str:
    svc = AgentService(session)
    row = await svc.create_custom_agent(
        user_id=owner,
        display_name="Watcher",
        tagline="",
        description="",
        category="general",
        icon="bot",
        example_prompts=[],
        guided={"goal": "review what changed"},
        system_prompt="",
    )
    await session.flush()
    await svc.set_triggers(agent_id=row.id, user_id=owner, triggers=[trigger])
    await session.flush()
    return f"custom:{row.id}"


async def _runs(session: AsyncSession, agent_name: str) -> list[AgentRun]:
    from sqlalchemy import select

    stmt = select(AgentRun).where(AgentRun.agent_name == agent_name)
    return list((await session.execute(stmt)).scalars().all())


async def test_rfi_trigger_respects_project_access(session: AsyncSession) -> None:
    owner = await _user(session)
    stranger = await _user(session)
    member = await _user(session)
    admin = await _user(session, role="admin")
    project = await _project(session, owner)
    team = Team(project_id=project, name="Site team")
    session.add(team)
    await session.flush()
    session.add(TeamMembership(team_id=team.id, user_id=member, role="member"))
    await session.flush()

    owner_agent = await _agent(session, owner, "rfi_created")
    stranger_agent = await _agent(session, stranger, "rfi_created")
    member_agent = await _agent(session, member, "rfi_created")
    admin_agent = await _agent(session, admin, "rfi_created")

    d = TriggerDispatcher(debounce_seconds=3600, session_factory=_factory(session))
    d.enqueue("rfi.created", {"project_id": str(project), "rfi_id": str(uuid.uuid4()), "rfi_number": "RFI-001"})
    assert await d.flush_all() == 3

    runs = await _runs(session, owner_agent)
    assert len(runs) == 1
    assert runs[0].project_id == project
    assert runs[0].trigger_source == "event:rfi_created"
    assert "RFI-001" in runs[0].user_input
    # No AI credentials: recorded as skipped with the reason, never a silent success.
    assert runs[0].status == "skipped"
    assert runs[0].failure_reason == "no_llm"

    assert await _runs(session, stranger_agent) == []
    assert len(await _runs(session, member_agent)) == 1
    assert len(await _runs(session, admin_agent)) == 1


async def test_inactive_owner_or_viewer_does_not_fire(session: AsyncSession) -> None:
    gone = await _user(session, active=False)
    viewer = await _user(session, role="viewer")
    project = await _project(session, gone)
    gone_agent = await _agent(session, gone, "document_uploaded")
    viewer_project = await _project(session, viewer)
    viewer_agent = await _agent(session, viewer, "document_uploaded")

    d = TriggerDispatcher(debounce_seconds=3600, session_factory=_factory(session))
    d.enqueue("document.uploaded", {"project_id": str(project), "document_id": "d1", "name": "a.pdf"})
    d.enqueue("document.uploaded", {"project_id": str(viewer_project), "document_id": "d2", "name": "b.pdf"})
    assert await d.flush_all() == 0
    assert await _runs(session, gone_agent) == []
    assert await _runs(session, viewer_agent) == []


async def test_bulk_position_edits_start_one_run(session: AsyncSession) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    boq = BOQ(project_id=project, name="Main BOQ")
    session.add(boq)
    await session.flush()
    boq_id = str(boq.id)
    agent = await _agent(session, owner, "boq_position_changed")

    d = TriggerDispatcher(debounce_seconds=3600, session_factory=_factory(session))
    for _ in range(30):
        d.enqueue("boq.position.updated", {"boq_id": boq_id, "position_id": str(uuid.uuid4())})
    assert await d.flush_all() == 1

    runs = await _runs(session, agent)
    assert len(runs) == 1
    assert runs[0].project_id == project
    assert runs[0].user_input.startswith("30 'boq_position_changed' events")


async def test_rate_limit_records_one_skipped_run(session: AsyncSession) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    agent = await _agent(session, owner, "rfi_created")

    d = TriggerDispatcher(
        debounce_seconds=3600,
        limiter=AgentRateLimiter(max_runs=1),
        session_factory=_factory(session),
    )
    for n in range(3):
        d.enqueue("rfi.created", {"project_id": str(project), "rfi_id": str(uuid.uuid4()), "rfi_number": f"R{n}"})
        await d.flush_all()

    runs = await _runs(session, agent)
    assert len(runs) == 2
    assert sorted(r.failure_reason or "" for r in runs) == ["no_llm", "rate_limited"]
    assert {r.status for r in runs} == {"skipped"}


async def test_manual_run_without_llm_still_fails(session: AsyncSession) -> None:
    owner = await _user(session)
    agent = await _agent(session, owner, "rfi_created")
    run = await AgentService(session).start_run(user_id=owner, agent_name=agent, user_input="hi")
    assert run.status == "failed"
    assert run.failure_reason == "no_llm"


async def test_publishing_the_event_creates_a_run(session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    agent = await _agent(session, owner, "rfi_created")

    d = TriggerDispatcher(debounce_seconds=3600, session_factory=_factory(session))
    monkeypatch.setattr(agent_events, "dispatcher", d)
    agent_events.register_event_handlers()
    try:
        result = await event_bus.publish(
            "rfi.created",
            {"project_id": str(project), "rfi_id": str(uuid.uuid4()), "rfi_number": "RFI-042"},
            source_module="oe_rfi",
        )
        assert not [e for e in result.errors if e["handler"] == "ai_agents.on_trigger_event"]
        assert len(d.pending) == 1
        assert await d.flush_all() == 1
    finally:
        d.cancel_pending()

    runs = await _runs(session, agent)
    assert len(runs) == 1
    assert runs[0].trigger_source == "event:rfi_created"
