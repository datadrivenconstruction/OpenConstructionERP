"""Costs: priced items per region."""

import asyncio
import uuid

from kit import Case, Intended, World

TABLES = ["oe_costs_item", "oe_costs_catalog"]
STATS = "/api/v1/costs/regions/stats/"
#: Clears nothing, but makes both servers drop their cached totals: after the seed and for the cold timing.
REFRESH = [("DELETE", "/api/v1/costs/actions/clear-region/COMPARE_NONE")]

_ITEMS = """
    INSERT INTO oe_costs_item (id, code, description, unit, rate, currency, source, region, catalog_id, is_active)
    SELECT gen_random_uuid()::text, $1 || i, 'compare', 'm2', '1.50', 'EUR', 'compare', $2, $3, $4
      FROM generate_series(1, $5::int) AS i"""


async def items(world: World, region: str | None, count: int, catalog: str | None = None, active: bool = True) -> None:
    await world.db.execute(_ITEMS, uuid.uuid4().hex, region, catalog, active, count)


async def seed(world: World) -> None:
    catalogs = {
        who: await world.add("oe_costs_catalog", name=who, currency="EUR", created_by=world.people[who])
        for who in ("ann", "ben")
    }
    await items(world, "DE_BERLIN", max(5, world.scale))
    for region in ("fr_paris", "PL_WARSAW", "AT_WIEN"):
        await items(world, region, 2)
    await items(world, "__xlate_staging", 9)
    await items(world, None, 4)
    await items(world, "", 1)
    await items(world, "ES_MADRID", 8, active=False)
    await items(world, "PL_WARSAW", 1, catalogs["ann"])
    await items(world, "ANN_ONLY", 2, catalogs["ann"])
    await items(world, "BEN_ONLY", 1, catalogs["ben"])
    # Statistics as a server that has been running for a while would have them.
    await world.db.execute("ANALYZE oe_costs_item")


def regions(*names: str):  # noqa: ANN201
    return lambda body: [row["region"] for row in body] == list(names)


async def one_more(world: World) -> None:
    await items(world, "PL_WARSAW", 1)
    # Rust may hold the shared counts for five seconds.
    await asyncio.sleep(6)


EMPTY = [Case("no cost items", STATS, check=lambda body: body == [])]
CASES = [
    Case(
        "shared rows and the own catalogue",
        STATS,
        check=regions("DE_BERLIN", "PL_WARSAW", "ANN_ONLY", "AT_WIEN", "fr_paris"),
    ),
    Case(
        "another user's catalogue stays hidden",
        STATS,
        who="ben",
        check=regions("DE_BERLIN", "AT_WIEN", "PL_WARSAW", "fr_paris", "BEN_ONLY"),
    ),
    Case("a reader without a catalogue", STATS, who="viewer"),
    Case("an administrator reads everything", STATS, who="admin", check=lambda body: len(body) == 6),
    Case(
        "a row written by another process",
        STATS,
        who="viewer",
        before=one_more,
        check=lambda body: {row["region"]: row["count"] for row in body}["PL_WARSAW"] == 3,
        intended=Intended(
            "costs-stats-are-current",
            "Python keeps the shared counts for an hour in each process and only drops them for "
            "writes that process made itself. Rust keeps them for five seconds.",
            fields=("body", "content-length"),
        ),
    ),
]
