# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``GET /api/system/data-security`` lists the AI providers the caller can use."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as database
from app.config import get_settings
from app.dependencies import get_current_user_id
from app.main import create_app
from app.modules.ai.models import AISettings


async def _ai(caller: uuid.UUID) -> dict[str, Any]:
    app = create_app()
    app.dependency_overrides[get_current_user_id] = lambda: str(caller)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/system/data-security")
    assert response.status_code == 200, response.text
    return response.json()["ai"]


async def test_the_panel_lists_the_providers_the_caller_can_use(
    pg_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_key, without_keys = uuid.uuid4(), uuid.uuid4()
    pg_session.add(AISettings(user_id=with_key, gemini_api_key="ciphertext", preferred_model="gemini"))
    await pg_session.flush()

    @asynccontextmanager
    async def shared_session():
        yield pg_session

    monkeypatch.setattr(database, "async_session_factory", shared_session)
    monkeypatch.setattr(get_settings(), "openai_api_key", None)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)

    none = {"enabled": False, "providers": [], "offline_capable": True, "external_calls": False}
    assert await _ai(without_keys) == none
    assert await _ai(with_key) == {**none, "enabled": True, "providers": ["Gemini"], "external_calls": True}

    # A key set for the whole server counts for everyone.
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "server-wide")
    assert (await _ai(without_keys))["providers"] == ["Anthropic"]
