"""Measurement book: the entries of a project and of one position."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = ["oe_measurement_book_entry", "oe_boq_position", "oe_boq_boq"]
ROOT = "/api/v1/measurement-book/entries/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c3c3c3c3-0000-4000-8000-0000000000{:02}"
BILL, WALL, SLAB, FOREIGN_BILL, FOREIGN_WALL = (ID.format(i) for i in range(5))

BOOK = "/api/v1/measurement-book/"
POSITIONS, RUNNING, CHECKS = BOOK + "positions/", BOOK + "running-bill/", BOOK + "validation/"
OWN_BILL, PART, CHAPTER, LOOP, ROUND, PLAIN, BROKEN, CIRCLE, ODD = (ID.format(i) for i in range(10, 19))

BASE = {ROOT: ROOT + "?project_id={shared}"}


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
        await world.add(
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


async def seed(world: World) -> None:
    await bill(world, BILL, "shared")
    await bill(world, FOREIGN_BILL, "foreign")
    await position(world, WALL, BILL, 1)
    await position(world, SLAB, BILL, 2)
    await position(world, FOREIGN_WALL, FOREIGN_BILL, 1)
    await own_book(world)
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
        await world.add(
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


OF = ROOT + "?project_id={shared}&boq_position_id="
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
]
EMPTY = [
    Case("no entries", ROOT + "?project_id={shared}", check=lambda body: body == []),
    Case("no positions", POSITIONS + "?project_id={shared}", check=lambda body: body == []),
    Case("no bill", RUNNING + "?project_id={shared}", check=lambda body: body["can_certify"] is True),
    Case("nothing to check", CHECKS + "?project_id={shared}", check=lambda body: body["status"] == "passed"),
]
