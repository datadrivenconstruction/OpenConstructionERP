"""Project kill switch and proposal-apply guards for AI-agent runs (PostgreSQL, transaction-isolated).

Worked examples:

* a project manager stops all agents on project P: a manual run on P fails
  with ``halted``, a scheduled run is recorded ``skipped`` with ``halted``, an
  RFI created on P starts no triggered run at all; project Q is unaffected;
* a drafter run with stated confidence 0.82 is applied to a BOQ: every created
  line carries 0.82, not an invented constant; a run that stated nothing
  leaves the confidence empty;
* the same run is applied to the same BOQ twice (double click, second tab):
  the second apply is refused and the BOQ keeps one copy of each line.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai_agents.catalogue_service import CatalogueService
from app.modules.ai_agents.events import TriggerDispatcher
from app.modules.ai_agents.models import AgentRun, AgentStep
from app.modules.ai_agents.permissions import register_ai_agents_permissions
from app.modules.ai_agents.proposals import PROPOSAL_KIND
from app.modules.ai_agents.service import AgentService, ProposalsAlreadyAppliedError
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.fixture(autouse=True)
def _no_ai_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _none(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("app.modules.ai_agents.service._resolve_production_llm", _none)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    register_ai_agents_permissions()
    async with transactional_session() as s:
        yield s


@pytest_asyncio.fixture
async def fk_free_session() -> AsyncIterator[AsyncSession]:
    async with transactional_session(disable_fks=True) as s:
        yield s


def _factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    @contextlib.asynccontextmanager
    async def _open() -> AsyncIterator[AsyncSession]:
        yield session

    return _open


async def _user(session: AsyncSession) -> uuid.UUID:
    user = User(
        email=f"halt-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="x",
        full_name="Halt user",
        role="editor",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    return user.id


async def _project(session: AsyncSession, owner: uuid.UUID, currency: str = "EUR") -> uuid.UUID:
    project = Project(name=f"Halt {uuid.uuid4().hex[:6]}", currency=currency, owner_id=owner)
    session.add(project)
    await session.flush()
    return project.id


async def _custom_agent(session: AsyncSession, owner: uuid.UUID, trigger: str) -> str:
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


async def _halt(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await CatalogueService(session).set_halt(project_id, halted=True, reason="Tender freeze", user_id=user_id)
    await session.flush()


# ── Kill switch ─────────────────────────────────────────────────────────────


async def test_halted_project_refuses_manual_and_scheduled_runs(session: AsyncSession) -> None:
    owner = await _user(session)
    halted = await _project(session, owner)
    open_project = await _project(session, owner)
    agent = await _custom_agent(session, owner, "rfi_created")
    await _halt(session, halted, owner)
    svc = AgentService(session)

    manual = await svc.start_run(user_id=owner, agent_name=agent, user_input="hi", project_id=halted)
    assert (manual.status, manual.failure_reason) == ("failed", "halted")

    scheduled = await svc.start_run(
        user_id=owner, agent_name=agent, user_input="hi", project_id=halted, trigger_source="schedule"
    )
    assert (scheduled.status, scheduled.failure_reason) == ("skipped", "halted")

    # Another project of the same owner is not stopped: it reaches the LLM step (none configured here).
    other = await svc.start_run(user_id=owner, agent_name=agent, user_input="hi", project_id=open_project)
    assert other.failure_reason == "no_llm"


async def test_halted_project_starts_no_triggered_run(session: AsyncSession) -> None:
    owner = await _user(session)
    halted = await _project(session, owner)
    open_project = await _project(session, owner)
    agent = await _custom_agent(session, owner, "rfi_created")
    await _halt(session, halted, owner)

    d = TriggerDispatcher(debounce_seconds=3600, session_factory=_factory(session))
    d.enqueue("rfi.created", {"project_id": str(halted), "rfi_id": str(uuid.uuid4()), "rfi_number": "RFI-7"})
    assert await d.flush_all() == 0

    d.enqueue("rfi.created", {"project_id": str(open_project), "rfi_id": str(uuid.uuid4()), "rfi_number": "RFI-8"})
    assert await d.flush_all() == 1

    from sqlalchemy import select

    runs = (await session.execute(select(AgentRun).where(AgentRun.agent_name == agent))).scalars().all()
    assert [r.project_id for r in runs] == [open_project]


# ── Apply guards ────────────────────────────────────────────────────────────


async def _drafter_run(session: AsyncSession, owner: uuid.UUID, project_id: uuid.UUID, trust: dict | None) -> uuid.UUID:
    svc = AgentService(session)
    run = await svc.run_repo.create(
        AgentRun(
            agent_name="boq_drafter",
            project_id=project_id,
            user_id=owner,
            status="completed",
            user_input="draft a slab",
            final_output="Drafted 2 positions.",
            trust=trust,
        )
    )
    await session.flush()
    for idx, (desc, qty, rate) in enumerate([("Ground slab C30/37", 30, "165.00"), ("Mesh A393", 420, "3.85")]):
        await svc.step_repo.create(
            AgentStep(
                run_id=run.id,
                step_idx=idx + 1,
                role="observation",
                content={
                    "kind": PROPOSAL_KIND,
                    "description": desc,
                    "unit": "m3" if idx == 0 else "m2",
                    "qty": qty,
                    "unit_rate": rate,
                    "currency": "EUR",
                },
            )
        )
    await session.flush()
    return run.id


async def _boq(session: AsyncSession, project_id: uuid.UUID) -> uuid.UUID:
    from app.modules.boq.schemas import BOQCreate
    from app.modules.boq.service import BOQService

    boq = await BOQService(session).create_boq(BOQCreate(project_id=project_id, name="Draft", currency="EUR"))
    await session.flush()
    return boq.id


async def test_applied_lines_carry_the_runs_confidence(fk_free_session: AsyncSession) -> None:
    from app.modules.boq.service import BOQService

    owner = uuid.uuid4()
    project = await _project(fk_free_session, owner)
    stated = await _drafter_run(fk_free_session, owner, project, {"confidence": 0.82})
    silent = await _drafter_run(fk_free_session, owner, project, None)
    boq_a = await _boq(fk_free_session, project)
    boq_b = await _boq(fk_free_session, project)
    svc = AgentService(fk_free_session)

    await svc.apply_run_proposals(run_id=stated, user_id=owner, boq_id=boq_a)
    await svc.apply_run_proposals(run_id=silent, user_id=owner, boq_id=boq_b)
    await fk_free_session.flush()

    lines_a = (await BOQService(fk_free_session).get_boq_with_positions(boq_a)).positions
    lines_b = (await BOQService(fk_free_session).get_boq_with_positions(boq_b)).positions
    assert {p.confidence for p in lines_a} == {0.82}
    assert {p.confidence for p in lines_b} == {None}


async def test_second_apply_into_the_same_boq_is_refused(fk_free_session: AsyncSession) -> None:
    from app.modules.boq.service import BOQService

    owner = uuid.uuid4()
    project = await _project(fk_free_session, owner)
    run_id = await _drafter_run(fk_free_session, owner, project, {"confidence": 0.7})
    boq_id = await _boq(fk_free_session, project)
    other_boq = await _boq(fk_free_session, project)
    svc = AgentService(fk_free_session)

    first = await svc.apply_run_proposals(run_id=run_id, user_id=owner, boq_id=boq_id)
    await fk_free_session.flush()
    assert first is not None
    assert first["created"] == 2

    with pytest.raises(ProposalsAlreadyAppliedError):
        await svc.apply_run_proposals(run_id=run_id, user_id=owner, boq_id=boq_id)

    boq = await BOQService(fk_free_session).get_boq_with_positions(boq_id)
    assert boq.position_count == 2

    # Another BOQ (an alternative, a second lot) may still take the same proposals.
    again = await svc.apply_run_proposals(run_id=run_id, user_id=owner, boq_id=other_boq)
    assert again is not None
    assert again["created"] == 2
