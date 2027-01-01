"""Measurement book: the entries of a project and of one position."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, changed_rules

TABLES = ["oe_measurement_book_entry", "oe_boq_position", "oe_boq_boq"]
ROOT = "/api/v1/measurement-book/entries/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c3c3c3c3-0000-4000-8000-0000000000{:02}"
BILL, WALL, SLAB, FOREIGN_BILL, FOREIGN_WALL = (ID.format(i) for i in range(5))

BOOK = "/api/v1/measurement-book/"
POSITIONS, RUNNING, CHECKS = BOOK + "positions/", BOOK + "running-bill/", BOOK + "validation/"
OWN_BILL, PART, CHAPTER, LOOP, ROUND, PLAIN, BROKEN, CIRCLE, ODD = (ID.format(i) for i in range(10, 19))

ENTRY = ROOT + "{entry_id}"
CHECK = ENTRY + "/check"
PERCENT = POSITIONS + "{boq_position_id}/percent"
BASE = {
    "GET " + ROOT: ROOT + "?project_id={shared}",
    # The bodies below fit a record of every project.
    "PATCH " + ENTRY: ROOT + "{entry_id_shared}",
    "POST " + PERCENT: POSITIONS + "{boq_position_id_shared}/percent",
}
RECORDS = {ENTRY: True, CHECK: True}
BODY = {
    "POST " + ROOT: {
        "project_id": "{project_id}",
        "boq_position_id": "{position}",
        "entry_date": "2026-03-05",
        "length": "2.50",
        "breadth": 0.3,
        "number": 3,
    },
    ENTRY: {"location": " Achse B ", "direct_quantity": "3.5"},
    PERCENT: {"project_id": "{project_id}", "percent": 60},
    CHECK: {"status": "checked", "check_quantity": "3.25", "checked_by": "QS"},
}


async def bill(world: World, id: str, project: str) -> None:
    await world.add(
        "oe_boq_boq",
        id=id,
        project_id=world.projects[project],
        name="Measured",
        # A bill of a variation stays out of the bill register, which has cases of its own.
        variation_request_id=ID.format(90),
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )


async def position(world: World, id: str, of: str, order: int, **values: Any) -> None:
    row = {
        "ordinal": f"01.{order:02}",
        "description": "Wall",
        "unit": "m2",
        "quantity": "10",
        "unit_rate": "1",
        "total": "10",
        "classification": "{}",
        "source": "manual",
        "cad_element_ids": "[]",
        "validation_status": "pending",
        "metadata": "{}",
        "sort_order": order,
        "version": 1,
    }
    await world.add("oe_boq_position", id=id, boq_id=of, **{**row, **values})


async def add_large(world: World) -> None:
    await bill(world, ODD, "mine")
    await position(world, ODD, ODD, 1, quantity="1E+30")


async def own_book(world: World) -> None:
    """Sections in sections, a circle of them, numbers in odd forms and every kind of finding."""
    header = {"unit": "", "quantity": "", "unit_rate": ""}
    await bill(world, OWN_BILL, "own")
    await position(world, PART, OWN_BILL, 1, **header, ordinal="1", description="Rohbau")
    await position(world, CHAPTER, OWN_BILL, 2, **header, ordinal="1.1", parent_id=PART)
    await position(world, PLAIN, OWN_BILL, 3, parent_id=CHAPTER, quantity="3", unit_rate="33.335")
    await position(world, BROKEN, OWN_BILL, 4, parent_id=PLAIN, ordinal="", quantity="about 5", unit_rate=" 7.50 ")
    await position(world, LOOP, OWN_BILL, 5, **header, ordinal="A")
    await position(world, ROUND, OWN_BILL, 6, **header, ordinal="B", parent_id=LOOP)
    await world.db.execute("UPDATE oe_boq_position SET parent_id = $1 WHERE id = $2", ROUND, LOOP)
    await position(world, CIRCLE, OWN_BILL, 7, parent_id=ROUND, quantity="0.00", unit_rate="-2")
    for minutes, (of, quantity, check, status) in enumerate(
        [
            (PLAIN, "1.0000", None, "checked"),
            (PLAIN, "2.5000", "2.4500", "checked"),
            (PLAIN, "0.0000", "1.0000", "checked"),
            (PLAIN, "0.0000", "0.0000", "disputed"),
            (BROKEN, "1.2500", "1.4000", "disputed"),
            (BROKEN, "-1.0000", "9.0000", "unchecked"),
            (CIRCLE, "8.0000", "7.6000", "checked"),
        ]
    ):
        entry = await world.add(
            "oe_measurement_book_entry",
            created_at=START + timedelta(minutes=minutes),
            project_id=world.projects["own"],
            boq_position_id=of,
            entry_date=date(2026, 3, 1 + minutes),
            location="",
            description="",
            quantity=Decimal(quantity),
            measured_by="",
            check_status=status,
            check_quantity=None if check is None else Decimal(check),
        )
        if status == "unchecked":
            world.objects["entry_id_own"] = entry


async def to_write(world: World) -> None:
    """A position in every project, and an open entry where the book has none yet."""
    world.objects |= {"position_shared": WALL, "position_own": PLAIN, "position_foreign": FOREIGN_WALL}
    for number, project in enumerate(("company", "archived"), 20):
        id = ID.format(number)
        await bill(world, id, project)
        await position(world, id, id, 1)
        world.objects[f"position_{project}"] = id
        world.objects[f"entry_id_{project}"] = await world.add(
            "oe_measurement_book_entry",
            project_id=world.projects[project],
            boq_position_id=id,
            entry_date=date(2026, 3, 1),
            location="",
            description="",
            quantity=Decimal(1),
            measured_by="",
            check_status="unchecked",
        )
    for key in [key for key in world.objects if key.startswith("position_")]:
        world.objects[f"boq_{key.replace('position', 'position_id')}"] = world.objects[key]


NAMES = ["entry_id_shared", "checked", "direct", "queried", "entry_id_foreign"]


async def seed(world: World) -> None:
    await bill(world, BILL, "shared")
    await bill(world, FOREIGN_BILL, "foreign")
    await position(world, WALL, BILL, 1)
    await position(world, SLAB, BILL, 2)
    await position(world, FOREIGN_WALL, FOREIGN_BILL, 1)
    await own_book(world)
    await to_write(world)
    entries = [
        ("shared", WALL, date(2026, 3, 2), "Achse A", ("12.5", "0.24", "3", "2", None), "18.0000", "unchecked"),
        ("shared", WALL, date(2026, 3, 1), "Büro", (None, None, None, None, "4.25"), "4.2500", "checked"),
        ("shared", SLAB, date(2026, 3, 2), "", (None, None, None, None, "-1"), "-1.0000", "unchecked"),
        ("shared", SLAB, date(2026, 3, 3), "Large", (None, None, None, None, None), "99999999999999.9999", "queried"),
        ("foreign", FOREIGN_WALL, date(2026, 3, 1), "Elsewhere", (None,) * 5, "0", "unchecked"),
    ]
    for minutes, (project, of, day, location, sizes, quantity, status) in enumerate(entries):
        checked = {}
        if status == "checked":
            checked = {"check_quantity": Decimal("4"), "checked_by": "QS", "checked_at": START, "bill_ref": "RA-1"}
        entry = await world.add(
            "oe_measurement_book_entry",
            created_at=START + timedelta(minutes=minutes),
            updated_at=START,
            project_id=world.projects[project],
            boq_position_id=of,
            entry_date=day,
            location=location,
            description="Mauerwerk",
            **{
                name: None if value is None else Decimal(value)
                for name, value in zip(("length", "breadth", "height", "number", "direct_quantity"), sizes, strict=True)
            },
            quantity=Decimal(quantity),
            measured_by="",
            check_status=status,
            **checked,
        )
        world.objects[NAMES[minutes]] = entry


OF = ROOT + "?project_id={shared}&boq_position_id="
TABLE = "oe_measurement_book_entry"
WRITTEN = {f"INSERT {TABLE}": 1}
CHANGED = {f"UPDATE {TABLE}": 1}
OPEN = ROOT + "{entry_id_shared}"


def create(name: str, expect: int = 201, project: str = "{shared}", of: str = WALL, **how: Any) -> Case:
    """A new entry. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together", "headers") if key in how}
    body = {"project_id": project, "boq_position_id": of, "entry_date": "2026-03-05", **how}
    case.setdefault("leaves", WRITTEN if expect == 201 and "again" not in case and "together" not in case else {})
    return Case(name, ROOT, method="POST", expect=expect, body=body, **{"who": "manager", **case})


