"""Local charges: the register, the names to offer, saved calculations and the decisions on a version."""

import json
from datetime import UTC, date, datetime

from kit import Case, World

RULE = "oe_local_charges_rule"
SAVED = "oe_local_charges_calculation"
TABLES = [RULE, SAVED]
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
    await versions(world)
    gone = {"withdrawn_at": datetime(2026, 2, 1, tzinfo=UTC), "withdrawn_reason": "x"}
    brackets = [{"up_to": "1000.50", "rate_pct": "0.5"}, {"up_to": None, "rate_pct": "2.5"}, {}]
    await rule(world, 2, 2, "own_fee", base="area")
    await rule(world, 2, 1, "own_fee", base="Volume", brackets=json.dumps(brackets))
    await rule(world, 1, 1, "patente_municipal", charge_name="Another name")
    await rule(world, 3, 1, "withdrawn_fee", base="withdrawn", **gone)
    await rule(world, 4, 1, "first_fee", base="area", country="DE")


def named(count: int, *bases: str) -> object:
    return lambda body: len(body["names"]) == count and body["bases"] == list(bases)


async def readable(world: World) -> None:
    await world.db.execute(f"UPDATE {RULE} SET brackets = '[]' WHERE country = 'DE'")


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
    Case("names, the limit put right", NAMES + "?country=DE", before=readable, check=named(1, "area")),
]

# The register.

CHARGES = "/api/v1/local-charges/charges/"


async def versions(world: World) -> None:
    """A chain with a reviewed version and a waiting one, an ended one and two that collide. Those of an earlier case go first."""
    chains = [ID.format(chain) for chain in range(21, 26)]
    await world.db.execute(f"DELETE FROM {RULE} WHERE chain_id = ANY($1)", chains)
    someone = world.people["viewer"]
    seen = {"reviewed_at": datetime(2026, 3, 1, tzinfo=UTC), "reviewed_by": someone, "entered_by": someone}
    flat = {"method": "flat", "rate_pct": 2.5, "source_title": "Ordinance", "country": "QA"}
    steps = [{"up_to": "1000", "rate_pct": "1"}, {"up_to": None, "rate_pct": "2"}]
    await rule(world, 21, 1, "site_fee", **flat, **seen)
    await rule(world, 21, 2, "site_fee", **flat, valid_from=date(2099, 1, 1))
    await rule(world, 22, 1, "old_fee", **flat, valid_until=date(2026, 2, 1))
    await rule(world, 23, 1, "twice_fee", **flat)
    await rule(world, 24, 1, "twice_fee", **flat)
    await rule(world, 25, 1, "step_fee", method="marginal", brackets=json.dumps(steps), country="QA")


LIST = CHARGES + "?country=QA&today=2026-06-01"
CASES += [
    Case("the register", LIST, before=versions, check=lambda body: body["total"] == 5),
    Case("the register, a page", LIST + "&offset=1&limit=2", before=versions, check=lambda body: len(body["items"]) == 2),
    Case("the register, searched", LIST + "&search=SITE", before=versions, check=lambda body: body["total"] == 1),
    Case("the register, beyond the end", LIST + "&offset=50", before=versions),
    Case("the register of every country", CHARGES),
    Case("the register, a viewer", LIST, who="viewer", before=versions),
    Case("the register without the permission", LIST, who="nobody", expect=403),
    Case("the register, a limit too large", CHARGES + "?limit=501", expect=422, by="python"),
]

# Writes.

NEW = {
    "country": " qa ",
    "base": "contract_value",
    "currency": "qar",
    "valid_from": "2026-01-01",
    "charge_name": " Permit Fee ",
    "method": "flat",
    "rate_pct": "1.50",
    "minimum": 10,
}
RULES = "/api/v1/local-charges/rules/"
WAITING, FULL = RULES + ID.format(2201), RULES + ID.format(2501)


def post(name: str, path: str, body: dict[str, object] | None = None, expect: int = 200, **how: object) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, **how)


