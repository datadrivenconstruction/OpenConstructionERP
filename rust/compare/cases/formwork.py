"""Cases for formwork: the catalogue, the assignments, their pours and the totals."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

API = "/api/v1/formwork"
ID = "f0f00000-0000-4000-8000-{:012}"
WALL, SLAB, TIMBER, IDLE = (ID.format(i) for i in range(1, 5))
MAIN, HIRED, TIED, FOREIGN, BARE = (ID.format(i) for i in range(10, 15))
SPARE, NOWHERE = ID.format(5), ID.format(99)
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
    await system(SLAB, "Deckentisch", "slab", material="aluminium", rate_basis="hire_per_use", currency="eur")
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

    # Something to change in every project the standard cases ask about.
    await system(SPARE, "Zusatzschalung", "custom")
    world.objects |= {"assignment_id_shared": MAIN, "assignment_id_foreign": FOREIGN, "line_id_shared": ID.format(20)}
    for at, project in enumerate(("own", "company", "archived", "foreign")):
        if project != "foreign":
            world.objects[f"assignment_id_{project}"] = ID.format(30 + at)
            await assignment(ID.format(30 + at), project, SPARE, 10 + at)
        world.objects[f"line_id_{project}"] = ID.format(40 + at)
        await world.add(
            "oe_formwork_schedule_line", id=ID.format(40 + at), pour_no=1, level_label="", area_m2=Decimal("10.00"),
            assignment_id=world.objects[f"assignment_id_{project}"], project_id=world.projects[project],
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
    "DELETE " + API + "/systems/{system_id}": f"{API}/systems/{IDLE}",
    API + "/systems/{system_id}": f"{API}/systems/{WALL}",
    API + "/systems/{system_id}/usage": f"{API}/systems/{WALL}/usage",
    API + "/assignments/{assignment_id}": f"{API}/assignments/{MAIN}",
    API + "/assignments/{assignment_id}/cycle": f"{API}/assignments/{MAIN}/cycle",
    API + "/assignments/{assignment_id}/schedule-lines/": f"{API}/assignments/{MAIN}/schedule-lines/",
}

SYSTEMS = f"{API}/systems/"
SYSTEM = SYSTEMS + "{system_id}"
ASSIGNMENTS = f"{API}/assignments/"
ASSIGNMENT = ASSIGNMENTS + "{assignment_id}"
POURS = ASSIGNMENT + "/schedule-lines/"
POUR = API + "/schedule-lines/{line_id}"
REPRICE = f"{API}/reprice"

# Python writes the sent fields and the computed amounts one after the other.
IN_STEPS = {"PATCH " + ASSIGNMENT}

RECORDS = {
    "PATCH " + ASSIGNMENT: True,
    "DELETE " + ASSIGNMENT: True,
    "POST " + POURS: True,
    "PATCH " + POUR: True,
    "DELETE " + POUR: True,
}

BODY = {
    "POST " + SYSTEMS: {"name": "Neue Schalung"},
    "PATCH " + SYSTEM: {"notes": "x"},
    "POST " + SYSTEMS + "compare": {"area_m2": "100"},
    "POST " + ASSIGNMENTS: {"project_id": "{project_id}", "formwork_system_id": WALL, "area_m2": "10"},
    "PATCH " + ASSIGNMENT: {"notes": "x"},
    "POST " + POURS: {"pour_no": 9},
    "PATCH " + POUR: {"level_label": "x"},
}

ASSIGNED = "oe_formwork_assignment"
SYSTEM_ROWS = "oe_formwork_system"
POURED = "oe_formwork_schedule_line"


def write(method: str, name: str, path: str, body: Any, expect: int, rows: dict[str, int], **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


def catalogue(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return write("POST", f"new system: {name}", SYSTEMS, body, expect, {f"INSERT {SYSTEM_ROWS}": 1}, **how)


def restate(name: str, body: Any, assignments: int = 0, expect: int = 200, key: str = WALL, **how: Any) -> Case:
    rows = {f"UPDATE {SYSTEM_ROWS}": 1} | ({f"UPDATE {ASSIGNED}": assignments} if assignments else {})
    how.setdefault("who", "manager")
    return write("PATCH", f"system: {name}", SYSTEMS + key, body, expect, rows, **how)


def again_priced(name: str, key: str, assignments: int, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    rows = {f"UPDATE {ASSIGNED}": assignments} if assignments else {}
    return write("POST", f"reprice system: {name}", SYSTEMS + key + "/reprice", None, expect, rows, **how)


def discard(name: str, key: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return write("DELETE", f"delete system: {name}", SYSTEMS + key, None, expect, {f"DELETE {SYSTEM_ROWS}": 1}, **how)


def compare(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return write("POST", f"compare: {name}", SYSTEMS + "compare", body, expect, {}, **how)


def assign(name: str, expect: int = 201, **values: Any) -> Case:
    told = ("who", "again", "together", "by", "check", "headers", "leaves", "statuses")
    how = {key: values.pop(key) for key in told if key in values}
    body = {"project_id": "{shared}", "formwork_system_id": WALL, **values}
    return write("POST", f"assign: {name}", ASSIGNMENTS, body, expect, {f"INSERT {ASSIGNED}": 1}, **how)


def amend(name: str, body: Any, expect: int = 200, key: str = MAIN, **how: Any) -> Case:
    return write("PATCH", f"assignment: {name}", ASSIGNMENTS + key, body, expect, {f"UPDATE {ASSIGNED}": 1}, **how)


def withdraw(name: str, key: str, expect: int = 204, pours: int = 4, **how: Any) -> Case:
    rows = {f"DELETE {ASSIGNED}": 1} | ({f"DELETE {POURED}": pours} if pours else {})
    return write("DELETE", f"delete assignment: {name}", ASSIGNMENTS + key, None, expect, rows, **how)


def pour(name: str, body: Any, expect: int = 201, key: str = MAIN, **how: Any) -> Case:
    path = ASSIGNMENTS + key + "/schedule-lines/"
    return write("POST", f"new pour: {name}", path, body, expect, {f"INSERT {POURED}": 1}, **how)


def repour(name: str, body: Any, expect: int = 200, key: str = ID.format(20), **how: Any) -> Case:
    path = API + "/schedule-lines/" + key
    return write("PATCH", f"pour: {name}", path, body, expect, {f"UPDATE {POURED}": 1}, **how)


def unpour(name: str, key: str, expect: int = 204, **how: Any) -> Case:
    path = API + "/schedule-lines/" + key
    return write("DELETE", f"delete pour: {name}", path, None, expect, {f"DELETE {POURED}": 1}, **how)


def whole_project(name: str, project: str, assignments: int, expect: int = 200, **how: Any) -> Case:
    path = f"{REPRICE}?project_id={project}"
    rows = {f"UPDATE {ASSIGNED}": assignments} if assignments else {}
    return write("POST", f"reprice project: {name}", path, None, expect, rows, **how)


WRITES = [
    catalogue("a name is enough", {"name": "  Kurz  "}, check=lambda body: body["unit_rate"] == "0"),
    catalogue(
        "everything",
        {
            "name": "Voll",
            "system_type": " slab ",
            "supplier": " L ",
            "material": "timber",
            "reuses_max": 7,
            "unit_rate": "12.345",
            "erect_strike_rate": 3,
            "strip_time_days": 0,
            "rate_basis": "subcontract",
            "typical_reuses": 5,
            "cycle_days": 2.5,
            "currency": " CHF ",
            "notes": "  n ",
            "tenant_id": NOWHERE,
            "colour": "red",
        },
    ),
    catalogue("no name", {"system_type": "wall"}, 422, by="python"),
    catalogue("a type that is none", {"name": "x", "system_type": "roof"}, 422, by="python"),
    catalogue("a negative rate", {"name": "x", "unit_rate": -1}, 422, by="python"),
    catalogue("an editor", {"name": "x"}, 403, who="ann"),
    catalogue("twice", {"name": "Zwei"}, again=201, leaves={f"INSERT {SYSTEM_ROWS}": 2}),
    restate("a dearer panel", {"unit_rate": "130"}, 2),
    restate("fewer reuses", {"reuses_max": 2}, 2),
    restate("the same name", {"name": "Wandschalung groß"}),
    restate("cleared", {"supplier": None, "notes": None, "typical_reuses": None}),
    restate("nothing", {}, leaves={}),
    restate("a null name", {"name": None}, expect=422),
    restate("two nulls", {"currency": None, "material": None}, expect=422),
    restate("unknown", {"name": "x"}, expect=404, key=NOWHERE),
    restate("unknown with a null", {"name": None}, expect=404, key=NOWHERE),
    restate(
        "four at once", {"unit_rate": "130"}, together=4, leaves={f"UPDATE {SYSTEM_ROWS}": 1, f"UPDATE {ASSIGNED}": 2}
    ),
    again_priced("as stored", WALL, 0),
    again_priced("hired", SLAB, 2),
    again_priced("unused", IDLE, 0),
    again_priced("unknown", NOWHERE, 0, 404),
    again_priced("twice", SLAB, 2, again=200),
    discard("an idle one", IDLE),
    discard("one in use", WALL, 409),
    discard("unknown", NOWHERE, 404),
    discard("twice", IDLE, again=404),
    compare("plain", {"area_m2": "100"}),
    compare("many reuses", {"area_m2": 33.33, "reuse_count": 200, "waste_pct": "0"}),
    compare("walls", {"area_m2": "0", "system_type": "wall", "reuse_count": 41}),
    compare("none of the type", {"area_m2": 1, "system_type": "tunnel"}),
    compare("no area", {}, 422, by="python"),
    assign("plain", area_m2="10", reuse_count=2, check=lambda body: body["computed_total"] == "815.00"),
    assign("defaults", check=lambda body: (body["area_m2"], body["waste_pct"]) == ("0", "5.00")),
    assign("everything", area_m2=12.5, waste_pct=100, boq_position_id=NOWHERE, notes=" n ", tenant_id=NOWHERE),
    assign("hired", formwork_system_id=SLAB, area_m2="100.05", reuse_count=50, waste_pct="7.5"),
    assign("too many reuses", 422, reuse_count=101),
    assign("no such system", 404, formwork_system_id=NOWHERE),
    assign("a foreign project", 404, project_id="{foreign}"),
    assign("a negative area", 422, area_m2="-1", by="python"),
    assign("twice", again=201, leaves={f"INSERT {ASSIGNED}": 2}),
    amend("smaller", {"area_m2": "100"}, check=lambda body: body["computed_total"] == "6150.00"),
    amend("the same area", {"area_m2": "300"}, leaves={}),
    amend("nothing", {}, leaves={}),
    amend("notes cleared", {"notes": None, "boq_position_id": NOWHERE}),
    amend("another system", {"formwork_system_id": SLAB, "reuse_count": 9, "waste_pct": 0}),
    amend("priced anew", {}, key=HIRED),
    amend("no such system", {"formwork_system_id": NOWHERE}, 500, by="python"),
    amend("too many reuses", {"reuse_count": 101}, 422),
    amend("a null area", {"area_m2": None}, 422),
    amend("unknown", {"notes": "x"}, 404, key=NOWHERE),
    amend("of a foreign project", {"notes": "x"}, 404, key=FOREIGN),
    amend("four at once", {"area_m2": "1"}, together=4),
    withdraw("with its pours", MAIN),
    withdraw("without pours", TIED, pours=0),
    withdraw("of a foreign project", FOREIGN, 404),
    withdraw("unknown", NOWHERE, 404),
    withdraw("twice", MAIN, again=404),
    pour("plain", {}, check=lambda body: (body["pour_no"], body["area_m2"]) == (1, "0")),
    pour(
        "everything", {"pour_no": 5, "pour_date": "2026-05-01", "level_label": " L5 ", "area_m2": 7.125, "notes": "n"}
    ),
    pour("under a foreign assignment", {}, 404, key=FOREIGN),
    pour("under none", {}, 404, key=NOWHERE),
    pour("a day that is none", {"pour_date": "2026-02-30"}, 422, by="python"),
    pour("twice", {"pour_no": 6}, again=201, leaves={f"INSERT {POURED}": 2}),
    repour("moved", {"pour_no": 7, "pour_date": "2026-06-01", "area_m2": "1", "notes": "n"}),
    repour("no day", {"pour_date": None}),
    repour("the same label", {"level_label": "level 0", "area_m2": 100}, leaves={}),
    repour("a null number", {"pour_no": None}, 422),
    repour("of a foreign project", {"notes": "x"}, 404, key=ID.format(43)),
    repour("unknown", {"notes": "x"}, 404, key=NOWHERE),
    unpour("one", ID.format(20)),
    unpour("of a foreign project", ID.format(43), 404),
    unpour("unknown", NOWHERE, 404),
    unpour("twice", ID.format(20), again=404),
    whole_project("priced anew", "{shared}", 2, check=lambda body: (body["repriced"], body["unchanged"]) == (2, 1)),
    whole_project("foreign", "{foreign}", 0, 404),
    whole_project("twice", "{shared}", 2, again=200),
    whole_project("four at once", "{shared}", 2, together=4, statuses=(200,)),
]

CASES += WRITES

# Python changes the row once for what was sent and once for what follows from it.
IN_STEPS = {"PATCH /api/v1/formwork/assignments/{assignment_id}"}

async def doubtful(world: World) -> None:
    """A tied assignment that breaks every rule of its own, and a bill line that two of them charge."""
    await world.db.execute(
        "UPDATE oe_formwork_system SET erect_strike_rate = 0, reuses_max = 4, strip_time_days = 9 WHERE id = $1", TIMBER
    )
    await world.db.execute(
        "UPDATE oe_formwork_assignment SET reuse_count = 5, waste_pct = 15.5, notes = ' «Kante» ' WHERE id = $1", TIED
    )
    await world.db.execute(
        "UPDATE oe_formwork_assignment SET boq_position_id = $2 WHERE id = ANY($1)", [MAIN, HIRED], NOWHERE
    )
    for at, (number, day) in enumerate(((1, 1), (1, 3), (2, 20))):
        await world.add(
            "oe_formwork_schedule_line", id=ID.format(50 + at), assignment_id=TIED, pour_no=number, level_label="",
            project_id=world.projects["shared"], pour_date=date(2026, 4, day), area_m2=Decimal("20.00"),
        )  # fmt: skip


def checked(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case("rules, " + name, API + path, method="POST", expect=expect, leaves={}, **how)


def broken(status: str, *rules: str) -> Any:
    wanted = ["formwork." + rule for rule in rules]
    return lambda body: body["status"] == status and [one["rule_id"] for one in body["findings"]] == wanted


ONE = "/assignments/{}/validate"
BASE[f"POST {API}/assignments/{{assignment_id}}/validate"] = API + ONE.format(MAIN)
CASES += [
    checked("an assignment", ONE.format(MAIN)),
    checked("hired panels", ONE.format(HIRED)),
    checked(
        "everything wrong",
        ONE.format(TIED),
        before=doubtful, borrowed=True,
        check=broken(
            "errors",
            "rate_present",
            "reuse_within_limit",
            "reuse_supported_by_schedule",
            "schedule_area_matches",
            "pour_numbers_unique",
            "strip_time_respected",
            "waste_within_band",
            "boq_position_linked",
        ),
    ),
    checked("everything wrong, German", ONE.format(TIED), before=doubtful, borrowed=True, headers={"Accept-Language": "de"}),
    checked("everything wrong, another locale asked for", ONE.format(TIED) + "?locale=fr", before=doubtful, borrowed=True),
    checked("linked", ONE.format(MAIN), before=doubtful, borrowed=True),
    checked("no area", ONE.format(BARE), check=broken("info", "boq_position_linked")),
    checked("someone else's", ONE.format(FOREIGN), 404),
    checked("unknown", ONE.format(NOWHERE), 404, by="python"),
    checked("a project", "/validate?project_id={shared}", check=broken("errors", "currency_consistent")),
    checked(
        "a project with a line charged twice",
        "/validate?project_id={shared}",
        before=doubtful, borrowed=True,
        check=broken("errors", "currency_consistent", "boq_position_unique"),
    ),
    checked("a project in one currency", "/validate?project_id={mine}", check=broken("passed")),
    checked("a foreign project", "/validate?project_id={foreign}", 404),
]
EMPTY.append(
    checked(
        "a project without formwork", "/validate?project_id={shared}", check=lambda body: body["status"] == "skipped"
    )
)
