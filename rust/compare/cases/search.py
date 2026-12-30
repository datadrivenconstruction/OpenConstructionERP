"""Search: the collections a search can be kept to."""

from kit import Case, World

TABLES: list[str] = []
TYPES = "/api/v1/search/types/"


async def seed(world: World) -> None:
    """Nothing is stored for them."""


EMPTY: list[Case] = []
CASES = [
    Case("the collections", TYPES, check=lambda body: len(body["types"]) == 15),
    Case("the collections, German", TYPES, headers={"Accept-Language": "de"}),
    Case("the collections, not signed in", TYPES, who=None, expect=401),
]
