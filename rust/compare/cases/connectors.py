"""Connectors: the generated rows and cases."""

from generated.connectors import CASES as WRITTEN
from generated.connectors import ROWS
from kit import World, put

TABLES = ["oe_connectors_source"]


async def seed(world: World) -> None:
    await put(world, ROWS)


EMPTY = []
CASES = [*WRITTEN]
