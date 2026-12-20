# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""security.txt is served, has the RFC 9116 required fields, and has not run out."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.security_txt import SECURITY_TXT, router


def _fields() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in SECURITY_TXT.splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition(":")
            out.setdefault(key.strip().lower(), []).append(value.strip())
    return out


def test_required_fields_and_expiry_ahead() -> None:
    f = _fields()
    assert f["contact"] and all(c.startswith(("https://", "mailto:")) for c in f["contact"])
    assert len(f["expires"]) == 1
    expires = datetime.fromisoformat(f["expires"][0].replace("Z", "+00:00"))
    # Fails a month ahead so the date is moved before scanners start ignoring the file.
    assert expires - datetime.now(UTC) > timedelta(days=30), "move Expires in app/core/security_txt.py forward"
    assert expires - datetime.now(UTC) < timedelta(days=400)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/.well-known/security.txt", "/security.txt"])
async def test_served_as_plain_text(path: str) -> None:
    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "Contact:" in r.text
