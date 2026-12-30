"""Capital plans: the order of plans, envelopes and scenarios, and amounts with their digits."""

from datetime import UTC, datetime
from decimal import Decimal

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
            await world.add(
                "oe_capital_plan_scenario",
                plan_id=plan,
                name=title,
                is_baseline=baseline,
                notes="Zeile\nzwei" if baseline else "",
                created_at=at(day),
            )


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
    Case("too many scenarios", one("scenarios/?limit=501"), expect=422, by="python"),
]
