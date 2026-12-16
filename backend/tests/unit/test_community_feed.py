"""Server-side proxy of the public community feed used by the in-app drawer."""

from __future__ import annotations

import httpx
import pytest

from app.core import community_feed as cf

FEED = {
    "generated": "2026-12-16T17:24:53Z",
    "items": [
        {
            "id": "OpenConstructionERP#700",
            "product": "erp",
            "type": "idea",
            "status": "new",
            "title": "Export BOQ to GAEB X84",
            "excerpt": "Please add X84.",
            "url": "https://github.com/datadrivenconstruction/OpenConstructionERP/issues/700",
            "votes": 7,
            "comments": 2,
            "number": 700,
            "module": "BOQ",
            "author": {"login": "someone", "avatar": "https://avatars.example/x.png"},
            "release": None,
        },
        {"id": "OpenConstructionDesign#3", "product": "design", "type": "idea", "status": "new", "title": "Not ERP"},
        {
            "id": "OpenConstructionERP#701",
            "product": "erp",
            "type": "weird",
            "status": "bogus",
            "title": "Odd row",
            "url": "javascript:alert(1)",
            "votes": -3,
            "comments": True,
            "release": {"version": "20.6.0", "url": "https://openconstructionerp.com/news/v20-6-0"},
        },
        {"id": "OpenConstructionERP#702", "product": "erp", "title": ""},
        "garbage",
    ],
}


TOPICS = {
    "topics": [
        {
            "key": "OpenConstructionERP-i700",
            "url": "https://github.com/datadrivenconstruction/OpenConstructionERP/issues/700",
            "votes": 11,
        },
        "junk",
    ]
}


async def test_topics_failure_keeps_feed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if str(request.url) == cf.TOPICS_URL else httpx.Response(200, json=FEED)

    async with _client(handler) as client:
        res = await cf.get_feed(client=client, now=0.0)
    assert res["state"] == "ok"
    assert res["items"][0]["votes"] == 7
    assert res["items"][0]["key"] is None


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> None:
    cf.clear_cache()
    monkeypatch.delenv(cf.DISABLE_ENV, raising=False)
    monkeypatch.setattr(cf, "read_branding", lambda: {"show_community_links": True})


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_normalise_keeps_erp_and_drops_unsafe_fields() -> None:
    items = cf.normalise_feed(FEED)
    assert [i["id"] for i in items] == ["OpenConstructionERP#700", "OpenConstructionERP#701"]
    first, odd = items
    assert first["votes"] == 7
    assert first["comments"] == 2
    assert "author" not in first
    assert odd["type"] == "other"
    assert odd["status"] == "new"
    assert odd["url"] is None
    assert odd["votes"] == 0
    assert odd["comments"] == 0
    assert odd["release_version"] == "20.6.0"


def test_normalise_tolerates_non_dict() -> None:
    assert cf.normalise_feed(None) == []
    assert cf.normalise_feed({"items": "x"}) == []


async def test_fetch_ok_then_cached() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if str(request.url) == cf.TOPICS_URL:
            return httpx.Response(200, json=TOPICS)
        assert str(request.url) == cf.FEED_URL
        return httpx.Response(200, json=FEED)

    async with _client(handler) as client:
        first = await cf.get_feed(client=client, now=1000.0)
        second = await cf.get_feed(client=client, now=1000.0 + cf.CACHE_TTL_S - 1)
    assert first["state"] == "ok"
    assert first["generated"] == "2026-12-16T17:24:53Z"
    assert first["vote_in_app"] is False
    assert len(first["items"]) == 2
    assert first["items"][0]["key"] == "OpenConstructionERP-i700"
    assert first["items"][0]["votes"] == 11
    assert first["items"][1]["key"] is None
    assert second is first
    assert calls == 2


async def test_offline_without_cache_degrades() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network", request=request)

    async with _client(handler) as client:
        res = await cf.get_feed(client=client, now=0.0)
    assert res["state"] == "offline"
    assert res["items"] == []


async def test_failure_after_expiry_serves_stale() -> None:
    ok = True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=FEED) if ok else httpx.Response(503)

    async with _client(handler) as client:
        await cf.get_feed(client=client, now=0.0)
        ok = False
        res = await cf.get_feed(client=client, now=cf.CACHE_TTL_S + 1.0)
    assert res["state"] == "stale"
    assert len(res["items"]) == 2


async def test_bad_json_is_offline() -> None:
    async with _client(lambda r: httpx.Response(200, text="<html>")) as client:
        res = await cf.get_feed(client=client, now=0.0)
    assert res["state"] == "offline"


async def test_env_switch_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(cf.DISABLE_ENV, "yes")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call out")

    async with _client(handler) as client:
        res = await cf.get_feed(client=client)
    assert res["state"] == "disabled"


async def test_branding_toggle_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cf, "read_branding", lambda: {"show_community_links": False})

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call out")

    async with _client(handler) as client:
        res = await cf.get_feed(client=client)
    assert res["state"] == "disabled"
