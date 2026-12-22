"""Uploads and raw bodies are read with a per-endpoint cap, never whole up to the global body limit."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.core.upload_streaming import read_body_bounded, read_upload_bounded

APP = Path(__file__).resolve().parents[2] / "app"
UNBOUNDED = re.compile(r"await \w+(?:\.\w+)?\.read\(\)|await request\.body\(\)")
# Not uploads: an object-store response body, and the signed local-upload target that
# streams chunk by chunk past its inline limit.
ALLOWED = {"core/storage.py", "modules/uploads/router.py"}


def test_no_endpoint_reads_an_upload_whole() -> None:
    offenders = []
    for path in APP.rglob("*.py"):
        rel = path.relative_to(APP).as_posix()
        if rel in ALLOWED:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if UNBOUNDED.search(code) and "``" not in code:
                offenders.append(f"{rel}:{n}")
    assert offenders == [], "read with read_upload_bounded / read_body_bounded instead: " + ", ".join(offenders)


class _Upload:
    def __init__(self, size: int) -> None:
        self.size = size
        self.asked: list[int] = []

    async def read(self, n: int = -1) -> bytes:
        self.asked.append(n)
        return b"x" * (self.size if n < 0 else min(n, self.size))


@pytest.mark.asyncio
async def test_oversize_upload_is_413_without_reading_it_all() -> None:
    up = _Upload(10_000)
    with pytest.raises(HTTPException) as err:
        await read_upload_bounded(up, 1000, what="Photo")  # type: ignore[arg-type]
    assert err.value.status_code == 413 and "Photo" in err.value.detail
    assert up.asked == [1001]


@pytest.mark.asyncio
async def test_upload_at_the_cap_passes() -> None:
    assert await read_upload_bounded(_Upload(1000), 1000) == b"x" * 1000  # type: ignore[arg-type]


class _Request:
    def __init__(self, chunks: list[bytes], declared: int | None = None) -> None:
        self.headers = {} if declared is None else {"content-length": str(declared)}
        self._chunks = chunks
        self.pulled = 0

    async def stream(self):
        for c in self._chunks:
            self.pulled += 1
            yield c


@pytest.mark.asyncio
async def test_declared_oversize_body_is_refused_before_streaming() -> None:
    req = _Request([b"x" * 10], declared=5000)
    with pytest.raises(HTTPException) as err:
        await read_body_bounded(req, 1000)  # type: ignore[arg-type]
    assert err.value.status_code == 413 and req.pulled == 0


@pytest.mark.asyncio
async def test_undeclared_oversize_body_stops_at_the_cap() -> None:
    req = _Request([b"x" * 600] * 10)
    with pytest.raises(HTTPException) as err:
        await read_body_bounded(req, 1000)  # type: ignore[arg-type]
    assert err.value.status_code == 413 and req.pulled == 2
    assert await read_body_bounded(_Request([b"ab", b"cd"]), 1000) == b"abcd"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_oversize_eml_and_lead_webhook_are_413(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_current_user_payload
    from app.modules.inbound_email import router as eml
    from app.modules.webhook_leads import router as leads

    class _NoService:
        async def has_time_map(self, _slug: str) -> bool:
            raise AssertionError("an oversize body must be refused before the source is looked up")

    monkeypatch.setattr(eml, "_MAX_EML_BYTES", 100)
    app = FastAPI()
    app.include_router(eml.router, prefix="/eml")
    app.include_router(leads.router, prefix="/leads")
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": "u", "role": "admin", "permissions": []}
    app.dependency_overrides[leads._get_service] = _NoService
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.post("/eml/parse", files={"file": ("m.eml", b"x" * 1000, "message/rfc822")})
        assert resp.status_code == 413, resp.text
        resp = await client.post("/leads/incoming/web/", content=b"{" + b" " * (2 * 1024 * 1024) + b"}")
        assert resp.status_code == 413, resp.text
