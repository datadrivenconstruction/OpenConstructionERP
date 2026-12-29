# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which AI providers have a key: on the server, for one user, or for anybody.

The list is not written out here. A provider counts as soon as the settings model
can store a key for it, and its name comes from the provider list of the AI module.
Answers are names and yes/no only, never a key.
"""

from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai.ai_client import _ENV_KEY_NAMES, _key_from_env_and_config
from app.modules.ai.models import VLLM_API_KEY_META, AISettings
from app.modules.ai.repository import AISettingsRepository

_KEY_SUFFIX = "_api_key"

# Shorter than in the provider list, and first in every answer: what the status has always shown.
_SHORT_NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "gemini": "Gemini"}


@lru_cache(maxsize=1)
def key_providers() -> dict[str, str]:
    """Provider id to display name, for every provider a key can be stored for."""
    from app.modules.ai.router import _AI_PROVIDERS

    names = {entry["id"]: entry["display_name"] for entry in _AI_PROVIDERS} | _SHORT_NAMES
    stored = [
        name.removesuffix(_KEY_SUFFIX) for name in AISettings.__table__.columns.keys() if name.endswith(_KEY_SUFFIX)
    ]
    # The one key without a column of its own.
    stored.append(VLLM_API_KEY_META.removesuffix(_KEY_SUFFIX))
    ordered = [*(p for p in _SHORT_NAMES if p in stored), *(p for p in stored if p not in _SHORT_NAMES)]
    return {provider: names.get(provider, provider) for provider in ordered}


def _with_key(source: Any) -> list[str]:
    return [provider for provider in key_providers() if getattr(source, f"{provider}{_KEY_SUFFIX}", None)]


def server_providers(settings: Any) -> list[str]:
    """Providers whose key the operator set for the whole server, as far as AI requests use such a key."""
    used = {provider for provider, _names in _ENV_KEY_NAMES}
    return [key_providers()[provider] for provider in _with_key(settings) if provider in used]


async def own_providers(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """Providers this user saved a key for."""
    row = await AISettingsRepository(session).get_by_user_id(user_id)
    return [] if row is None else [key_providers()[provider] for provider in _with_key(row)]


def server_has_key(settings: Any) -> bool:
    """Whether the server itself has any key, the command line config file included."""
    return bool(server_providers(settings)) or _key_from_env_and_config(None) is not None


async def anybody_has_key(session: AsyncSession) -> bool:
    """Whether any user saved any key. Says neither whose nor for which provider."""
    columns = [column for column in AISettings.__table__.columns if column.name.endswith(_KEY_SUFFIX)]
    in_metadata = AISettings.metadata_[VLLM_API_KEY_META].as_string()
    found = select(AISettings.id).where(or_(in_metadata != "", *(column != "" for column in columns))).exists()
    return bool(await session.scalar(select(found)))
