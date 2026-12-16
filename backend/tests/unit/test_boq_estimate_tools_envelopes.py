# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""The estimate-tools list routes answer with the standard {items, total, offset, limit} envelope."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app.modules.boq import estimate_tools_router as r


def test_trade_templates_come_as_an_envelope_that_pages() -> None:
    full = asyncio.run(r.list_trade_template_infos(_user_id="u", country=None, offset=0, limit=500))
    assert set(full.model_dump()) == {"items", "total", "offset", "limit"}
    assert full.total == len(full.items) > 1
    page = asyncio.run(r.list_trade_template_infos(_user_id="u", country=None, offset=1, limit=1))
    assert page.total == full.total and page.offset == 1 and page.limit == 1
    assert [t.id for t in page.items] == [full.items[1].id]


def test_layouts_come_as_an_envelope_that_pages() -> None:
    rows = [SimpleNamespace(n=i) for i in range(5)]

    class FakeLayouts:
        def __init__(self, _session) -> None: ...

        async def list_visible(self, _owner):
            return rows

    with patch.object(r, "LayoutService", FakeLayouts), patch.object(r, "_layout_json", lambda row: {"n": row.n}):
        page = asyncio.run(r.list_layouts(user_id="u", session=None, offset=2, limit=2))
    assert page.model_dump() == {"items": [{"n": 2}, {"n": 3}], "total": 5, "offset": 2, "limit": 2}


def test_quantity_history_comes_as_an_envelope_with_the_real_total() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        old_quantity="1",
        new_quantity="2",
        unit="m2",
        source="s",
        source_ref="r",
        changed_by="u",
        created_at=None,
    )
    seen: dict[str, int] = {}

    class FakeLinks:
        def __init__(self, _session) -> None: ...

        async def history(self, _pid, *, limit, offset):
            seen.update(limit=limit, offset=offset)
            return [row]

        async def history_count(self, _pid):
            return 7

    async def _ok(*_a, **_k):
        return uuid.uuid4()

    async def _allow(*_a, **_k):
        return None

    with (
        patch.object(r, "MeasurementLinkService", FakeLinks),
        patch.object(r, "_boq_of_position", _ok),
        patch.object(r, "_verify_boq_access", _allow),
    ):
        page = asyncio.run(r.quantity_history(uuid.uuid4(), user_id="u", session=None, offset=3, limit=1))
    assert (page.total, page.offset, page.limit, len(page.items)) == (7, 3, 1, 1)
    assert seen == {"limit": 1, "offset": 3}
