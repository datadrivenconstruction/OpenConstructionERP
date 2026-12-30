"""Staffing: the staffing models a project can pin."""

import catalogues
from kit import Case, World

TABLES = [*catalogues.TABLES]
PATH = "/api/v1/staffing/catalogues"


async def seed(world: World) -> None:
    await catalogues.seed(world, "staffing_model", "ca7a0006-0000-4000-8000-00000000000{}")


EMPTY = [Case("only what the code brings", PATH, check=lambda body: body["total"] == 4)]
CASES = catalogues.listed(PATH, 4)
