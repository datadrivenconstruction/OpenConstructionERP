"""Stage gates: decisions of a gate and change requests."""

from generated.project_governance import CASES as GENERATED
from generated.project_governance import ROWS
from kit import Case, World, put

TABLES = list(reversed(list(ROWS)))


async def seed(world: World) -> None:
    await put(world, ROWS)


CASES = [*GENERATED]

EMPTY = [Case("no change requests", "/api/v1/project-governance/projects/{shared}/change-requests")]
