"""A manual agent run started from the API gets the project's rules, like every other run.

Worked example: project P has the rule "concrete grades per EN 206". An
estimator starts the reviewer agent on P from the Agents page; the run happens
in a background task. That run must read the same rules block a scheduled or
event-triggered run on P reads, not run without them.
"""

from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.ai_agents import router as agents_router


class _Repo:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    async def update_fields(self, _run_id: uuid.UUID, **fields: Any) -> None:
        self.updates.append(fields)

    async def create(self, row: Any) -> Any:
        return row


class _Session:
    async def commit(self) -> None:
        return None


@pytest.mark.asyncio
async def test_background_run_passes_the_project_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    run_repo = _Repo()

    class _Service:
        def __init__(self, _session: Any) -> None:
            self.run_repo = run_repo
            self.step_repo = _Repo()

        async def resolve_agent(self, _name: str, _uid: uuid.UUID) -> Any:
            return SimpleNamespace(name="estimate_reviewer", max_total_tokens=20_000)

    class _Runner:
        def __init__(self, _bridge: Any, on_step: Any = None) -> None:
            pass

        async def run(self, _agent: Any, _text: str, *, context: Any, skills_brief: str | None = None, **_: Any) -> Any:
            seen["skills_brief"] = skills_brief
            seen["context"] = context
            return SimpleNamespace(
                status="completed",
                failure_reason=None,
                final_output="ok",
                trust=None,
                iterations=1,
                total_tokens=10,
            )

    @contextlib.asynccontextmanager
    async def _factory():  # type: ignore[no-untyped-def]
        yield _Session()

    async def _bridge(*_a: Any, **_k: Any) -> object:
        return object()

    async def _rules(_session: Any, project_id: Any, *, query: str = "", budget_tokens: int = 0) -> str:
        return f"RULES for {project_id}" if project_id else ""

    monkeypatch.setattr(agents_router, "async_session_factory", _factory)
    monkeypatch.setattr(agents_router, "AgentService", _Service)
    monkeypatch.setattr("app.modules.ai_agents.service._resolve_production_llm", _bridge)
    monkeypatch.setattr("app.modules.ai_agents.base.AgentRunner", _Runner)
    monkeypatch.setattr("app.core.project_skills.build_skills_context", _rules)

    project_id = uuid.uuid4()
    await agents_router._run_in_background_as_user(
        user_id=uuid.uuid4(),
        agent_name="estimate_reviewer",
        user_input="check the slab rates",
        project_id=project_id,
        run_id=uuid.uuid4(),
    )

    assert seen["skills_brief"] == f"RULES for {project_id}"
    assert seen["context"]["project_id"] == str(project_id)
    assert run_repo.updates[-1]["status"] == "completed"