CASES += [
    post("a charge is entered", CHARGES, NEW, 201, leaves={"INSERT oe_local_charges_rule": 1}),
    post(
        "a charge with brackets",
        CHARGES,
        NEW
        | {
            "method": "marginal",
            "rate_pct": None,
            "minimum": None,
            "brackets": [{"up_to": 1000.5, "rate_pct": "0.50"}, {"rate_pct": 2}],
            "exemptions": [" social housing "],
            "region": " Zone A ",
            "source_url": "https://example.org/law",
        },
        201,
    ),
    post("a charge is entered twice", CHARGES, NEW, 201, again=201),
    post("a charge with a figure of another method", CHARGES, NEW | {"fixed_amount": 1}, 422, by="python"),
    post("a charge that ends before it starts", CHARGES, NEW | {"valid_until": "2025-01-01"}, 422, by="python"),
    post("a charge without a name", CHARGES, NEW | {"charge_name": " "}, 422, by="python"),
    post("a charge, by a viewer", CHARGES, NEW, 403, who="viewer"),
    post("a review", WAITING + "/review", before=versions, leaves={"UPDATE oe_local_charges_rule": 1}),
    post("a review, twice", WAITING + "/review", before=versions, again=409),
    post("a review, at once", WAITING + "/review", before=versions, together=3, statuses=(200, 409)),
    post("a review of brackets without a source", FULL + "/review", expect=409, before=versions),
    post("a review of two rules for one day", RULES + ID.format(2301) + "/review", expect=409, before=versions),
    post("a review of a reviewed one", RULES + ID.format(2101) + "/review", expect=409, before=versions),
    post("a review, German", FULL + "/review", expect=409, before=versions, headers={"Accept-Language": "de"},
        who="manager"),  # fmt: skip
    post("a review of an unknown charge", RULES + ID.format(9999) + "/review", expect=404),
    post("a review, by a viewer", WAITING + "/review", expect=403, who="viewer", before=versions),
    post(
        "a withdrawal",
        WAITING + "/withdraw",
        {"reason": " no longer levied "},
        before=versions,
        leaves={"UPDATE oe_local_charges_rule": 1},
    ),
    post("a withdrawal, twice", WAITING + "/withdraw", {"reason": "done"}, before=versions, again=409),
    post(
        "a withdrawal, at once",
        WAITING + "/withdraw",
        {"reason": "done"},
        before=versions,
        together=3,
        statuses=(200, 409),
    ),
    post("a withdrawal without a reason", WAITING + "/withdraw", {"reason": "no"}, 422, by="python"),
    post("a withdrawal of an unknown charge", RULES + ID.format(9999) + "/withdraw", {"reason": "gone"}, 404),
    post("a withdrawal, by a viewer", WAITING + "/withdraw", {"reason": "gone"}, 403, who="viewer", before=versions),
]

# Saved calculations.

SAVED_PATH = "/api/v1/local-charges/calculations/"


async def calculations(world: World) -> None:
    await versions(world)
    await world.db.execute(f"DELETE FROM {SAVED}")
    for at, project in enumerate(("shared", "shared", "foreign"), 1):
        charge = {"charge_code": "site_fee", "status": "reviewed", "rule_id": ID.format(2101), "amount": "25.00"}
        await world.add(
            SAVED,
            id=ID.format(8000 + at),
            project_id=world.projects[project],
            country="QA",
            region="",
            municipality="San Juan",
            on_date=date(2026, 6, at),
            currency="USD",
            bases='{"gross_receipts": "1000"}',
            exemptions="[]",
            charges=json.dumps([charge]),
            total=25,
            provisional_total=0,
            complete=at == 1,
            created_at=datetime(2026, 6, at, tzinfo=UTC),
        )


OF = SAVED_PATH + "?project_id={shared}"
CASES += [
    Case("saved calculations", OF, before=calculations, check=lambda body: body["total"] == 2),
    Case("saved calculations, a page", OF + "&offset=1&limit=1", before=calculations),
    Case("saved calculations, none", OF),
    Case("saved calculations, a viewer", OF, who="viewer", before=calculations),
    Case("saved calculations, a stranger", OF, who="stranger", expect=404, before=calculations),
    Case("saved calculations of another's project", SAVED_PATH + "?project_id={foreign}", expect=404),
    Case("saved calculations without the permission", OF, who="nobody", expect=403),
]
