"""Measurement book: the entries of a project and of one position."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_measurement_book_entry", "oe_boq_position", "oe_boq_boq"]
ROOT = "/api/v1/measurement-book/entries/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c3c3c3c3-0000-4000-8000-0000000000{:02}"
BILL, WALL, SLAB, FOREIGN_BILL, FOREIGN_WALL = (ID.format(i) for i in range(5))

BASE = {ROOT: ROOT + "?project_id={shared}"}


async def bill(world: World, id: str, project: str) -> None:
    await world.add(
        "oe_boq_boq",
        id=id,
        project_id=world.projects[project],
        name="Measured",
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )


async def position(world: World, id: str, of: str, order: int) -> None:
    await world.add(
        "oe_boq_position",
        id=id,
        boq_id=of,
        ordinal=f"01.{order:02}",
        description="Wall",
        unit="m2",
        quantity="10",
        unit_rate="1",
        total="10",
        classification="{}",
        source="manual",
        cad_element_ids="[]",
        validation_status="pending",
        metadata="{}",
        sort_order=order,
        version=1,
    )


async def seed(world: World) -> None:
    await bill(world, BILL, "shared")
    await bill(world, FOREIGN_BILL, "foreign")
    await position(world, WALL, BILL, 1)
    await position(world, SLAB, BILL, 2)
    await position(world, FOREIGN_WALL, FOREIGN_BILL, 1)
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
    Case("another book", ROOT + "?project_id={foreign}", who="ben", check=lambda body: len(body) == 1),
]
EMPTY = [Case("no entries", ROOT + "?project_id={shared}", check=lambda body: body == [])]
