"""The cases of a route whose whole answer is in Python's code, see `Module::shipped`."""

from __future__ import annotations

from kit import Case, World

TABLES: list[str] = []


async def seed(_world: World) -> None:
    """Such an answer reads no table."""


def cases(*paths: str, who: str = "ann") -> list[Case]:
    """Each path as it is, in another language and with a query that means nothing."""
    return [
        Case(f"shipped {path.partition('/v1/')[2]}{how}", path + query, who=who, headers=headers, check=bool)
        for path in paths
        for how, query, headers in (
            ("", "", {}),
            (", German", "", {"Accept-Language": "de"}),
            (", a query", "?limit=1&country=DE", {}),
        )
    ]
