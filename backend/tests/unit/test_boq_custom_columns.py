"""A stored column list that is no list reads as empty."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.boq import router


@pytest.mark.asyncio
async def test_a_value_that_is_no_list_answers_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(*_args: Any) -> None:
        return None

    async def get_boq(_boq_id: uuid.UUID) -> SimpleNamespace:
        return SimpleNamespace(metadata_={"custom_columns": None})

    monkeypatch.setattr(router, "_verify_boq_owner", owner)
    service = SimpleNamespace(get_boq=get_boq)

    assert await router.list_custom_columns(uuid.uuid4(), "u", {}, None, service) == []  # type: ignore[arg-type]
