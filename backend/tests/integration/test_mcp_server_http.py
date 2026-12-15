# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""MCP over HTTP against the full app: initialize -> tools/list -> tools/call.

A owns a project with a bill of quantities; B is an editor with nothing in
common with A; V is a viewer. Checked here: the handshake, that the tool list
answers fast, that an agent sees only its user's projects, that another
user's bill reads as not found, that a draft leaves the bill untouched until a
person accepts it, and that an API key works as a bearer.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()

    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.mcp_server import models as _mcp_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _user(client: AsyncClient, *, tag: str, role: str) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tag}-{uuid.uuid4().hex[:8]}@mcp-http.io"
    password = f"McpHttp{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": f"User {tag}"}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(is_active=True, role=role))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _rpc(client: AsyncClient, headers: dict[str, str], method: str, params: dict | None = None) -> dict:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": method}
    if params is not None:
        body["params"] = params
    resp = await client.post("/mcp", json=body, headers={**MCP_HEADERS, **headers})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _call(client: AsyncClient, headers: dict[str, str], name: str, arguments: dict) -> dict:
    return (await _rpc(client, headers, "tools/call", {"name": name, "arguments": arguments}))["result"]


@pytest_asyncio.fixture(scope="module")
async def world(http_client):
    a = await _user(http_client, tag="a", role="editor")
    b = await _user(http_client, tag="b", role="editor")
    v = await _user(http_client, tag="v", role="viewer")
    proj = await http_client.post(
        "/api/v1/projects/", json={"name": f"MCP Tower {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=a
    )
    assert proj.status_code == 201, proj.text
    pid = proj.json()["id"]
    boq = await http_client.post("/api/v1/boq/boqs/", json={"project_id": pid, "name": "Base estimate"}, headers=a)
    assert boq.status_code in (200, 201), boq.text
    bid = boq.json()["id"]
    pos = await http_client.post(
        f"/api/v1/boq/boqs/{bid}/positions/",
        json={
            "boq_id": bid,
            "ordinal": "01.001",
            "description": "Concrete wall C30/37",
            "unit": "m3",
            "quantity": 12.5,
            "unit_rate": "185.00",
        },
        headers=a,
    )
    assert pos.status_code in (200, 201), pos.text
    return {"a": a, "b": b, "v": v, "project_id": pid, "boq_id": bid}


async def test_no_credential_is_refused_with_a_json_rpc_error(http_client) -> None:
    resp = await http_client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=MCP_HEADERS)
    assert resp.status_code == 401
    assert "WWW-Authenticate" in resp.headers
    assert resp.json()["error"]["message"]


async def test_handshake_list_and_call(http_client, world) -> None:
    a = world["a"]
    init = await _rpc(
        http_client,
        a,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test-client", "version": "1"}},
    )
    assert init["result"]["serverInfo"]["name"] == "OpenConstructionERP"
    assert init["result"]["capabilities"]["tools"] is not None
    assert "list_projects" in init["result"]["instructions"]

    started = time.perf_counter()
    listed = await _rpc(http_client, a, "tools/list")
    elapsed = time.perf_counter() - started
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"list_projects", "get_boq_positions", "search_cost_database", "suggest_boq_position"} <= names
    assert elapsed < 2.0, f"tools/list took {elapsed:.2f}s"
    for tool in listed["result"]["tools"]:
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["annotations"]["destructiveHint"] is False

    result = await _call(http_client, a, "list_projects", {"query": "MCP Tower"})
    assert result.get("isError") is not True, result
    ids = {p["id"] for p in result["structuredContent"]["items"]}
    assert world["project_id"] in ids


async def test_a_viewer_is_not_offered_the_draft_tools(http_client, world) -> None:
    listed = await _rpc(http_client, world["v"], "tools/list")
    names = {t["name"] for t in listed["result"]["tools"]}
    assert "list_projects" in names
    assert not names & {"suggest_boq_position", "draft_rfi", "draft_note"}


async def test_another_users_bill_reads_as_not_found(http_client, world) -> None:
    b = world["b"]
    own = await _call(http_client, b, "list_projects", {})
    assert world["project_id"] not in {p["id"] for p in own["structuredContent"]["items"]}
    stolen = await _call(http_client, b, "get_boq_positions", {"boq_id": world["boq_id"]})
    assert stolen["isError"] is True
    assert "Concrete" not in str(stolen)
    draft = await _call(
        http_client,
        b,
        "suggest_boq_position",
        {"boq_id": world["boq_id"], "ordinal": "9", "description": "x", "unit": "m", "quantity": 1, "confidence": 0.5},
    )
    assert draft["isError"] is True


async def test_a_draft_waits_for_a_person(http_client, world) -> None:
    a, bid, pid = world["a"], world["boq_id"], world["project_id"]
    before = await _call(http_client, a, "get_boq_positions", {"boq_id": bid})
    assert before["structuredContent"]["total"] == 1
    assert before["structuredContent"]["boq"]["currency"] == "EUR"

    made = await _call(
        http_client,
        a,
        "suggest_boq_position",
        {
            "boq_id": bid,
            "ordinal": "01.002",
            "description": "Formwork to walls",
            "unit": "m2",
            "quantity": 96,
            "unit_rate": 42.5,
            "confidence": 0.7,
            "rationale": "Wall area from 12.5 m3 at 0.25 m thickness",
        },
    )
    assert made.get("isError") is not True, made
    draft_id = made["structuredContent"]["draft"]["id"]

    still = await _call(http_client, a, "get_boq_positions", {"boq_id": bid})
    assert still["structuredContent"]["total"] == 1

    listed = await http_client.get(f"/api/v1/mcp-server/drafts?project_id={pid}&status=pending", headers=a)
    assert listed.status_code == 200, listed.text
    assert draft_id in {d["id"] for d in listed.json()["items"]}

    other = await http_client.post(f"/api/v1/mcp-server/drafts/{draft_id}/accept", headers=world["b"])
    assert other.status_code == 404

    accepted = await http_client.post(f"/api/v1/mcp-server/drafts/{draft_id}/accept", headers=a)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["result_id"]

    after = await _call(http_client, a, "get_boq_positions", {"boq_id": bid, "query": "Formwork"})
    item = after["structuredContent"]["items"][0]
    assert item["source"] == "ai_match"

    again = await http_client.post(f"/api/v1/mcp-server/drafts/{draft_id}/reject", headers=a)
    assert again.status_code == 422


async def test_an_api_key_works_as_a_bearer(http_client, world) -> None:
    created = await http_client.post("/api/v1/users/me/api-keys/", json={"name": "mcp"}, headers=world["a"])
    assert created.status_code in (200, 201), created.text
    key = created.json()["key"]
    result = await _call(http_client, {"Authorization": f"Bearer {key}"}, "list_projects", {})
    assert world["project_id"] in {p["id"] for p in result["structuredContent"]["items"]}


async def test_resources_and_prompts(http_client, world) -> None:
    a = world["a"]
    res = await _rpc(http_client, a, "resources/read", {"uri": "oce://docs/data-model"})
    assert "BOQ" in res["result"]["contents"][0]["text"]
    prompt = await _rpc(
        http_client, a, "prompts/get", {"name": "check_estimate_against_cost_database", "arguments": {"boq_id": "B1"}}
    )
    assert "B1" in prompt["result"]["messages"][0]["content"]["text"]


async def test_server_card_is_public(http_client) -> None:
    card = await http_client.get("/.well-known/mcp.json")
    assert card.status_code == 200
    body = card.json()
    assert body["endpoint"].endswith("/mcp")
    assert any(t["name"] == "get_boq_positions" for t in body["tools"])
