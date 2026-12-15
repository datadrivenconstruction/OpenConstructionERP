"""A heavy load waits while someone is uploading, and never starves."""

from __future__ import annotations

import asyncio

import pytest

from app.core import heavy_work
from app.middleware.interactive_activity import InteractiveActivityMiddleware


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavy_work, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(heavy_work, "QUIET_SECONDS", 0.0)
    heavy_work._interactive.clear()


@pytest.mark.asyncio
async def test_no_activity_means_no_wait() -> None:
    assert await heavy_work.yield_to_interactive() is False


@pytest.mark.asyncio
async def test_slot_waits_for_an_upload_then_runs() -> None:
    order: list[str] = []
    release = asyncio.Event()

    async def upload() -> None:
        with heavy_work.interactive_request():
            order.append("upload start")
            await release.wait()
            order.append("upload end")

    async def load() -> None:
        async with heavy_work.heavy_slot("pack import"):
            order.append("load")

    up = asyncio.create_task(upload())
    await asyncio.sleep(0.02)
    ld = asyncio.create_task(load())
    await asyncio.sleep(0.1)
    assert order == ["upload start"]
    release.set()
    await asyncio.gather(up, ld)
    assert order == ["upload start", "upload end", "load"]


@pytest.mark.asyncio
async def test_a_load_started_by_the_upload_itself_does_not_wait_for_it() -> None:
    async def run() -> str:
        with heavy_work.interactive_request():
            async with heavy_work.heavy_slot("import from upload"):
                return "ran"

    assert await asyncio.wait_for(run(), 2) == "ran"


@pytest.mark.asyncio
async def test_waiting_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heavy_work, "MAX_YIELD_SECONDS", 0.05)

    async def other_request() -> bool:
        heavy_work._own_request.set(None)
        return await heavy_work.yield_to_interactive()

    with heavy_work.interactive_request():
        assert await asyncio.wait_for(other_request(), 2) is True


@pytest.mark.asyncio
async def test_middleware_marks_only_uploads() -> None:
    seen: list[bool] = []

    async def app(scope, receive, send) -> None:  # noqa: ANN001
        seen.append(len(heavy_work._interactive) == 1)

    mw = InteractiveActivityMiddleware(app)
    await mw(
        {"type": "http", "method": "POST", "headers": [(b"content-type", b"multipart/form-data; boundary=x")]},
        None,
        None,
    )
    await mw({"type": "http", "method": "POST", "headers": [(b"content-type", b"application/json")]}, None, None)
    assert seen == [True, False]
    assert not heavy_work._interactive
