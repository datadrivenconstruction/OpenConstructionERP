"""Delivery route: the generated rows and cases, the rows at distinct times."""

from generated.project_route import CASES as WRITTEN
from generated.project_route import ROWS
from kit import Case, World, put

TABLES = ["oe_project_route_assessment"]


async def seed(world: World) -> None:
    for i, row in enumerate(ROWS["oe_project_route_assessment"]):
        row["created_at"] = {"moment": f"2026-01-28T00:{i:02}:00+00:00"}
    await put(world, ROWS)


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = WRITTEN
