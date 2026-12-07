"""A refused AI key is reported in the user's language, in every locale."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.core.i18n import t
from app.modules.ai import ai_client

_LOCALES = Path(ai_client.__file__).resolve().parents[3] / "locales"
_CODES = sorted(p.stem for p in _LOCALES.glob("*.json"))


async def _refused(monkeypatch: pytest.MonkeyPatch) -> ValueError:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(401, json={"error": {"message": "Incorrect API key provided"}}, request=request)

    async def _boom(*args: object, **kwargs: object) -> None:
        raise httpx.HTTPStatusError("unauth", request=request, response=response)

    monkeypatch.setattr(ai_client, "call_openai", _boom)
    with pytest.raises(ValueError) as caught:
        await ai_client.call_ai(provider="openai", api_key="sk-bad", system="s", prompt="p")
    return caught.value


async def test_a_refused_key_is_shown_in_german(monkeypatch: pytest.MonkeyPatch) -> None:
    exc = await _refused(monkeypatch)
    msg = ai_client.ai_error_message(exc, "de")
    assert msg == t("ai.advisor.key_invalid", "de")
    assert "ungültig" in msg
    assert "invalid or expired" not in msg


async def test_another_provider_error_is_passed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ai_client.ai_error_message(ValueError("AI rate limit exceeded (x)."), "de") == "AI rate limit exceeded (x)."


def test_every_locale_has_the_key() -> None:
    for code in _CODES:
        data = json.loads((_LOCALES / f"{code}.json").read_text(encoding="utf-8"))
        assert data["ai"]["advisor"].get("key_invalid"), code


def test_no_locale_is_an_untranslated_copy_of_english() -> None:
    texts = {
        code: json.loads((_LOCALES / f"{code}.json").read_text(encoding="utf-8"))["ai"]["advisor"]["key_invalid"]
        for code in _CODES
    }
    english = texts["en"]
    copies = [code for code, text in texts.items() if code != "en" and text == english]
    assert not copies, f"still English: {copies}"
    assert len(set(texts.values())) == len(texts), "two locales share one text"
