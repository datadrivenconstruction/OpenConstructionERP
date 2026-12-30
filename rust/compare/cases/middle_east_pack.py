"""Cases for the configuration of the middle_east_pack pack."""

from __future__ import annotations

from kit import Case, World

API = "/api/v1/middle-east-pack"

TABLES: list[str] = []


async def seed(world: World) -> None:
    """The answer comes from no table."""


EMPTY: list[Case] = []

CASES = [
    Case("configuration", f"{API}/config/"),
    Case("without a sign-in", f"{API}/config/", who=None, expect=401),
]
