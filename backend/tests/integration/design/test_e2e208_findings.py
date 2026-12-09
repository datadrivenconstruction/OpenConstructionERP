"""Pre-release E2E findings: a refused AI key, the BOQ link to the model, empty-project reads."""

from __future__ import annotations

import uuid

import httpx
import pytest

from .conftest import make_project, make_user
from .ddcrev import example_rows, package
from .test_design_ai_chat_http import BASE, ENVELOPE, _with_key
from .test_design_revisions import DOOR, WALL, _linked_project, _upload  # noqa: F401

pytestmark = pytest.mark.asyncio

DE = {"Accept-Language": "de"}


@pytest.fixture
def refused(monkeypatch):
    """Every outgoing provider call answers 401, as a provider does for a revoked key."""
    from app.modules.design import ai_chat_api

    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)})
    )
    ai_chat_api.chat_limiter._requests.clear()


async def test_brief_extract_with_a_refused_key_is_a_localized_400_not_a_500(client, refused):
    from app.core.i18n import t

    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    r = await client.post(
        f"{BASE}/projects/{pid}/brief/extract",
        headers={**h, **DE},
        json={"text": "Wohnhaus mit 5 Geschossen in Berlin", "use_ai": True},
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == t("ai.advisor.key_invalid", "de")
    assert r.json()["detail"] != t("ai.advisor.key_invalid", "en")


async def test_chat_key_refusal_message_follows_the_locale(client, refused):
    from app.core.validation.messages import translate

    uid, h = await make_user(client)
    pid = await make_project(uid)
    await _with_key(uid)
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers={**h, **DE}, json=ENVELOPE)
    err = r.json()["error"]
    assert err["kind"] == "auth"
    assert err["message"] == translate("design_ai_chat.key_refused", locale="de")
    assert err["message"] != translate("design_ai_chat.key_refused", locale="en")
    r = await client.post(f"{BASE}/projects/{pid}/ai/chat", headers=h, json=ENVELOPE)
    assert r.json()["error"]["message"] == translate("design_ai_chat.key_refused", locale="en")


async def test_estimate_lines_from_rules_carry_the_link_to_the_model(client):
    from app.database import async_session_factory
    from app.modules.boq.models import Position

    uid, h, pid, tok = await _linked_project(client)
    est = f"{BASE}/projects/{pid}/estimate"
    d1, _ = package(pid, example_rows())
    rev = (await _upload(client, pid, tok, d1)).json()
    assert (await client.post(f"{BASE}/revisions/{rev['revision_id']}/accept", headers=h)).status_code == 200
    assert (await client.post(f"{est}/rules/starter", json={"country": "DE"}, headers=h)).status_code == 201
    assert (await client.post(f"{est}/run", headers=h)).status_code == 200
    wall = next(p for p in (await client.get(est, headers=h)).json()["positions"] if p["rule"] == "wall_ext")
    async with async_session_factory() as s:
        pos = await s.get(Position, uuid.UUID(wall["position_id"]))
        prov = pos.metadata_["provenance"]
    assert prov["source"] == "design"
    assert prov["element_ids"] == [WALL]
    assert prov["bim_model_id"]
