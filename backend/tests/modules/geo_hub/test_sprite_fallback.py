"""An unreachable sprite host leaves the map without icons, never a failed style load."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.modules.geo_hub import router as geo


@pytest.mark.parametrize(("name", "kind"), [("ofm.json", "application/json"), ("ofm@2x.png", "image/png")])
def test_sprite_falls_back_to_an_empty_sheet(monkeypatch: pytest.MonkeyPatch, name: str, kind: str) -> None:
    async def offline(_url: str) -> None:
        return None

    monkeypatch.setattr(geo, "_fetch_upstream", offline)
    monkeypatch.setattr(geo, "_ASSET_CACHE", geo._ByteBoundedCache(1024))
    answer = asyncio.run(geo.proxy_sprite(name, request=None))  # type: ignore[arg-type]
    assert answer.status_code == 200
    assert answer.media_type == kind
    if name.endswith(".json"):
        assert json.loads(answer.body) == {}
    else:
        assert answer.body.startswith(b"\x89PNG")


def test_unknown_sprite_name_is_still_refused() -> None:
    assert asyncio.run(geo.proxy_sprite("../etc", request=None)).status_code == 404  # type: ignore[arg-type]
