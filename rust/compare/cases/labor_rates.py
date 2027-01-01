"""Templates of labour rates and the rate of a crew."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = ["oe_labor_rates_crew_member", "oe_labor_rates_oncost", "oe_labor_rates_template"]
TEMPLATES = "/api/v1/labor-rates/templates/"
CREWS = "/api/v1/labor-rates/crews/"
ID = "7d070000-0000-4000-8000-00000000000{}"
FULL, YEN, BARE, OF_BEN, OF_NOBODY = (ID.format(i) for i in range(1, 6))
CREW, IDLE, DINAR = (ID.format(i) for i in range(6, 9))
UNKNOWN = ID.format(9)
BASE = {TEMPLATES + "{template_id}": TEMPLATES + FULL, CREWS + "{crew_id}": CREWS + CREW}
READERS = {TEMPLATES + "{template_id}": Reader(("ann",), refused=404, by="rust")}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


BARE_FREE = ID.format(6)


async def holders(world: World) -> None:
    """A published cost item, a priced assembly and a template nothing uses."""
    plain = {"name": "template 6", "description": "", "base_wage": Decimal("1"), "currency": "EUR"}
    await world.add("oe_labor_rates_template", id=BARE_FREE, owner_id=world.people["ann"], created_at=START, **plain)
    await world.fill("oe_costs_item", code=f"LABOR-RATE-{BARE.replace('-', '')}-x", is_active=True)
    priced = json.dumps({"labor_rate_template_id": YEN})
    await world.fill("oe_assemblies_assembly", project_id=world.projects["mine"], is_active=True, metadata=priced)


async def seed(world: World) -> None:
    async def template(at: int, row: str, wage: str, currency: str, who: str | None = "ann", **values: Any) -> None:
        plain = {"name": f"template {at}", "description": "", "created_at": START + timedelta(minutes=at), **values}
        owner = world.people[who] if who else None
        money = {"base_wage": Decimal(wage), "currency": currency}
        await world.add("oe_labor_rates_template", id=row, owner_id=owner, **money, **plain)

    async def oncost(of: str, order: int, kind: str, value: str) -> None:
        cost = {"label": f"Zuschlag {order}", "kind": kind, "value": Decimal(value), "sort_order": order}
        await world.add("oe_labor_rates_oncost", template_id=of, **cost)

    async def member(crew: str, order: int, count: int, rate: str, currency: str = "EUR") -> None:
        row = {"trade": f"Maurer {order}", "count": count, "all_in_rate": Decimal(rate), "currency": currency}
        await world.add(
            "oe_labor_rates_crew_member", owner_id=world.people["ann"], crew_id=crew, sort_order=order, **row
        )

    await template(1, FULL, "20.125", "EUR", name="Maurer Köln", description="Тариф")
    await oncost(FULL, 3, "fixed", "1.005")
    await oncost(FULL, 1, "percentage", "21.75")
    await oncost(FULL, 2, "percentage", "-3.3333")
    await template(2, YEN, "2500.5", "JPY")
    await oncost(YEN, 1, "percentage", "10.05")
    await template(3, BARE, "0", "")
    await template(4, OF_BEN, "31.4", "BHD", "ben")
    await oncost(OF_BEN, 1, "percentage", "12.34")
    await template(5, OF_NOBODY, "1", "EUR", None)
    await member(CREW, 2, 3, "33.335")
    await member(CREW, 1, 1, "45.5", "")
    await member(CREW, 3, 0, "12")
    await member(IDLE, 1, 0, "12.5", "JPY")
    await member(DINAR, 1, 3, "10.12345", "BHD")
    await member(DINAR, 2, 4, "9", "BHD")
    await holders(world)


MEMBERS = "oe_labor_rates_crew_member"


def gone(what: str, crew: str = CREW, count: int = 3, **how: Any) -> Case:
    """A crew removed. Python answers 204 also when nothing was there to remove."""
    how.setdefault("leaves", {f"DELETE {MEMBERS}": count} if count else {})
    return Case(what, CREWS + crew, method="DELETE", expect=204, **how)


WRITES = [
    gone("a crew removed"),
    gone("an idle crew removed", IDLE, 1),
    gone("a crew of somebody else removed", count=0, who="ben"),
    gone("a crew of somebody else removed by an administrator", who="admin"),
    gone("an unknown crew removed", UNKNOWN, 0),
    gone("a crew removed twice", again=204),
    gone("a crew removed four times at once", together=4),
]

NOBODY = {"headcount": 0, "total_cost_per_hour": "0.00", "blended_hourly_rate": "0.00", "members": []}
EMPTY = [Case("no templates", TEMPLATES, check=lambda body: body == [])]
CASES = [
    Case(
        "the own templates, newest first",
        TEMPLATES,
        check=lambda body: [row["name"] for row in body] == ["template 3", "template 2", "Maurer Köln", "template 6"],
    ),
    Case("templates of everybody", TEMPLATES, who="admin", check=lambda body: len(body) == 6),
    Case("templates of a reader", TEMPLATES, who="viewer", check=lambda body: body == []),
    Case(
        "a template",
        TEMPLATES + FULL,
        check=lambda body: (
            [row["sort_order"] for row in body["components"]] == [1, 2, 3] and body["base_wage"] == "20.1250"
        ),
    ),
    Case("a template in yen", TEMPLATES + YEN, check=lambda body: "." not in body["all_in_rate"]),
    Case("a template without anything", TEMPLATES + BARE, check=lambda body: body["components"] == []),
    Case("a template of somebody else", TEMPLATES + OF_BEN, expect=404),
    Case("a template of somebody else, administrator", TEMPLATES + OF_BEN, who="admin"),
    Case("a template of nobody", TEMPLATES + OF_NOBODY, expect=404),
    Case("an unknown template", TEMPLATES + UNKNOWN, expect=404),
    Case("a template id that is none", TEMPLATES + "nothing", expect=0, by="python"),
    Case("a crew", CREWS + CREW, check=lambda body: body["headcount"] == 4 and body["currency"] == "EUR"),
    Case("an idle crew", CREWS + IDLE, check=lambda body: body["headcount"] == 0 and len(body["members"]) == 1),
    Case("a crew in dinar", CREWS + DINAR, check=lambda body: len(body["blended_hourly_rate"].partition(".")[2]) == 3),
    Case("a crew of somebody else", CREWS + CREW, who="ben", check=lambda body: NOBODY.items() <= body.items()),
    Case(
        "a crew of somebody else, administrator", CREWS + CREW, who="admin", check=lambda body: body["headcount"] == 4
    ),
    *WRITES,
]

# Writes.

GONE = {"DELETE oe_labor_rates_template": 1}


def drop(name: str, template: str, expect: int = 204, leaves: dict | None = None, **how: Any) -> Case:
    return Case(name, TEMPLATES + template, method="DELETE", expect=expect, leaves=leaves or {}, **how)


CASES += [
    drop("a template removed with its components", FULL, leaves={**GONE, "DELETE oe_labor_rates_oncost": 3}),
    drop("a template removed twice", BARE_FREE, leaves=GONE, again=404),
    drop("a template of somebody else removed", OF_BEN, 404),
    drop("a template of somebody else removed by an administrator", OF_NOBODY, leaves=GONE, who="admin"),
    drop("a template a cost item was published from", BARE, 409, by="python"),
    drop("a template an assembly is priced with", YEN, 409, by="python"),
    drop("an unknown template removed", UNKNOWN, 404),
]


def computed(name: str, body: dict, expect: int = 200, by: str = "rust") -> Case:
    path = "/api/v1/labor-rates/compute"
    return Case(name, path, method="POST", body=body, expect=expect, by=by, leaves={})


ON_COSTS = [
    {"label": " Lohnnebenkosten ", "value": "83.5"},
    {"label": "Auslöse", "kind": "fixed", "value": 4.75},
    {"label": "Abzug", "value": "-1.23456"},
]
GANG = [
    {"trade": "Maurer", "count": 3, "all_in_rate": "48.125"},
    {"trade": "Helfer", "count": 0, "all_in_rate": 30},
    {"trade": "Polier", "all_in_rate": "61.00005"},
]
CASES += [
    computed("nothing sent", {}),
    computed("a wage with on-costs", {"base_wage": "22.50", "currency": "EUR", "components": ON_COSTS}),
    computed("a wage in yen", {"base_wage": 2250.55, "currency": "jpy", "components": ON_COSTS}),
    computed("a wage in dinars with a crew", {"base_wage": "3.1415", "currency": "KWD", "crew": GANG}),
    computed("a crew without heads", {"crew": [{"trade": "Niemand", "count": 0}]}),
    computed("a label missing", {"components": [{"value": "1"}]}, 422, "python"),
    computed("a kind unknown", {"components": [{"label": "x", "kind": "other"}]}, 422, "python"),
    computed("a long currency", {"currency": "EURO"}, 422, "python"),
    computed("fewer than nobody", {"crew": [{"trade": "x", "count": -1}]}, 422, "python"),
]