def share(name: str, percent: Any, expect: int = 200, of: str = WALL, project: str = "{shared}", **how: Any) -> Case:
    """The measured quantity of a position is brought to a share of ten."""
    how.setdefault("leaves", WRITTEN if expect == 200 else {})
    body = {"project_id": project, "percent": percent, **how.pop("more", {})}
    path = PERCENT.replace("{boq_position_id}", of)
    return Case(name, path, method="POST", expect=expect, body=body, **{"who": "manager", **how})


def adds(quantity: str, percent: str) -> Any:
    return lambda body: (
        (body["direct_quantity"], body["description"]) == (quantity, f"Progress set to {percent} %")
        and body["measured_by"] == ""
    )


def change(name: str, body: Any, expect: int = 200, path: str = OPEN, **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(name, path, method="PATCH", expect=expect, body=body, **{"who": "manager", **how})


def check(name: str, body: Any, expect: int = 200, path: str = OPEN, **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(name, path + "/check", method="POST", expect=expect, body=body, **{"who": "manager", **how})


def delete(name: str, expect: int = 204, path: str = OPEN, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {TABLE}": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


WRITES = [
    create("from sizes", length="2.50", breadth=0.3, number=3, check=lambda body: body["quantity"] == "2.2500"),
    create("as sent", length="2.123456", height="1.000", check=lambda body: body["length"] == "2.123456"),
    create("rounded to the even digit", direct_quantity="0.00025", check=lambda body: body["quantity"] == "0.0002"),
    create(
        "a negative direct quantity", direct_quantity=-1.5, length=0, check=lambda body: body["quantity"] == "-1.5000"
    ),
    create("only a number", number="0", check=lambda body: body["quantity"] == "0.0000"),
    create("a very small number", number=1e-7, length="0.0000001"),
    create("many digits", direct_quantity="12345678901234.56789"),
    create("too large for the column", 0, direct_quantity="100000000000000000", by="python", leaves={}),
    create(
        "every text",
        number=1,
        location="  Achse \u00a0",
        description="Mauer\n\"x\" \\ 'y' 😀",
        measured_by="Büro",
        bill_ref=" RA-2 ",
        notes="",
    ),
    create(
        "texts that are null",
        number=1,
        location=None,
        description=None,
        measured_by=None,
        bill_ref=None,
        notes=None,
        length=None,
        check=lambda body: body["location"] == "" and body["notes"] is None,
    ),
    create("a field nobody knows", number=1, colour="red", quantity="9", check_status="checked"),
    create("nothing given", 422),
    create("nothing given, German", 422, headers={"Accept-Language": "de"}),
    create("a position of another project", 422, of=FOREIGN_WALL, number=1),
    create("an unknown position", 422, of=ID.format(99), number=1),
    create("a foreign project", 404, project="{foreign}", of=FOREIGN_WALL, who="stranger", number=1),
    create("a foreign project and a bad body", 422, project="{foreign}", who="stranger", length="-1", by="python"),
    *(
        create(f"refused: {name}", 422, by="python", **{"number": 1, **values})
        for name, values in {
            "a negative length": {"length": "-0.1"},
            "a day that is none": {"entry_date": "2026-02-30"},
            "no day": {"entry_date": None},
            "a number that is a text": {"height": "tall"},
            "a flag for a number": {"height": True},
            "a long place": {"location": "x" * 256},
            "a number for a text": {"notes": 5},
            "no position": {"boq_position_id": None},
        }.items()
    ),
    create("an exponent", 201, number="1e2", by="python"),
    create("a time for a day", 201, entry_date="2026-03-05T00:00:00", number=1, by="python"),
    create("sent twice", number=1, again=201, leaves={f"INSERT {TABLE}": 2}),
    create("sent four times at once", number=1, together=4, leaves={f"INSERT {TABLE}": 4}),
    share("more than is measured", 300, check=adds("7.7500", "300")),
    share("less than is measured", "50.50", check=adds("-17.2000", "50.5"), more={"entry_date": "2026-04-02"}),
    share("a share with three decimals", 0.1255, check=adds("-22.2374", "0.126")),
    share("nothing at all", 0, check=adds("-22.2500", "0")),
    share("as much as is measured", "222.5", leaves={}, check=lambda body: body is None),
    share("a share above the largest", 1000.5, 422, by="python"),
    share("a share below zero", -1, 422, by="python"),
    share("no share", None, 422, by="python"),
    share("a share of a foreign position", 50, 422, of=FOREIGN_WALL),
    share("a share of an unknown position", 50, 422, of=ID.format(99)),
    share("a share of a heading", 50, 422, of=PART, project="{own}", who="admin"),
    share("a share of no quantity", 50, 422, of=CIRCLE, project="{own}", who="admin"),
    share(
        "a share of no quantity, German",
        50,
        422,
        of=CIRCLE,
        project="{own}",
        who="admin",
        headers={"Accept-Language": "de"},
    ),
    share("a share in a foreign project", 50, 404, of=FOREIGN_WALL, project="{foreign}", who="stranger"),
    share("a share twice", 300, again=200),
    change("another place", {"location": "Achse Ü"}),
    change("the same place", {"location": "Achse A"}, leaves={}),
    change("nothing", {}, leaves={}, check=lambda body: body["quantity"] == "18.0000"),
    change(
        "the same length with other digits",
        {"length": "12.50"},
        leaves={},
        check=lambda body: (body["length"], body["quantity"]) == ("12.50", "18.0000"),
    ),
    change("another length", {"length": 1}, check=lambda body: body["quantity"] == "1.4400"),
    change("no length", {"length": None}, check=lambda body: body["length"] is None),
    change("no sizes left", dict.fromkeys(("length", "breadth", "height", "number")), 422),
    change("texts that are null", {"location": None, "description": None, "bill_ref": None, "notes": None}),
    change("every field", {"entry_date": "2026-04-01", "bill_ref": "RA-9", "notes": "n", "direct_quantity": "-2"}),
    change("no day", {"entry_date": None}, 0, by="python"),
    change("a checked entry", {"location": "x"}, 409, ROOT + "{checked}"),
    change("a checked entry, German", {}, 409, ROOT + "{checked}", headers={"Accept-Language": "de"}),
    change("an entry with a state of its own", {"notes": "x"}, 422, ROOT + "{queried}"),
    change("an unknown entry", {}, 404, ROOT + "{nowhere}"),
    change("an unknown entry and a bad body", {"length": -1}, 422, ROOT + "{nowhere}", by="python"),
    change("an entry of a foreign project", {}, 404, ROOT + "{entry_id_foreign}", who="stranger"),
    change("changed twice", {"notes": "x"}, again=200),
    change("changed four times at once", {"notes": "x"}, together=4),
    check("checked", {"status": "checked"}, check=lambda body: body["checked_by"] and body["check_quantity"] is None),
    check("checked with a quantity", {"status": "checked", "check_quantity": 17.00005, "checked_by": " QS "}),
    check("disputed", {"status": "disputed", "check_quantity": "-3", "checked_by": ""}),
    check("checked again", {"status": "checked"}, path=ROOT + "{checked}"),
    check("set back", {"status": "unchecked", "check_quantity": 5, "checked_by": "x"}, path=ROOT + "{checked}"),
    check("set back what is open", {"status": "unchecked"}, leaves={}),
    check("no such state", {"status": "approved"}, 422, by="python"),
    check("too large a quantity", {"status": "checked", "check_quantity": "100000000000000"}, 422, by="python"),
    check("an unknown entry", {"status": "checked"}, 404, ROOT + "{nowhere}"),
    check("an entry of a foreign project", {"status": "checked"}, 404, ROOT + "{entry_id_foreign}", who="stranger"),
    check("checked twice", {"status": "checked"}, again=200, leaves={f"UPDATE {TABLE}": 2}),
    check("checked four times at once", {"status": "checked"}, together=4),
    delete("an entry"),
    delete("a checked entry", 409, ROOT + "{checked}"),
    delete("an unknown entry", 404, ROOT + "{nowhere}"),
    delete("an entry of a foreign project", 404, ROOT + "{entry_id_foreign}", who="stranger"),
    delete("an id that is none", 0, ROOT + "first", by="python"),
    delete("deleted twice", again=404),
    delete("deleted four times at once", 0, together=4, statuses=(204, 404), leaves={f"DELETE {TABLE}": 1}),
]
CASES = [
    Case("the book", ROOT + "?project_id={shared}", check=lambda body: len(body) == 4),
    Case("one position", OF + WALL, check=lambda body: [row["location"] for row in body] == ["Büro", "Achse A"]),
    Case("a position of another project", OF + FOREIGN_WALL, check=lambda body: body == []),
    Case("no position id", OF + "wall", expect=422, by="python"),
    Case(
        "positions",
        POSITIONS + "?project_id={shared}",
        check=lambda body: {WALL, SLAB} <= {row["boq_position_id"] for row in body},
    ),
    Case(
        "positions under sections",
        POSITIONS + "?project_id={own}",
        who="lead",
        check=lambda body: [len(line["sections"]) for line in body if line["boq_id"] == OWN_BILL] == [2, 0, 2],
    ),
    Case("the running bill", RUNNING + "?project_id={shared}", check=lambda body: body["can_certify"] is False),
    Case("a bill of every kind", RUNNING + "?project_id={own}", who="lead", check=lambda body: len(body["lines"]) == 3),
    Case("the checks", CHECKS + "?project_id={shared}", check=lambda body: body["status"] == "errors"),
    *(
        Case(f"the checks with {percent}", f"{CHECKS}?project_id={{own}}&deviation_threshold_pct={percent}", who="lead")
        for percent in ("0", "2", "5.00", "2.05", "100")
    ),
    Case("every finding", CHECKS + "?project_id={own}", who="lead", check=lambda body: len(body["results"]) > 5),
    *(
        Case(
            f"the checks with {percent}",
            f"{CHECKS}?project_id={{own}}&deviation_threshold_pct={percent}",
            who="lead",
            expect=422,
            by="python",
        )
        for percent in ("-1", "101", "x")
    ),
    Case("another book", ROOT + "?project_id={foreign}", who="ben", check=lambda body: len(body) == 1),
    Case(
        "a quantity with an exponent",
        POSITIONS + "?project_id={mine}",
        by="python",
        before=add_large,
    ),
    *WRITES,
]
EMPTY = [
    Case("no entries", ROOT + "?project_id={shared}", check=lambda body: body == []),
    Case("no positions", POSITIONS + "?project_id={shared}", check=lambda body: body == []),
    Case("no bill", RUNNING + "?project_id={shared}", check=lambda body: body["can_certify"] is True),
    Case("nothing to check", CHECKS + "?project_id={shared}", check=lambda body: body["status"] == "passed"),
]

CASES += changed_rules("measurement_book", CHECKS + "?project_id={shared}")
