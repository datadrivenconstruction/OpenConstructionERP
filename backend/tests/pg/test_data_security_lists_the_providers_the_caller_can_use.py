# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``GET /api/system/data-security`` names the caller's AI providers and says for the whole server if AI is in use."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as database
from app.config import get_settings
from app.dependencies import get_current_user_id
from app.main import create_app
from app.modules.ai import configured_providers
from app.modules.ai.configured_providers import key_providers
from app.modules.ai.models import AISettings

_app = lru_cache(maxsize=1)(create_app)


async def _ai(caller: uuid.UUID) -> dict[str, Any]:
    app = _app()
    app.dependency_overrides[get_current_user_id] = lambda: str(caller)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/system/data-security")
    assert response.status_code == 200, response.text
    return response.json()["ai"]


_NONE = {"enabled": False, "providers": [], "offline_capable": True, "external_calls": False}
_IN_USE = {**_NONE, "enabled": True, "external_calls": True}


@pytest.fixture
async def shared(pg_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncSession:
    """The endpoint reads the test's own session, on a server without any key."""

    @asynccontextmanager
    async def shared_session():
        yield pg_session

    monkeypatch.setattr(database, "async_session_factory", shared_session)
    monkeypatch.setattr(configured_providers, "_key_from_env_and_config", lambda _provider: None)
    for provider in key_providers():
        if f"{provider}_api_key" in type(get_settings()).model_fields:
            monkeypatch.setattr(get_settings(), f"{provider}_api_key", None)
    # The answer is about every row, so rows of other tests would change it.
    await pg_session.execute(delete(AISettings))
    return pg_session


async def test_the_panel_names_the_callers_providers_and_answers_for_the_server(
    shared: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_key, without_keys = uuid.uuid4(), uuid.uuid4()
    shared.add(AISettings(user_id=without_keys, openai_api_key=""))
    await shared.flush()
    assert await _ai(without_keys) == _NONE

    shared.add(AISettings(user_id=with_key, gemini_api_key="ciphertext", preferred_model="gemini"))
    await shared.flush()
    assert await _ai(with_key) == {**_IN_USE, "providers": ["Gemini"]}
    # In use on this server, without a word on who uses it or which provider it is.
    assert await _ai(without_keys) == _IN_USE

    # A key set for the whole server counts for everyone.
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "server-wide")
    assert (await _ai(without_keys))["providers"] == ["Anthropic"]
    assert (await _ai(with_key))["providers"] == ["Anthropic", "Gemini"]


@pytest.mark.parametrize("provider", list(key_providers()))
async def test_a_key_of_any_provider_counts(shared: AsyncSession, provider: str) -> None:
    # Rows without a key come first, so an answer read from any one row would be wrong.
    shared.add_all([AISettings(user_id=uuid.uuid4()) for _ in range(3)])
    await shared.flush()
    assert await _ai(uuid.uuid4()) == _NONE
    owner = uuid.uuid4()
    shared.add(AISettings(user_id=owner, **{f"{provider}_api_key": "ciphertext"}))
    await shared.flush()
    assert await _ai(uuid.uuid4()) == _IN_USE
    assert await _ai(owner) == {**_IN_USE, "providers": [key_providers()[provider]]}


async def test_a_key_in_the_command_line_config_counts(shared: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(configured_providers, "_key_from_env_and_config", lambda _provider: ("openai", "k"))
    assert await _ai(uuid.uuid4()) == _IN_USE


async def test_an_answer_that_cannot_be_read_is_not_a_no(shared: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(_session: Any) -> bool:
        raise RuntimeError("no answer")

    monkeypatch.setattr(configured_providers, "anybody_has_key", broken)
    assert await _ai(uuid.uuid4()) == _IN_USE
