"""Settings > AI: the default model, the provider's model list, the connection test and its stored status."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core.crypto import encrypt_secret
from app.modules.ai import ai_client
from app.modules.ai import router as ai_router
from app.modules.ai.models import AISettings

KEY = "sk-or-v1-SECRET-settings-42"


class _Repo:
    def __init__(self, row: AISettings | None, *, broken: bool = False) -> None:
        self.row = row
        self.broken = broken
        self.updates: list[dict[str, Any]] = []

    async def get_by_user_id(self, _uid: uuid.UUID) -> AISettings | None:
        return self.row

    async def update_fields(self, _id: Any, **fields: Any) -> None:
        if self.broken:
            raise RuntimeError("db down")
        self.updates.append(fields)


class _Service:
    def __init__(self, repo: _Repo) -> None:
        self.settings_repo = repo


def _row(**meta: Any) -> AISettings:
    return AISettings(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        preferred_model="openrouter",
        openrouter_api_key=encrypt_secret(KEY),
        metadata_=dict(meta),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _status_error(code: int, text: str) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return httpx.HTTPStatusError(text, request=request, response=httpx.Response(code, text=text, request=request))


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    ai_client._MODELS_CACHE.clear()


# ── The default ─────────────────────────────────────────────────────────────


def test_one_default_model_for_openrouter() -> None:
    assert ai_client.OPENROUTER_MODEL == "anthropic/claude-sonnet-5.5"
    assert ai_client.default_model_for("openrouter") == ai_client.OPENROUTER_MODEL


# ── Model errors ────────────────────────────────────────────────────────────


async def test_a_plain_404_from_a_hosted_provider_names_the_model_not_the_key() -> None:
    calls: list[str] = []

    def make(model: str):
        async def go():
            calls.append(model)
            raise _status_error(404, "Not Found")

        return go

    with pytest.raises(ValueError, match="is not available at openrouter") as exc:
        await ai_client._call_with_model_recovery("openrouter", make, "anthropic/claude-sonnet-4")
    assert "anthropic/claude-sonnet-4" in str(exc.value)
    assert "key" not in str(exc.value).lower()
    assert len(calls) > 1  # the fallbacks were tried


async def test_without_recovery_only_the_saved_model_is_tried() -> None:
    calls: list[str] = []

    def make(model: str):
        async def go():
            calls.append(model)
            raise _status_error(404, '{"error":{"message":"No endpoints found for x"}}')

        return go

    with pytest.raises(ValueError, match="is not available"):
        await ai_client._call_with_model_recovery("openrouter", make, "anthropic/old", recover=False)
    assert calls == ["anthropic/old"]


# ── Connection test ─────────────────────────────────────────────────────────


async def test_the_connection_test_uses_the_saved_model_shows_the_reply_and_stores_the_status(monkeypatch) -> None:
    row = _row(model_overrides={"openrouter": "anthropic/claude-haiku-5.5"})
    repo = _Repo(row)
    seen: dict[str, Any] = {}

    async def fake_call_ai(**kw: Any) -> tuple[str, int]:
        seen.update(kw)
        return "  OK  ", 3

    monkeypatch.setattr(ai_router, "call_ai", fake_call_ai)
    result = await ai_router.test_ai_connection({"provider": "openrouter"}, str(row.user_id), _Service(repo))  # type: ignore[arg-type]
    assert result["success"] is True
    assert result["reply"] == "OK"
    assert result["model"] == "anthropic/claude-haiku-5.5"
    assert seen["model"] == "anthropic/claude-haiku-5.5"
    assert seen["recover"] is False
    assert seen["api_key"] == KEY
    last = repo.updates[0]["metadata_"]["last_test"]
    assert last["ok"] is True
    assert last["provider"] == "openrouter"
    assert last["model"] == "anthropic/claude-haiku-5.5"
    assert KEY not in str(result)


async def test_a_failing_test_reports_the_provider_reason_and_stores_failure(monkeypatch) -> None:
    repo = _Repo(_row())

    async def fake_call_ai(**_kw: Any) -> tuple[str, int]:
        raise ValueError('Model "anthropic/claude-sonnet-5.5" is not available at openrouter')

    monkeypatch.setattr(ai_router, "call_ai", fake_call_ai)
    result = await ai_router.test_ai_connection({"provider": "openrouter"}, str(uuid.uuid4()), _Service(repo))  # type: ignore[arg-type]
    assert result["success"] is False
    assert "is not available at openrouter" in result["message"]
    assert repo.updates[0]["metadata_"]["last_test"]["ok"] is False


async def test_a_status_that_cannot_be_stored_does_not_fail_a_working_connection(monkeypatch) -> None:
    async def fake_call_ai(**_kw: Any) -> tuple[str, int]:
        return "OK", 1

    monkeypatch.setattr(ai_router, "call_ai", fake_call_ai)
    result = await ai_router.test_ai_connection(
        {"provider": "openrouter"},
        str(uuid.uuid4()),
        _Service(_Repo(_row(), broken=True)),  # type: ignore[arg-type]
    )
    assert result["success"] is True


async def test_no_key_saved_says_so() -> None:
    result = await ai_router.test_ai_connection({"provider": "openrouter"}, str(uuid.uuid4()), _Service(_Repo(None)))  # type: ignore[arg-type]
    assert result["success"] is False
    assert "No API key configured" in result["message"]


# ── Model list ──────────────────────────────────────────────────────────────


def _catalogue(monkeypatch, status: int = 200) -> list[httpx.Request]:
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": "no"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "anthropic/claude-sonnet-5.5"},
                    {"id": "anthropic/claude-sonnet-5.5:batch"},
                    {"id": "openai/gpt-5"},
                    {"name": "no id"},
                ]
            },
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)})
    )
    return seen


async def test_openrouter_list_is_public_cached_and_drops_batch_variants(monkeypatch) -> None:
    seen = _catalogue(monkeypatch)
    ids = await ai_client.list_provider_models("openrouter", KEY)
    assert ids == ["anthropic/claude-sonnet-5.5", "openai/gpt-5"]
    assert str(seen[0].url) == ai_client.OPENROUTER_MODELS_URL
    assert "authorization" not in seen[0].headers  # the public list needs no key
    assert await ai_client.list_provider_models("openrouter", KEY) == ids
    assert len(seen) == 1


async def test_anthropic_list_sends_the_key_to_anthropic_only(monkeypatch) -> None:
    seen = _catalogue(monkeypatch)
    await ai_client.list_provider_models("anthropic", KEY)
    assert str(seen[0].url) == ai_client.ANTHROPIC_MODELS_URL
    assert seen[0].headers["x-api-key"] == KEY


async def test_self_hosted_has_no_list() -> None:
    assert await ai_client.list_provider_models("ollama") == []


async def test_models_endpoint(monkeypatch) -> None:
    from fastapi import HTTPException

    seen = _catalogue(monkeypatch)
    out = await ai_router.list_ai_models("openrouter", str(uuid.uuid4()), _Service(_Repo(None)))  # type: ignore[arg-type]
    assert out["models"] == ["anthropic/claude-sonnet-5.5", "openai/gpt-5"]
    assert out["default"] == ai_client.OPENROUTER_MODEL

    # A keyed provider without a saved key: no call, no list.
    out = await ai_router.list_ai_models("anthropic", str(uuid.uuid4()), _Service(_Repo(None)))  # type: ignore[arg-type]
    assert out["models"] == []
    assert len(seen) == 1

    with pytest.raises(HTTPException) as exc:
        await ai_router.list_ai_models("nope", str(uuid.uuid4()), _Service(_Repo(None)))  # type: ignore[arg-type]
    assert exc.value.status_code == 400


async def test_models_endpoint_survives_a_provider_failure(monkeypatch, caplog) -> None:
    _catalogue(monkeypatch, status=503)
    out = await ai_router.list_ai_models("openrouter", str(uuid.uuid4()), _Service(_Repo(_row())))  # type: ignore[arg-type]
    assert out["models"] == []
    assert KEY not in caplog.text


# ── Stored status after saving ─────────────────────────────────────────────


async def _save(row: AISettings, **payload: Any) -> dict[str, Any]:
    from app.modules.ai.schemas import AISettingsUpdate
    from app.modules.ai.service import AIService

    repo = _Repo(row)
    service = AIService.__new__(AIService)
    service.settings_repo = repo  # type: ignore[assignment]
    await service.update_ai_settings(str(row.user_id), AISettingsUpdate(**payload))
    return repo.updates[0] if repo.updates else {}


LAST = {"provider": "openrouter", "model": "m", "ok": True, "at": "2026-12-04T00:00:00+00:00"}


async def test_a_new_key_drops_the_old_test_outcome() -> None:
    fields = await _save(_row(last_test=LAST), openrouter_api_key="sk-or-v1-new-0123456789")
    assert "last_test" not in fields["metadata_"]


async def test_a_new_model_drops_the_old_test_outcome() -> None:
    fields = await _save(_row(last_test=LAST), model_overrides={"openrouter": "anthropic/claude-haiku-5.5"})
    assert "last_test" not in fields["metadata_"]


async def test_saving_the_same_model_keeps_the_test_outcome() -> None:
    row = _row(last_test=LAST, model_overrides={"openrouter": "anthropic/claude-haiku-5.5"})
    fields = await _save(row, model_overrides={"openrouter": "anthropic/claude-haiku-5.5"})
    assert fields.get("metadata_", row.metadata_)["last_test"] == LAST
