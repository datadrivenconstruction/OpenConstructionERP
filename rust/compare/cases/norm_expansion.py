"""Cases for production norms and their materials."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/norm-expansion/norms"
ID = "3a6e0000-0000-4000-8000-{:012}"
ONE = f"{API}/{ID.format(0)}"

TABLES = ["oe_norm_expansion_material", "oe_norm_expansion_norm"]


async def seed(world: World) -> None:
    norms = [("WALL.brick", "Mauerwerk «Süd»", "masonry", True), ("SLAB_c30", "Decke", "concrete", False),
             ("x-1", "50% sand", "masonry", True)]  # fmt: skip
    for at, (key, name, category, active) in enumerate(norms):
        await world.add(
            "oe_norm_expansion_norm", id=ID.format(at), work_key=key, name=name, unit="m2", category=category,
            labor_hours_per_unit=Decimal("1.250000"), machine_hours_per_unit=Decimal("0"), notes="", is_active=active,
            created_at=datetime(2026, 2, 1, tzinfo=UTC) + timedelta(hours=at),
        )  # fmt: skip
    for at, (norm, order) in enumerate(((0, 2), (0, 1), (1, 0))):
        await world.add(
            "oe_norm_expansion_material", norm_id=ID.format(norm), name=f"Material {at}", unit="kg",
            qty_per_unit=Decimal("0.000001") if at else Decimal("12345.5"), sort_order=order,
        )  # fmt: skip


EMPTY = [Case("no norms", f"{API}/", check=lambda body: body == [])]

CASES = [
    Case("norms", f"{API}/", check=lambda body: len(body) == 3 and len(body[2]["materials"]) == 2),
    Case("search by name", f"{API}/?q=%20MAUER%20", check=lambda body: len(body) == 1),
    Case("search by key", f"{API}/?q=slab", check=lambda body: len(body) == 1),
    Case("search with a wildcard", f"{API}/?q=%25"),
    Case("one category, active", f"{API}/?category=masonry&active_only=true", check=lambda body: len(body) == 2),
    Case("a page", f"{API}/?offset=1&limit=1"),
    Case("too many", f"{API}/?limit=501", expect=422, by="python"),
    Case("one norm", ONE, check=lambda body: body["materials"][0]["sort_order"] == 1),
    Case("no such norm", f"{API}/{ID.format(9)}", expect=404, by="python"),
]

BASE = {API + "/{norm_id}": ONE}
