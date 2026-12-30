"""Cases for formwork: the catalogue, the assignments, their pours and the totals."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/formwork"
ID = "f0f00000-0000-4000-8000-{:012}"
WALL, SLAB, TIMBER, IDLE = (ID.format(i) for i in range(1, 5))
MAIN, HIRED, TIED, FOREIGN, BARE = (ID.format(i) for i in range(10, 15))
START = datetime(2026, 3, 2, 9, 15, tzinfo=UTC)

TABLES = ["oe_formwork_schedule_line", "oe_formwork_assignment", "oe_formwork_system"]


async def seed(world: World) -> None:
    async def system(key: str, name: str, system_type: str, **values: object) -> None:
        row = {
            "id": key, "name": name, "system_type": system_type, "material": "steel", "reuses_max": 100,
            "unit_rate": Decimal("120.00"), "erect_strike_rate": Decimal("18.50"), "strip_time_days": 3,
            "rate_basis": "purchase", "cycle_days": Decimal("3.50"), "currency": "EUR",
        }  # fmt: skip
        await world.add("oe_formwork_system", **row | values)

    await system(WALL, "Wandschalung groß", "wall", supplier="Lieferant A", typical_reuses=40, notes="«Rahmen»")
    await system(SLAB, "Deckentisch", "slab", material="aluminium", rate_basis="hire_per_use", currency=" eur ")
    await system(TIMBER, "Brettschalung", "beam", material="timber", currency="CHF", unit_rate=Decimal("0.00"))
    await system(IDLE, "Nie benutzt", "wall", currency="")

    async def assignment(key: str, project: str, of: str, minutes: int, **values: object) -> None:
        row = {
            "id": key, "project_id": world.projects[project], "formwork_system_id": of,
            "area_m2": Decimal("300.00"), "reuse_count": 3, "waste_pct": Decimal("7.50"),
            "computed_unit_cost": Decimal("61.50"), "material_unit_cost": Decimal("43.00"),
            "labour_unit_cost": Decimal("18.50"), "computed_total": Decimal("18450.00"),
            "created_at": START + timedelta(minutes=minutes),
        }  # fmt: skip
        await world.add("oe_formwork_assignment", **row | values)

    await assignment(MAIN, "shared", WALL, 1, notes="Ebene 2")
    await assignment(HIRED, "shared", SLAB, 2, area_m2=Decimal("100.05"), computed_total=Decimal("0.00"))
    await assignment(TIED, "shared", TIMBER, 3, area_m2=Decimal("33.33"), computed_total=Decimal("18450.00"),
                     waste_pct=Decimal("0.00"), material_unit_cost=Decimal("0.15"))  # fmt: skip
    await assignment(FOREIGN, "foreign", WALL, 4)
    await assignment(BARE, "mine", SLAB, 5, area_m2=Decimal("0.00"), computed_total=Decimal("0.00"))

    pours = [
        (MAIN, 2, date(2026, 3, 4), "100.00"),
        (MAIN, 1, date(2026, 3, 2), "150.00"),
        (MAIN, 3, None, "50.00"),
        (MAIN, 4, date(2026, 3, 20), "0.00"),
        (HIRED, 1, None, "33.35"),
        (HIRED, 1, date(2026, 3, 2), "33.35"),
        (HIRED, 2, date(2026, 3, 1), "33.35"),
    ]
    for at, (under, number, day, area) in enumerate(pours):
        await world.add(
            "oe_formwork_schedule_line", id=ID.format(20 + at), assignment_id=under, pour_no=number,
            project_id=world.projects["shared"], pour_date=day, level_label=f"level {at}", area_m2=Decimal(area),
        )  # fmt: skip


EMPTY = [
    Case("no assignments", f"{API}/assignments/?project_id={{shared}}", check=lambda body: body == []),
    Case("no totals", f"{API}/summary?project_id={{shared}}", check=lambda body: body["assignment_count"] == 0),
]

CASES = [
    Case("systems", f"{API}/systems/", check=lambda body: len(body) >= 4),
    Case("systems of a type", f"{API}/systems/?system_type=wall&material=steel"),
    Case("systems of a supplier", f"{API}/systems/?supplier=Lieferant%20A"),
    Case("systems, empty filter", f"{API}/systems/?system_type="),
    Case("systems, a page", f"{API}/systems/?offset=1&limit=2"),
    Case("systems, too many", f"{API}/systems/?limit=501", expect=422, by="python"),
    Case("a system", f"{API}/systems/{WALL}"),
    Case("no system", f"{API}/systems/{ID.format(99)}", expect=404, by="python"),
    Case("use of a system", f"{API}/systems/{WALL}/usage", check=lambda body: body["assignment_count"] == 2),
    Case("use of an idle system", f"{API}/systems/{IDLE}/usage", check=lambda body: body["total_cost"] == "0.00"),
    Case("assignments", f"{API}/assignments/?project_id={{shared}}", check=lambda body: len(body) == 3),
    Case("assignments, a page", f"{API}/assignments/?project_id={{shared}}&offset=1&limit=1"),
    Case("assignments, someone else's", f"{API}/assignments/?project_id={{foreign}}", expect=404),
    Case("an assignment", f"{API}/assignments/{MAIN}"),
    Case("an assignment, someone else's", f"{API}/assignments/{FOREIGN}", expect=404),
    Case("no assignment", f"{API}/assignments/{ID.format(99)}", expect=404, by="python"),
    *[
        Case(f"cycle of {name}", f"{API}/assignments/{key}/cycle")
        for name, key in (("the wall", MAIN), ("the slab", HIRED), ("no pours", TIED), ("nothing", BARE))
    ],
    Case("cycle, someone else's", f"{API}/assignments/{FOREIGN}/cycle", expect=404),
    Case("pours", f"{API}/assignments/{MAIN}/schedule-lines/", check=lambda body: len(body) == 4),
    Case("pours of none", f"{API}/assignments/{TIED}/schedule-lines/"),
    Case("pours, someone else's", f"{API}/assignments/{FOREIGN}/schedule-lines/", expect=404),
    Case("totals", f"{API}/summary?project_id={{shared}}", check=lambda body: body["currency_mixed"]),
    Case("totals of no area", f"{API}/summary?project_id={{mine}}"),
    Case("totals, one currency", f"{API}/summary?project_id={{foreign}}", who="clerk"),
    Case("totals, someone else's", f"{API}/summary?project_id={{foreign}}", expect=404),
]

BASE = {
    API + "/systems/{system_id}": f"{API}/systems/{WALL}",
    API + "/systems/{system_id}/usage": f"{API}/systems/{WALL}/usage",
    API + "/assignments/{assignment_id}": f"{API}/assignments/{MAIN}",
    API + "/assignments/{assignment_id}/cycle": f"{API}/assignments/{MAIN}/cycle",
    API + "/assignments/{assignment_id}/schedule-lines/": f"{API}/assignments/{MAIN}/schedule-lines/",
}
