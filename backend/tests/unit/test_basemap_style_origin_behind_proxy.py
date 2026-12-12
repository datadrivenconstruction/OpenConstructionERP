"""The style's absolute URLs must name the origin the BROWSER is on.

MapLibre's worker needs absolute URLs, so the backend absolutises the style
from the request origin. Only explicit proxy headers (X-Forwarded-Host/Proto)
or Host may decide it: a client-controlled header such as Referer would let
one visitor poison a shared cache. The response varies on those headers, so it
must say so.
"""

import asyncio
from types import SimpleNamespace

from app.modules.geo_hub.router import _request_origin, basemap_style


def _req(headers: dict[str, str], scheme: str = "http", netloc: str = "127.0.0.1:8000"):
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme, netloc=netloc))


def test_forwarded_host_and_proto_win():
    req = _req({"host": "127.0.0.1:8000", "x-forwarded-host": "erp.example.org", "x-forwarded-proto": "https"})
    assert _request_origin(req) == "https://erp.example.org"


def test_referer_never_decides_the_origin():
    req = _req({"host": "erp.lan:8080", "referer": "http://evil.example/"})
    assert _request_origin(req) == "http://erp.lan:8080"


def test_no_forwarding_falls_back_to_host():
    assert _request_origin(_req({"host": "erp.lan:8080"})) == "http://erp.lan:8080"


def test_style_response_varies_on_the_origin_headers():
    res = asyncio.run(basemap_style("liberty", _req({"host": "erp.lan:8080"})))
    vary = {v.strip().lower() for v in res.headers["vary"].split(",")}
    assert {"host", "x-forwarded-host", "x-forwarded-proto"} <= vary
