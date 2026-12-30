"""Cases for the registry of e-invoice profiles."""

from __future__ import annotations

from kit import Case, World

API = "/api/v1/einvoice/profiles"

TABLES: list[str] = []


async def seed(world: World) -> None:
    """The answer comes from no table."""


EMPTY: list[Case] = []

CASES = [
    Case("profiles", API, check=lambda body: len(body) > 5),
    Case("without a sign-in", API, who=None, expect=401),
]
