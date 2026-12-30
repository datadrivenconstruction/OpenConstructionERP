"""The point detail carries how a computed point was made."""

import uuid
from types import SimpleNamespace

import pytest

from app.modules.survey_core.register_service import RegisterService


@pytest.mark.asyncio
async def test_detail_keeps_the_method() -> None:
    service = RegisterService.__new__(RegisterService)

    async def get(_model: type, _key: uuid.UUID) -> None:
        return None

    async def used_by(_ids: list[uuid.UUID]) -> dict:
        return {}

    service.session = SimpleNamespace(get=get)  # type: ignore[assignment]
    service._used_by = used_by  # type: ignore[method-assign]
    point = SimpleNamespace(
        id=uuid.uuid4(),
        point_set_id=uuid.uuid4(),
        point_id="P1",
        e=1,
        n=2,
        z=None,
        code="",
        kind="topo",
        sigma=None,
        description="",
        method="traverse",
        source_line=None,
    )

    assert (await service.detail(point)).method == "traverse"  # type: ignore[arg-type]
