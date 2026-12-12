"""The style's absolute URLs must name the origin the BROWSER is on.

MapLibre's worker needs absolute URLs, so the backend absolutises the style.
Behind the Vite dev proxy (changeOrigin) or a proxy that rewrites Host, the
Host header is the upstream (127.0.0.1:8000), so sprite/glyph/tile requests
went cross-origin and were CORS-blocked. The browser's own Referer origin is
the page origin, which is where the same-origin proxy lives.
"""

from types import SimpleNamespace

from app.modules.geo_hub.router import _request_origin


def _req(headers: dict[str, str], scheme: str = "http", netloc: str = "127.0.0.1:8000"):
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme, netloc=netloc))


def test_referer_origin_beats_rewritten_host():
    req = _req({"host": "127.0.0.1:8000", "referer": "http://localhost:5173/geo-hub/admin?x=1"})
    assert _request_origin(req) == "http://localhost:5173"


def test_forwarded_host_still_wins():
    req = _req(
        {
            "host": "127.0.0.1:8000",
            "x-forwarded-host": "erp.example.org",
            "x-forwarded-proto": "https",
            "referer": "http://localhost:5173/",
        }
    )
    assert _request_origin(req) == "https://erp.example.org"


def test_no_referer_falls_back_to_host():
    assert _request_origin(_req({"host": "erp.lan:8080"})) == "http://erp.lan:8080"


def test_garbage_referer_is_ignored():
    req = _req({"host": "erp.lan:8080", "referer": "javascript:alert(1)"})
    assert _request_origin(req) == "http://erp.lan:8080"
