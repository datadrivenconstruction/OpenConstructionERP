"""Editor AI chat through the booted app: real route, real project rights, real audit row, fake provider."""

from __future__ import annotations

import json
import logging
import uuid

import httpx
import pytest

from .conftest import LINK, make_project, make_user

pytestmark = pytest.mark.asyncio
BASE = "/api/v1/design"
KEY = "sk-or-v1-SECRET-chat-0123456789"
PROMPT = "build a 6x6 m carport on 4 posts next to the house"
ENVELOPE = {
    "bridge": "ddc-web-bridge/1",
    "op": "chat",
    "model": "m",
    "max_output_tokens": 1024,
    "temperature": None,
    "messages": [{"role": "user", "parts": [{"type": "text", "text": PROMPT}]}],
    "tools": [{"name": "add_wall", "description": "Add a wall", "input_schema": {"type": "object"}}],
}
REPLY = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "add_wall", "arguments": '{"length_m": 6}'}}
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {"prompt_tokens": 50, "completion_tokens": 9},
}


async def _with_key(user_id: uuid.UUID) -> None:
    from app.core.crypto import encrypt_secret
    from app.database import async_session_factory
    from app.modules.ai.models import AISettings

    async with async_session_factory() as s:
        s.add(AISettings(user_id=user_id, preferred_model="openrouter", openrouter_api_key=encrypt_secret(KEY)))
        await s.commit()


@pytest.fixture
def provider(monkeypatch):
    """Every outgoing provider call lands here; the app's own test client is created earlier and unaffected."""
    from app.modules.design import ai_chat_api

    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=REPLY)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)})
    )
    ai_chat_api.chat_limiter._requests.clear()
    return seen


async def test_chat_runs_with_the_erp_key_and_audits_without_prompt_or_key(client, provider, caplog):
    from sqlalchemy import select

    from app.core.audit import AuditEntry
    from app.database import async_session_factory

    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    with caplog.at_level(logging.DEBUG):
        r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=ENVELOPE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tool_calls"] == [{"id": "c1", "name": "add_wall", "args": {"length_m": 6}}]
    assert body["finish"] == "tool_calls"
    assert provider[0].headers["authorization"] == f"Bearer {KEY}"
    async with async_session_factory() as s:
        rows = (
            (
                await s.execute(
                    select(AuditEntry).where(AuditEntry.action == "ai_chat", AuditEntry.entity_id == str(pid))
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1
    details = rows[0].details
    assert details["input_tokens"] == 50
    assert details["output_tokens"] == 9
    assert details["outcome"] == "ok"
    assert "duration_ms" in details
    assert details["model"]
    for text in (r.text, json.dumps(details), caplog.text):
        assert KEY not in text
        assert PROMPT not in text


async def test_no_key_saved_answers_blocked(client, provider):
    uid, h = await make_user(client)
    pid = await make_project(uid)
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=ENVELOPE)
    assert r.status_code == 200
    assert r.json()["error"]["kind"] == "blocked"
    assert provider == []


async def test_other_peoples_projects_and_link_tokens_are_refused(client, provider):
    owner, _ = await make_user(client)
    pid = await make_project(owner)
    stranger, hs = await make_user(client)
    await _with_key(stranger)
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=hs, json=ENVELOPE)
    assert r.status_code in (403, 404)

    _uid, h = await make_user(client)
    mine = await make_project(_uid)
    code = await client.post(
        f"{BASE}/link/code", json={"project_id": str(mine), "action": "new"}, headers={**h, **LINK}
    )
    tok = (
        await client.post(
            f"{BASE}/link/exchange", json={"code": code.json()["code"], "client": {"name": "t"}}, headers=LINK
        )
    ).json()["token"]
    r = await client.post(f"{BASE}/projects/{mine}/ai/chat", headers={"Authorization": f"Bearer {tok}"}, json=ENVELOPE)
    assert r.status_code == 403
    assert (await client.post(f"{BASE}/projects/{mine}/ai/chat", json=ENVELOPE)).status_code in (401, 403)
    assert provider == []


async def test_body_over_2_mb_is_refused_before_the_provider(client, provider):
    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    big = {**ENVELOPE, "messages": [{"role": "user", "parts": [{"type": "text", "text": "x" * (2 * 1024 * 1024)}]}]}
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=big)
    assert r.status_code == 413
    assert r.json()["error"] == {"kind": "http", "message": "request over 2 MB", "status": 413}

    async def chunks():
        # No Content-Length: the stream itself must be capped.
        for _ in range(3):
            yield b"x" * (1024 * 1024)

    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, content=chunks())
    assert r.status_code == 413
    assert provider == []


async def test_rate_limit_is_per_person(client, provider):
    from app.modules.design import ai_chat_api

    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    for _ in range(ai_chat_api.chat_limiter.max_requests):
        assert (await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=ENVELOPE)).status_code == 200
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=ENVELOPE)
    assert r.status_code == 429
    assert r.headers["retry-after"] == "60"
    assert r.json()["error"]["kind"] == "rate_limited"

    other, h2 = await make_user(client)
    pid2 = await make_project(other)
    await _with_key(other)
    assert (await client.post(f"{BASE}/projects/{pid2}/ai/chat", headers=h2, json=ENVELOPE)).status_code == 200


async def test_malformed_envelopes_are_422(client, provider):
    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    for body in (b"{not json", json.dumps({"bridge": "ddc-web-bridge/1", "op": "delete"}).encode()):
        r = await client.post(
            f"{BASE}/projects/{pid}/ai/chat", headers={**h, "content-type": "application/json"}, content=body
        )
        assert r.status_code == 422
    assert provider == []


async def test_an_invalid_token_limit_is_422_not_500(client, provider):
    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    for bad in ("lots", 0, -5, 1.5, True, {"n": 1}):
        r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json={**ENVELOPE, "max_output_tokens": bad})
        assert r.status_code == 422, bad
        assert "max_output_tokens" in r.text
    assert provider == []
    big = {**ENVELOPE, "max_output_tokens": 10**9}
    assert (await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=big)).status_code == 200
    assert json.loads(provider[-1].content)["max_tokens"] == 32_000
