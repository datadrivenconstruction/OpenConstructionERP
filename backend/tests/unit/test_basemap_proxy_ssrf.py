"""The basemap proxy only ever talks to the operator-configured tile hosts."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.modules.geo_hub import router


class _S:
    basemap_upstream = ""
    globe_street_tiles_url = ""
    globe_street_tiles_attribution = ""
    globe_street_tiles_max_zoom = 18


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(router, "get_settings", lambda: _S)
    router.reset_basemap_state()
    yield
    router.reset_basemap_state()


def _client(monkeypatch: pytest.MonkeyPatch, handler) -> list[str]:
    seen: list[str] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return handler(req)

    client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped), follow_redirects=True)

    async def get_client() -> httpx.AsyncClient:
        return client

    monkeypatch.setattr(router, "_get_tile_client", get_client)
    return seen


def test_redirect_to_another_host_is_not_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "tiles.openfreemap.org":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})
        return httpx.Response(200, content=b"secret")

    seen = _client(monkeypatch, handler)
    body = asyncio.run(router._fetch_upstream("https://tiles.openfreemap.org/natural_earth/ne2sr/0/0/0.png"))
    assert body is None
    assert all("169.254" not in u for u in seen)


def test_same_host_redirect_is_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/a":
            return httpx.Response(302, headers={"Location": "/b"})
        return httpx.Response(200, content=b"ok")

    _client(monkeypatch, handler)
    assert asyncio.run(router._fetch_upstream("https://tiles.openfreemap.org/a")) == b"ok"


def test_unlisted_host_is_never_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _client(monkeypatch, lambda r: httpx.Response(200, content=b"x"))
    assert asyncio.run(router._fetch_upstream("http://127.0.0.1:8080/admin")) is None
    assert seen == []


def test_planet_template_on_a_lookalike_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    tj = {"tiles": ["https://tiles.openfreemap.org.evil.example/planet/v1/{z}/{x}/{y}.pbf"]}
    _client(monkeypatch, lambda r: httpx.Response(200, content=json.dumps(tj).encode()))
    assert asyncio.run(router._planet_tile_template()) is None


def test_planet_template_on_the_upstream_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    tj = {"tiles": ["https://tiles.openfreemap.org/planet/v1/{z}/{x}/{y}.pbf"]}
    _client(monkeypatch, lambda r: httpx.Response(200, content=json.dumps(tj).encode()))
    assert asyncio.run(router._planet_tile_template()) == tj["tiles"][0]
