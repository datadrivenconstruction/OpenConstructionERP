"""Local charges: the names to offer for a country."""

import json
from datetime import UTC, date, datetime

from kit import Case, World

RULE = "oe_local_charges_rule"
TABLES = [RULE]
NAMES = "/api/v1/local-charges/charge-names"
QUERY = {NAMES: "?country=PR"}
ID = "7c2e0000-0000-4000-8017-{:012d}"


async def rule(world: World, chain: int, version: int, code: str, **values: object) -> None:
    row = {
        "id": ID.format(100 * chain + version),
        "chain_id": ID.format(chain),
        "version": version,
        "country": "PR",
        "region": "",
        "municipality": "San Juan",
        "charge_code": code,
        "charge_name": f"Charge «{code}» {version}",
        "base": "gross_receipts",
        "currency": "USD",
        "brackets": "[]",
        "exemptions": "[]",
        "valid_from": date(2026, 1, 1),
        **values,
    }
    await world.add(RULE, **row)


async def seed(world: World) -> None:
    gone = {"withdrawn_at": datetime(2026, 2, 1, tzinfo=UTC), "withdrawn_reason": "x"}
    brackets = [{"up_to": "1000.50", "rate_pct": "0.5"}, {"up_to": None, "rate_pct": 2.5}, {}]
    await rule(world, 2, 2, "own_fee", base="area")
    await rule(world, 2, 1, "own_fee", base="Volume", brackets=json.dumps(brackets))
    await rule(world, 1, 1, "patente_municipal", charge_name="Another name")
    await rule(world, 3, 1, "withdrawn_fee", base="withdrawn", **gone)
    await rule(world, 4, 1, "first_fee", base="area", country="DE")


def named(count: int, *bases: str) -> object:
    return lambda body: len(body["names"]) == count and body["bases"] == list(bases)


async def unreadable(world: World) -> None:
    await world.db.execute(f"UPDATE {RULE} SET brackets = $1 WHERE country = 'DE'", '[{"up_to": [1]}]')


EMPTY = [
    Case("what the pack names", NAMES + "?country=PR", check=named(3)),
    Case("nothing named", NAMES + "?country=DE", check=named(0)),
]
CASES = [
    Case("names", NAMES + "?country=PR", check=named(4, "Volume", "area", "gross_receipts")),
    Case("names, small letters", NAMES + "?country=pr", check=named(4, "Volume", "area", "gross_receipts")),
    Case("names a company entered", NAMES + "?country=de", who="viewer", check=named(1, "area")),
    Case("names of a country without any", NAMES + "?country=ZZ", check=named(0)),
    Case("names of a blank country", NAMES + "?country=%20%20", check=named(0)),
    Case("names, German", NAMES + "?country=PR", headers={"Accept-Language": "de"}),
    Case("names without a country", NAMES, expect=422, by="python"),
    Case("names, a country too long", NAMES + "?country=PRI", expect=422, by="python"),
    Case("names, a country too short", NAMES + "?country=P", expect=422, by="python"),
    Case("names, a role without the permission", NAMES + "?country=PR", who="nobody", expect=403),
    Case("names, no sign-in", NAMES + "?country=PR", who=None, expect=401),
    Case("names, a limit that is none", NAMES + "?country=DE", before=unreadable, expect=0, by="python"),
]
