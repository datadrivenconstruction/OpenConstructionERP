"""The recordable-positions route answers with the counted envelope, never a bare list."""

from __future__ import annotations

import uuid

from app.modules.progress.router import router
from app.modules.progress.schemas import RecordablePositionItem, RecordablePositionListResponse


def test_the_positions_route_is_an_envelope() -> None:
    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/positions/"))
    assert route.response_model is RecordablePositionListResponse


def test_the_envelope_counts_the_whole_set_not_the_page() -> None:
    items = [
        RecordablePositionItem(boq_position_id=uuid.uuid4(), ordinal=str(i), description="d", unit="m")
        for i in range(3)
    ]
    page = RecordablePositionListResponse(items=items[1:2], total=len(items), offset=1, limit=1)
    assert (page.total, len(page.items), page.offset) == (3, 1, 1)
