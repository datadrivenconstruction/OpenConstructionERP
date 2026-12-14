"""The global AI switch refuses every AI call and the transparency endpoint reports it."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.modules.ai import ai_client
from app.modules.ai.ai_client import AIDisabledError


@pytest.fixture
def ai_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_enabled", False)


def test_ai_is_on_by_default():
    assert ai_client.ai_enabled() is True
    ai_client.ensure_ai_enabled()


def test_switch_off_refuses_provider_resolution(ai_off):
    assert ai_client.ai_enabled() is False
    with pytest.raises(AIDisabledError):
        ai_client.resolve_provider_and_key(None)


@pytest.mark.asyncio
async def test_switch_off_refuses_the_provider_call(ai_off):
    with pytest.raises(AIDisabledError):
        await ai_client.call_ai("anthropic", "key", "system", "prompt")


def test_disabled_error_is_a_value_error_so_callers_show_it():
    assert issubclass(AIDisabledError, ValueError)
    assert "administrator" in ai_client.AI_DISABLED_MESSAGE


@pytest.mark.asyncio
async def test_switch_off_stops_speech_to_text_before_any_network_call(ai_off):
    from app.modules.phonelog.transcription import transcribe_audio

    result = await transcribe_audio(b"abc", "call.mp3", api_key="k")
    assert result.available is False
    assert "switched off" in (result.error or "")


@pytest.mark.asyncio
async def test_switch_off_stops_protocol_extraction(ai_off):
    from app.modules.phonelog.transcription import extract_protocol

    assert await extract_protocol("Anna: send the drawings", None, None) is None


@pytest.mark.asyncio
async def test_switch_off_leaves_match_ranking_unchanged(ai_off):
    from app.core.match_service.reranker_ai import rerank_top_k

    cands = [object()]
    ranked, cost = await rerank_top_k(cands, object(), ai_settings=object())
    assert ranked is cands
    assert cost == 0.0
