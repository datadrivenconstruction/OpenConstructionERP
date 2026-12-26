# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A bare NaN or Infinity in a JSON body answers 422; the same word inside a string passes."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

REFUSAL = "NaN and Infinity are not accepted in numeric fields"


@pytest.fixture(scope="module")
def app() -> FastAPI:
    from app.main import create_app

    application = create_app()

    @application.post("/__echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    route = application.router.routes.pop()
    application.router.routes.insert(0, route)
    return application


async def _post(app: FastAPI, body: bytes):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/__echo", content=body, headers={"content-type": "application/json"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        b'{"a": NaN}',
        b'{"a": [1, -Infinity]}',
        b'{"a": Infinity, "b": "NaN"}',
        b"[" * 200_000 + b"NaN" + b"]" * 200_000,
    ],
    ids=["nan", "minus-infinity", "beside-a-string", "deeply-nested"],
)
async def test_a_bare_nonfinite_number_is_refused(app, body) -> None:
    response = await _post(app, body)
    assert response.status_code == 422
    assert response.json()["detail"] == REFUSAL


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b'{"note": "NaN means no value"}', b'{"a": "Infinity"}', b'{"a": 1.5}'])
async def test_the_word_inside_a_string_reaches_the_route_unchanged(app, body) -> None:
    response = await _post(app, body)
    assert response.status_code == 200, response.text
    assert response.json() == {"size": len(body)}
