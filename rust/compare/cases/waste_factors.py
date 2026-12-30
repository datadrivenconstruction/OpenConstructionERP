"""Cases for the library of waste factors."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/waste-factors/factors"
ID = "3a5e0000-0000-4000-8000-{:012}"
ONE = f"{API}/{ID.format(0)}"

TABLES = ["oe_waste_factors_factor"]


async def seed(world: World) -> None:
    rows = [("tile", "Fliesen «60x60»", "1.1000", "Schnitt"), ("brick", "Brick", "1.0500", None), ("x", "", "0", None)]
    for at, (category, label, factor, note) in enumerate(rows):
        await world.add(
            "oe_waste_factors_factor", id=ID.format(at), category=category, label=label, factor=Decimal(factor),
            note=note, created_at=datetime(2026, 1, 5, tzinfo=UTC) + timedelta(days=at),
        )  # fmt: skip


EMPTY = [Case("no factors", f"{API}/", check=lambda body: body == [])]

CASES = [
    Case("factors", f"{API}/", check=lambda body: [row["category"] for row in body] == ["brick", "tile", "x"]),
    Case("one category", f"{API}/?category=tile", check=lambda body: len(body) == 1),
    Case("an empty category", f"{API}/?category=", check=lambda body: len(body) == 3),
    Case("a page", f"{API}/?offset=1&limit=1"),
    Case("too many", f"{API}/?limit=501", expect=422, by="python"),
    Case("one factor", ONE, check=lambda body: body["factor"] == "1.1000"),
    Case("no such factor", f"{API}/{ID.format(9)}", expect=404, by="python"),
    Case("without a sign-in", f"{API}/", who=None, expect=401),
]

BASE = {API + "/{factor_id}": ONE}
