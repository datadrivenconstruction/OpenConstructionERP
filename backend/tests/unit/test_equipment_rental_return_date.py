"""A rental is returned on a date, never on free text.

The return date was a plain string. A local form like ``20.12.2026`` passed the
"before the start" string comparison, was stored as the rental's end, and made
the billing see an unparseable window: the hire was closed and billed as zero.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_payload, get_session
from app.modules.equipment.router import _get_service, router


def _client(service: MagicMock) -> AsyncClient:
    app = FastAPI()
    app.include_router(router, prefix="/equipment")
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": str(uuid.uuid4()), "role": "admin"}
    app.dependency_overrides[get_session] = lambda: MagicMock()
    app.dependency_overrides[_get_service] = lambda: service
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://rental.test")


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["20.12.2026", "12/20/2026", "tomorrow"])
async def test_a_non_iso_return_date_is_refused_before_anything_is_written(bad: str) -> None:
    service = MagicMock()
    service.return_rental = AsyncMock()
    async with _client(service) as client:
        resp = await client.post(f"/equipment/rentals/{uuid.uuid4()}/return", params={"end_date": bad})
    assert resp.status_code == 422
    service.return_rental.assert_not_called()


@pytest.mark.asyncio
async def test_an_iso_return_date_reaches_the_service_as_iso() -> None:
    rental_id = uuid.uuid4()
    service = MagicMock()
    service.rental_repo.get_by_id = AsyncMock(return_value=SimpleNamespace(project_id=uuid.uuid4()))
    service.return_rental = AsyncMock(side_effect=RuntimeError("stop after the call"))
    with patch("app.modules.equipment.router.verify_project_access", AsyncMock()):
        async with _client(service) as client:
            with pytest.raises(RuntimeError):
                await client.post(f"/equipment/rentals/{rental_id}/return", params={"end_date": "2026-12-20"})
    service.return_rental.assert_awaited_once_with(rental_id, end_date="2026-12-20")
