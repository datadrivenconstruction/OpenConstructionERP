"""Names that differ only in case keep one order, whatever order the rows arrive in."""

from types import SimpleNamespace

import pytest

from app.modules.costs.repository import CostItemRepository


class _Session:
    def __init__(self, rows: list) -> None:
        self.rows = rows

    async def execute(self, _stmt: object) -> object:
        return SimpleNamespace(all=lambda: self.rows)


@pytest.mark.asyncio
async def test_names_differing_in_case_do_not_follow_the_row_order() -> None:
    rows = [SimpleNamespace(collection=name, cnt=1) for name in ("beton", "Beton")]

    for given in (rows, rows[::-1]):
        tree = await CostItemRepository(_Session(given)).category_tree(depth=1)  # type: ignore[arg-type]
        assert [node["name"] for node in tree] == ["Beton", "beton"]
