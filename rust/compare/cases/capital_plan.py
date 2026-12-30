"""Capital plans: the order of plans, envelopes, scenarios and items, and amounts with their digits."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_capital_plan_item",
    "oe_capital_plan_scenario",
    "oe_capital_plan_envelope",
    "oe_capital_plan",
]
PLANS = "/api/v1/capital-plan/plans/"
NOBODY = "00000000-0000-4000-8000-000000000000"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    for i, (name, start) in enumerate((("Schulen", 2027), ("Brücken", 2027), ("Depot", 2031))):
        plan = await world.add(
            "oe_capital_plan",
            name=name,
            currency="EUR",
            start_year=start,
            horizon_years=5 + i,
            created_by=world.people["ann"] if i else None,
            created_at=at(1 + i),
            metadata='{"b": 1, "a": [1.5, null]}' if i else "{}",
        )
        if i:
            continue
        world.objects["plan"] = plan
        for year, label, amount in ((2028, "", "0"), (2027, "Zuschuss", "1250000.5"), (2027, "", "999999999999.99")):
            await world.add("oe_capital_plan_envelope", plan_id=plan, year=year, label=label, amount=Decimal(amount))
        for day, baseline, title in ((3, False, "Sparen"), (4, True, "Basis"), (5, False, "Ausbau")):
            world.objects[title] = await world.add(
                "oe_capital_plan_scenario",
                plan_id=plan,
                name=title,
                is_baseline=baseline,
                notes="Zeile\nzwei" if baseline else "",
                created_at=at(day),
            )
        for number, (project, priority, year, phasing, score) in enumerate(
            (
                (None, 2, 2028, '["100.00", "0.5", "1E+2"]', None),
                ("shared", 2, 2027, "[]", 80),
                ("mine", 1, 2029, '["12.340"]', 0),
                ("foreign", 1, 2027, "[]", None),
                ("company", 3, 2027, "[]", None),
                ("archived", 3, 2027, "[]", None),
            )
        ):
            await world.add(
                "oe_capital_plan_item",
                scenario_id=world.objects["Basis" if number else "Ausbau"],
                project_id=world.projects[project] if project else None,
                title=f"Maßnahme {number}",
                priority=priority,
                start_year=year,
                duration_years=1 + number,
                total_cost=Decimal("1234567.8"),
                phasing_json=phasing,
                status="proposed",
                score=score,
            )
        await world.add(
            "oe_capital_plan_item",
            scenario_id=world.objects["Basis"],
            project_id=None,
            title="Ohne Projekt",
            priority=2,
            start_year=2027,
            duration_years=2,
            total_cost=Decimal("0"),
            phasing_json='["100.00", "0.5"]',
            status="funded",
        )


ITEMS = "/api/v1/capital-plan/scenarios/{Basis}/items/"


def titles(*numbers: int) -> Callable[[Any], bool]:
    """The numbered items of the scenario, and the one without a project."""
    wanted = {f"Maßnahme {number}" for number in numbers} | {"Ohne Projekt"}
    return lambda body: {row["title"] for row in body["items"]} == wanted and body["total"] == len(wanted)


def one(tail: str = "") -> str:
    return PLANS + "{plan}/" + tail


EMPTY = [
    Case("no envelopes", PLANS + NOBODY + "/envelopes/", expect=404, by="python"),
]
CASES = [
    Case("plans", PLANS),
    Case("plans from the second", PLANS + "?offset=1&limit=1", check=lambda body: body["total"] == 3),
    Case("plans of a node", PLANS + "?node_id=" + NOBODY, expect=0, by="python"),
    Case("one plan", one()),
    Case("no such plan", PLANS + NOBODY + "/", expect=404, by="python"),
    Case("envelopes", one("envelopes/"), check=lambda body: body["total"] == 3),
    Case("envelopes past the end", one("envelopes/?offset=9")),
    Case("scenarios", one("scenarios/")),
    Case("scenarios, one", one("scenarios/?limit=1")),
    Case("items", ITEMS, check=titles(1, 2)),
    Case("items, administrator", ITEMS, who="admin", check=titles(1, 2, 3, 4, 5)),
    Case("items, colleague of the company", ITEMS, who="clerk"),
    Case("items, no project at all", ITEMS, who="stranger", check=titles()),
    Case("items, second", ITEMS + "?offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("items, none", ITEMS.replace("Basis", "Sparen"), check=lambda body: body["total"] == 0),
    Case("items with a share Python writes another way", ITEMS.replace("Basis", "Ausbau"), by="python"),
    Case("items of no scenario", ITEMS.replace("{Basis}", NOBODY), expect=404, by="python"),
    Case("too many items", ITEMS + "?limit=5001", expect=422, by="python"),
    Case("too many scenarios", one("scenarios/?limit=501"), expect=422, by="python"),
]
