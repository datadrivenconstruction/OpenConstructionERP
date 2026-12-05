"""Every AI caller that shows a refused key does so in the user's language."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import set_locale, t
from app.modules.ai import ai_client
from app.modules.ai.models import AISettings
from app.modules.ai.router import advisor_chat
from app.modules.ai.schemas import QuickEstimateRequest
from app.modules.ai.service import AIService
from app.modules.ai_agents.base import Agent, AgentRunner, ToolRegistry
from app.modules.ai_agents.llm import CallAILLM
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


@pytest.fixture(autouse=True)
def _provider_refuses_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(401, json={"error": {"message": "Incorrect API key provided"}}, request=request)

    async def _refuse(*args: object, **kwargs: object) -> None:
        raise httpx.HTTPStatusError("unauth", request=request, response=response)

    monkeypatch.setattr(ai_client, "call_openai", _refuse)


@pytest.fixture(autouse=True)
def _restore_locale() -> AsyncIterator[None]:
    yield
    set_locale("en")


async def _user_with_key(session: AsyncSession) -> User:
    user = User(
        email=f"u-{uuid.uuid4().hex[:8]}@test.io",
        hashed_password="x",
        full_name="Test User",
        role="editor",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    session.add(AISettings(user_id=user.id, openai_api_key="sk-bad", preferred_model="gpt-4o"))
    await session.flush()
    return user


class _Response:
    headers: dict[str, str] = {}


async def test_advisor_chat_shows_the_refused_key_in_german(session: AsyncSession) -> None:
    user = await _user_with_key(session)
    out = await advisor_chat(
        body={"message": "Was kostet ein Betonfundament?", "locale": "de"},
        session=session,
        user_id=str(user.id),
        response=_Response(),
        _remaining=10,
    )
    answer = out["answer"]
    assert answer == t("ai.advisor.key_invalid", "de")
    assert "invalid or expired" not in answer


async def test_quick_estimate_400_shows_the_refused_key_in_german(session: AsyncSession) -> None:
    user = await _user_with_key(session)
    set_locale("de")
    with pytest.raises(HTTPException) as caught:
        await AIService(session).quick_estimate(
            str(user.id), QuickEstimateRequest(description="Bürogebäude, drei Geschosse, 1200 m2")
        )
    assert caught.value.status_code == 400
    assert caught.value.detail == t("ai.advisor.key_invalid", "de")


async def test_an_agent_run_records_the_refused_key_in_german() -> None:
    set_locale("de")
    llm = CallAILLM(provider="openai", api_key="sk-bad")
    agent = Agent(name="a", system_prompt="s", allowed_tools=[], max_iterations=2)
    result = await AgentRunner(llm).run(agent, "hi", tool_registry=ToolRegistry())
    assert result.failure_reason == "llm_error"
    error = next(s for s in result.steps if s.role == "error")
    assert error.content["message"] == t("ai.advisor.key_invalid", "de")[:300]


async def test_photo_estimate_400_and_job_show_the_refused_key_in_german(session: AsyncSession) -> None:
    user = await _user_with_key(session)
    set_locale("de")
    with pytest.raises(HTTPException) as caught:
        await AIService(session).photo_estimate(str(user.id), b"\xff\xd8\xff\xe0jpeg", "site.jpg")
    assert caught.value.status_code == 400
    assert caught.value.detail == t("ai.advisor.key_invalid", "de")
    assert await _failed_job_error(session, user) == t("ai.advisor.key_invalid", "de")


async def test_file_estimate_400_and_job_show_the_refused_key_in_german(session: AsyncSession) -> None:
    user = await _user_with_key(session)
    set_locale("de")
    with pytest.raises(HTTPException) as caught:
        await AIService(session).file_estimate(
            str(user.id), b"Pos;Beschreibung\n1;Betonfundament C25/30 100 m3\n", "boq.csv", "csv", "csv"
        )
    assert caught.value.status_code == 400
    assert caught.value.detail == t("ai.advisor.key_invalid", "de")
    assert await _failed_job_error(session, user) == t("ai.advisor.key_invalid", "de")


async def test_quick_estimate_job_shows_the_refused_key_in_german(session: AsyncSession) -> None:
    user = await _user_with_key(session)
    set_locale("de")
    with pytest.raises(HTTPException):
        await AIService(session).quick_estimate(
            str(user.id), QuickEstimateRequest(description="Bürogebäude, drei Geschosse, 1200 m2")
        )
    assert await _failed_job_error(session, user) == t("ai.advisor.key_invalid", "de")


async def _failed_job_error(session: AsyncSession, user: User) -> str | None:
    from sqlalchemy import select

    from app.modules.ai.models import AIEstimateJob

    job = (await session.execute(select(AIEstimateJob).where(AIEstimateJob.user_id == user.id))).scalars().one()
    assert job.status == "failed"
    return job.error_message
