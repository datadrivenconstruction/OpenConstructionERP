"""Preliminaries: the lines of a project, one line, the roll-up and the suggested labels."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World, at_once, removal_cases

TABLES = ["oe_preliminaries_item"]
ROOT = "/api/v1/preliminaries"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c2c2c2c2-0000-4000-8000-0000000000{:02}"
FIRST, FOREIGN = ID.format(0), ID.format(50)
UNKNOWN = ID.format(99)

BASE = {
    ROOT + "/items/": ROOT + "/items/?project_id={shared}",
    ROOT + "/items/{item_id}/": f"{ROOT}/items/{FIRST}/",
}

#: Label, category, type, rate, periods, fixed amount.
LINES = [
    ("Site office", "site_establishment", "time_related", "1250.5050", "12", "0"),
    ("Hoarding", "site_establishment", "fixed", "999", "9", "4500.0050"),
    ("Kran", "standing_plant", "time_related", "0.0050", "1", "0"),
    ("Half a cent", "  ", " FIXED ", "0", "0", "0.0050"),
    ("Unknown type", "", "weekly", "3.3333", "3.0001", "7"),
    ("", "welfare", "time_related", "0", "0", "0"),
    ("Large", "Zulage", "fixed", "0", "0", "99999999999999.9999"),
]


async def seed(world: World) -> None:
    for project, lines, first in (("shared", LINES, 0), ("foreign", LINES[:1], 50)):
        for order, (label, category, kind, rate, periods, fixed) in enumerate(lines):
            await world.add(
                "oe_preliminaries_item",
                id=ID.format(first + order),
                created_at=START + timedelta(minutes=order),
                updated_at=START,
                project_id=world.projects[project],
                label=label,
                category=category,
                item_type=kind,
                rate_per_period=Decimal(rate),
                periods=Decimal(periods),
                fixed_amount=Decimal(fixed),
                sort_order=order // 2,
            )
    world.objects |= {"item_id_shared": FIRST, "item_id_foreign": FOREIGN}
    for place in ("own", "company", "archived"):
        world.objects[f"item_id_{place}"] = await world.add(
            "oe_preliminaries_item",
            project_id=world.projects[place],
            label=place,
            category="",
            item_type="fixed",
            rate_per_period=Decimal("0"),
            periods=Decimal("0"),
            fixed_amount=Decimal("1"),
            sort_order=0,
        )


SUMMARY = ROOT + "/projects/{shared}/summary/"
CASES = [
    Case("the lines", ROOT + "/items/?project_id={shared}", check=lambda body: len(body) == len(LINES)),
    Case("the roll-up", SUMMARY, check=lambda body: body["item_count"] == len(LINES)),
    Case("another roll-up", SUMMARY.replace("shared", "foreign"), who="ben"),
    Case("one line", f"{ROOT}/items/{FIRST}/", check=lambda body: body["line_total"] == "15006.06"),
    Case("a fixed line", f"{ROOT}/items/{ID.format(1)}/", check=lambda body: body["line_total"] == "4500.01"),
    Case("an unknown type", f"{ROOT}/items/{ID.format(4)}/", check=lambda body: body["category"] == "general"),
    Case("someone else's line", f"{ROOT}/items/{FOREIGN}/", expect=404),
    Case("unknown line", f"{ROOT}/items/{UNKNOWN}/", expect=404, by="python"),
    Case("the suggestions", ROOT + "/starter-checklist/", check=lambda body: len(body["items"]) == 15),
]
EMPTY = [
    Case("no lines", ROOT + "/items/?project_id={shared}", check=lambda body: body == []),
    Case("an empty roll-up", SUMMARY, check=lambda body: (body["categories"], body["grand_total"]) == ([], "0.00")),
]


ONE = ROOT + "/items/{}/"
RECORDS = {"DELETE " + ROOT + "/items/{item_id}/": True}
ONCE = {"DELETE oe_preliminaries_item": 1}
CASES += removal_cases(ONE, FIRST, FOREIGN, ONCE)
CASES.append(at_once(ONE, FIRST, ONCE))
