"""Editor AI chat endpoint against a fake provider: translation, error kinds, limits, no key leak."""

from __future__ import annotations

import json
import logging
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.modules.design import ai_chat_api as api

KEY = "sk-or-SECRET-1234567890"
PROMPT = "build a 6x6 m carport on 4 posts"
ENVELOPE = {
    "bridge": "ddc-web-bridge/1",
    "op": "chat",
    "model": "m",
    "max_output_tokens": 2048,
    "temperature": 0.2,
    "messages": [
        {"role": "system", "parts": [{"type": "text", "text": "You draw buildings."}]},
        {"role": "user", "parts": [{"type": "text", "text": PROMPT}]},
        {"role": "assistant", "parts": [{"type": "tool_call", "id": "t0", "name": "get_site", "args": {}}]},
        {
            "role": "tool",
            "parts": [
                {
                    "type": "tool_result",
                    "id": "t0",
                    "content": "site 20x30",
                    "is_error": False,
                    "images": [{"mime": "image/png", "width": 1, "height": 1, "data_b64": "AA=="}],
                }
            ],
        },
    ],
    "tools": [{"name": "add_wall", "description": "Add a wall", "input_schema": {"type": "object"}}],
}


class FakeProvider:
    """Answers every POST with a canned response and records what it was sent."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.response


@pytest.fixture
def provider(monkeypatch):
    real = httpx.AsyncClient
    fake = FakeProvider(httpx.Response(200, json={}))

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return fake


@pytest.fixture
def endpoint(monkeypatch):
    audits: list[dict] = []

    async def allowed(*_a, **_k):
        return None

    async def resolve(*_a, **_k):
        return "openrouter", KEY, "anthropic/claude-sonnet-5.5"

    async def audit(_session, **kw):
        audits.append(kw)

    monkeypatch.setattr(api, "require_project", allowed)
    monkeypatch.setattr("app.modules.design.brief_api.resolve_ai", resolve)
    monkeypatch.setattr("app.core.audit.audit_log", audit)
    api.chat_limiter._requests.clear()

    async def call(body: dict | bytes, *, via_link: bool = False, user_id: uuid.UUID | None = None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()

        class Req:
            headers: dict[str, str] = {}  # noqa: RUF012

            async def stream(self):
                yield raw

        principal = SimpleNamespace(user_id=user_id or uuid.uuid4(), via_link=via_link)
        resp = await api.ai_chat(uuid.uuid4(), Req(), principal, session=None)
        return resp.status_code, json.loads(resp.body)

    call.audits = audits
    return call


def _openai_reply(**message):
    return {
        "choices": [{"message": {"role": "assistant", **message}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }


async def test_chat_with_tool_calls_round_trips(provider, endpoint, caplog):
    provider.response = httpx.Response(
        200,
        json=_openai_reply(
            content=None,
            tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": "add_wall", "arguments": '{"length_m": 6}'}}
            ],
        ),
    )
    with caplog.at_level(logging.DEBUG):
        code, reply = await endpoint(ENVELOPE)
    assert code == 200
    assert reply == {
        "bridge": "ddc-web-bridge/1",
        "text": "",
        "tool_calls": [{"id": "c1", "name": "add_wall", "args": {"length_m": 6}}],
        "usage": {"input_tokens": 120, "output_tokens": 30},
        "finish": "tool_calls",
    }
    sent = json.loads(provider.requests[0].content)
    assert sent["model"] == "anthropic/claude-sonnet-5.5"
    assert sent["temperature"] == 0.2
    assert sent["tools"][0]["function"]["name"] == "add_wall"
    roles = [m["role"] for m in sent["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "user"]  # tool images follow as a user turn
    assert json.loads(sent["messages"][2]["tool_calls"][0]["function"]["arguments"]) == {}
    # the key goes only to the provider; never into the reply, the log or the audit entry
    assert provider.requests[0].headers["authorization"] == f"Bearer {KEY}"
    audit = endpoint.audits[0]
    assert audit["details"]["input_tokens"] == 120
    for text in (json.dumps(reply), caplog.text, json.dumps(audit)):
        assert KEY not in text
        assert PROMPT not in text


@pytest.mark.parametrize(
    ("status", "body", "headers", "kind"),
    [
        (401, {"error": {"message": "bad key"}}, {}, "auth"),
        (403, {"error": {"message": "forbidden"}}, {}, "auth"),
        (429, {"error": {"message": "slow"}}, {"retry-after": "7"}, "rate_limited"),
        (429, {"error": {"message": "slow"}}, {}, "rate_limited"),
        (500, {"error": {"message": "upstream broke"}}, {}, "http"),
        (503, {"error": {"message": "overloaded"}}, {}, "http"),
        (404, {"error": {"message": "No endpoints found"}}, {}, "blocked"),
        (400, {"error": {"message": "maximum context length exceeded"}}, {}, "context_too_long"),
    ],
)
async def test_provider_errors_map_to_editor_kinds(provider, endpoint, caplog, status, body, headers, kind):
    provider.response = httpx.Response(status, json=body, headers=headers)
    with caplog.at_level(logging.DEBUG):
        code, reply = await endpoint(ENVELOPE)
    assert code == 200
    assert reply["error"]["kind"] == kind
    if kind == "rate_limited":
        assert reply["error"].get("retry_after_s") == (7 if headers else None)
    if kind == "http":
        assert reply["error"]["status"] == status
    assert endpoint.audits[0]["details"]["outcome"] == kind
    assert KEY not in caplog.text
    if kind == "blocked":
        assert "anthropic/claude-sonnet-5.5" in reply["error"]["message"]
    assert KEY not in json.dumps(reply)


async def test_network_failure_is_network(monkeypatch, endpoint):
    real = httpx.AsyncClient

    def broken(request):
        raise httpx.ConnectError("down", request=request)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(broken)})
    )
    _code, reply = await endpoint(ENVELOPE)
    assert reply["error"]["kind"] == "network"


async def test_models_lists_the_erp_model_first(monkeypatch, endpoint):
    async def listed(provider, api_key="", **_k):
        assert provider == "openrouter"
        return ["anthropic/claude-haiku-5.5", "anthropic/claude-sonnet-5.5"]

    monkeypatch.setattr("app.modules.ai.ai_client.list_provider_models", listed)
    code, reply = await endpoint({"bridge": "ddc-web-bridge/1", "op": "models"})
    assert code == 200
    assert reply == {
        "bridge": "ddc-web-bridge/1",
        "models": ["anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5"],
    }


async def test_limits_and_refusals(endpoint, monkeypatch):
    code, reply = await endpoint(b"x" * (api.MAX_BODY_BYTES + 1))
    assert code == 413
    with pytest.raises(HTTPException) as exc:
        await endpoint(ENVELOPE, via_link=True)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        await endpoint({"bridge": "other/1", "op": "chat"})

    async def none(*_a, **_k):
        return None

    monkeypatch.setattr("app.modules.design.brief_api.resolve_ai", none)
    _code, reply = await endpoint(ENVELOPE)
    assert reply["error"]["kind"] == "blocked"

    monkeypatch.setattr(api.chat_limiter, "max_requests", 0)
    code, reply = await endpoint(ENVELOPE)
    assert code == 429
    assert reply["error"]["kind"] == "rate_limited"


def test_anthropic_shape():
    system, messages, tools = api.to_anthropic(ENVELOPE)
    assert system == "You draw buildings."
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    result = messages[2]["content"][0]
    assert result["type"] == "tool_result"
    assert result["tool_use_id"] == "t0"
    assert result["content"][1]["type"] == "image"
    assert tools[0]["input_schema"] == {"type": "object"}
    reply = api.from_anthropic(
        {
            "content": [
                {"type": "text", "text": "ok"},
                {"type": "tool_use", "id": "u1", "name": "add_wall", "input": {"h": 3}},
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 5, "output_tokens": 2},
        }
    )
    assert reply["finish"] == "tool_calls"
    assert reply["tool_calls"] == [{"id": "u1", "name": "add_wall", "args": {"h": 3}}]


async def test_a_key_echoed_by_the_provider_is_redacted_everywhere(provider, endpoint, caplog):
    provider.response = httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {KEY}"}})
    with caplog.at_level(logging.DEBUG):
        _code, reply = await endpoint(ENVELOPE)
    assert reply["error"]["kind"] == "auth"
    assert "***" in reply["error"]["message"]
    for text in (json.dumps(reply), caplog.text, json.dumps(endpoint.audits)):
        assert KEY not in text


async def test_timeout_is_network(monkeypatch, endpoint):
    real = httpx.AsyncClient

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(slow)}))
    _code, reply = await endpoint(ENVELOPE)
    assert reply["error"]["kind"] == "network"


async def test_anthropic_settings_take_the_messages_api(provider, endpoint, monkeypatch):
    async def resolve(*_a, **_k):
        return "anthropic", KEY, None

    monkeypatch.setattr("app.modules.design.brief_api.resolve_ai", resolve)
    provider.response = httpx.Response(
        200,
        json={
            "content": [{"type": "tool_use", "id": "u1", "name": "add_wall", "input": {"h": 3}}],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 7, "output_tokens": 3},
        },
    )
    _code, reply = await endpoint(ENVELOPE)
    sent = provider.requests[0]
    assert str(sent.url) == api.ANTHROPIC_URL
    assert sent.headers["x-api-key"] == KEY
    body = json.loads(sent.content)
    assert body["system"] == "You draw buildings."
    assert body["tools"][0]["name"] == "add_wall"
    assert reply["tool_calls"] == [{"id": "u1", "name": "add_wall", "args": {"h": 3}}]
    assert reply["usage"] == {"input_tokens": 7, "output_tokens": 3}


async def test_a_provider_without_tool_calling_says_no_tools(provider, endpoint, monkeypatch):
    async def resolve(*_a, **_k):
        return "no-such-provider", KEY, "x"

    monkeypatch.setattr("app.modules.design.brief_api.resolve_ai", resolve)
    _code, reply = await endpoint(ENVELOPE)
    assert reply["error"]["kind"] == "no_tools"
    assert provider.requests == []


async def test_the_limit_counts_per_person(provider, endpoint, monkeypatch):
    provider.response = httpx.Response(200, json=_openai_reply(content="ok"))
    monkeypatch.setattr(api.chat_limiter, "max_requests", 2)
    me = uuid.uuid4()
    assert (await endpoint(ENVELOPE, user_id=me))[0] == 200
    assert (await endpoint(ENVELOPE, user_id=me))[0] == 200
    code, reply = await endpoint(ENVELOPE, user_id=me)
    assert code == 429
    assert reply["error"] == {"kind": "rate_limited", "message": reply["error"]["message"], "retry_after_s": 60}
    assert (await endpoint(ENVELOPE, user_id=uuid.uuid4()))[0] == 200
