# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A provider added to the AI module is reported as configured without a second list to update."""

from __future__ import annotations

from types import SimpleNamespace

from app.config import Settings
from app.modules.ai.ai_client import _ENV_KEY_NAMES
from app.modules.ai.configured_providers import key_providers, server_providers
from app.modules.ai.router import _AI_PROVIDERS
from app.modules.ai.schemas import AISettingsUpdate

# Runs on the user's own machine and takes no key.
_KEYLESS = {"ollama"}


def test_every_provider_on_offer_is_known_by_name() -> None:
    offered = {entry["id"] for entry in _AI_PROVIDERS} - _KEYLESS
    assert set(key_providers()) == offered
    # A provider without a name of its own would be shown by its id.
    assert [provider for provider, name in key_providers().items() if name == provider] == []


def test_every_key_a_user_can_save_is_known() -> None:
    accepted = {name.removesuffix("_api_key") for name in AISettingsUpdate.model_fields if name.endswith("_api_key")}
    assert set(key_providers()) == accepted


def test_every_key_the_server_can_use_is_reported() -> None:
    usable = [provider for provider, _names in _ENV_KEY_NAMES]
    assert {f"{provider}_api_key" for provider in usable} <= set(Settings.model_fields)
    for provider in usable:
        assert server_providers(SimpleNamespace(**{f"{provider}_api_key": "x"})) == [key_providers()[provider]]
    # AI requests do not read a server key for this one, so it is not reported as working.
    assert "cohere" not in usable
    assert server_providers(SimpleNamespace(cohere_api_key="x")) == []


def test_the_names_and_the_order_shown_so_far_stay() -> None:
    assert list(key_providers().values())[:3] == ["OpenAI", "Anthropic", "Gemini"]
