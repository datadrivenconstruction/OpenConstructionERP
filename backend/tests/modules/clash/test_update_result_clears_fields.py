# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An explicit null in a clash PATCH clears the field; an omitted field is left alone."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.modules.clash import router as clash_router
from app.modules.clash.schemas import ClashBulkResultUpdate, ClashResultUpdate


class _Service:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    async def update_result(self, *_args: Any, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return None

    async def bulk_update_results(self, *_args: Any, **kwargs: Any) -> int:
        self.kwargs = kwargs
        return 1


async def _patch(monkeypatch: pytest.MonkeyPatch, body: dict[str, Any]) -> dict[str, Any]:
    async def _allow(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(clash_router, "_require_project_access", _allow)
    monkeypatch.setattr(clash_router.ClashResultResponse, "model_validate", staticmethod(lambda r: r))
    service = _Service()
    await clash_router.update_result(
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        ClashResultUpdate.model_validate(body),
        "user-1",
        None,
        service,
    )
    return service.kwargs


@pytest.mark.asyncio
async def test_explicit_null_clears_assignee_and_due_date(monkeypatch):
    sent = await _patch(monkeypatch, {"assigned_to": None, "due_date": None})
    assert sent["assigned_to"] == ""
    assert sent["due_date"] == ""


@pytest.mark.asyncio
async def test_omitted_fields_stay_untouched(monkeypatch):
    sent = await _patch(monkeypatch, {"status": "active"})
    assert sent["assigned_to"] is None
    assert sent["due_date"] is None


@pytest.mark.asyncio
async def test_bulk_explicit_null_unassigns_the_selection(monkeypatch):
    async def _allow(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(clash_router, "_require_project_access", _allow)
    service = _Service()
    body = ClashBulkResultUpdate.model_validate({"result_ids": [str(uuid.uuid4())], "assigned_to": None})
    await clash_router.bulk_update_results(uuid.uuid4(), uuid.uuid4(), body, "user-1", None, service)
    assert service.kwargs["assigned_to"] == ""

    body = ClashBulkResultUpdate.model_validate({"result_ids": [str(uuid.uuid4())], "status": "resolved"})
    await clash_router.bulk_update_results(uuid.uuid4(), uuid.uuid4(), body, "user-1", None, service)
    assert service.kwargs["assigned_to"] is None
