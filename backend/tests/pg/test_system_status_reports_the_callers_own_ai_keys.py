# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``GET /api/system/status`` lists the AI providers the caller can use."""

from __future__ import annotations

import time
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
from app.modules.ai.configured_providers import key_providers
from app.modules.ai.models import AISettings


async def _ai_status(caller: uuid.UUID) -> dict[str, Any]:
    app = create_app()
    app.dependency_overrides[get_current_user_id] = lambda: str(caller)
    # Keeps the vector store probe, which has its own timeout, out of this test.
    app.state._vector_status_cache = {"data": {"status": "offline", "engine": "lancedb"}, "checked_at": time.time()}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/system/status")
    assert response.status_code == 200, response.text
    return response.json()["ai"]


async def test_the_status_lists_the_providers_the_caller_can_use(
    pg_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_key, without_keys, with_every_key = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    pg_session.add(AISettings(user_id=with_key, anthropic_api_key="ciphertext", preferred_model="claude-sonnet"))
    pg_session.add(AISettings(user_id=with_every_key, **{f"{p}_api_key": "ciphertext" for p in key_providers()}))
    await pg_session.flush()

    @asynccontextmanager
    async def shared_session():
        yield pg_session

    monkeypatch.setattr(database, "async_session_factory", shared_session)
    for provider in key_providers():
        if f"{provider}_api_key" in type(get_settings()).model_fields:
            monkeypatch.setattr(get_settings(), f"{provider}_api_key", None)

    assert await _ai_status(without_keys) == {"providers": [], "configured": False}
    assert await _ai_status(with_key) == {
        "providers": [{"name": "Anthropic", "configured": True}],
        "configured": True,
    }
    everything = await _ai_status(with_every_key)
    assert [entry["name"] for entry in everything["providers"]] == list(key_providers().values())
