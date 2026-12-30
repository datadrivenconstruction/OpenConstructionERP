"""Project handbook: the chapter catalogues a project can pin."""

import catalogues
from kit import Case, World

TABLES = [*catalogues.TABLES]
PATH = "/api/v1/project-handbook/catalogues"


async def seed(world: World) -> None:
    await catalogues.seed(world, "handbook_model", "ca7a0007-0000-4000-8000-00000000000{}")


EMPTY = [Case("only what the code brings", PATH, check=lambda body: body["total"] == 1)]
CASES = catalogues.listed(PATH, 1)
