"""Annotations, pins, groups and versions of a drawing of a shared and of a foreign project."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

DRAWING, VERSION = "oe_dwg_takeoff_drawing", "oe_dwg_takeoff_drawing_version"
NOTE, GROUP = "oe_dwg_takeoff_annotation", "oe_dwg_entity_group"
TABLES = [DRAWING, VERSION, NOTE, GROUP]
API = "/api/v1/dwg-takeoff/"
ID = "7c2e0000-0000-4000-8d77-0000000000{:02}"
SHARED, FOREIGN, UNKNOWN = ID.format(1), ID.format(2), ID.format(99)
START = datetime(2026, 3, 1, 8, 30, tzinfo=UTC)


async def seed(world: World) -> None:
    for row_id, project in ((SHARED, "shared"), (FOREIGN, "foreign")):
        await world.fill(
            DRAWING,
            id=row_id,
            project_id=world.projects[project],
            name="Grundriss",
            filename="a.dxf",
            file_path="x/a.dxf",
        )
        at = lambda hours: START + timedelta(hours=hours, microseconds=1200)  # noqa: E731
        for number, extra in enumerate(
            (
                {"annotation_type": "distance", "measurement_value": "12.5000", "measurement_unit": "m"},
                {"annotation_type": "text_pin", "text": "Riss – Wand", "linked_task_id": "t-1"},
                {"annotation_type": "area", "linked_punch_item_id": "p-1", "thickness": "3.50"},
            )
        ):
            await world.fill(
                NOTE,
                project_id=world.projects[project],
                drawing_id=row_id,
                geometry=json.dumps({"points": [[0, 0.5]]}),
                created_at=at(number),
                updated_at=at(number),
                **extra,
            )
        for number, layers in enumerate((json.dumps([{"name": "0"}]), json.dumps({"W": {"name": "W"}}))):
            await world.fill(VERSION, drawing_id=row_id, version_number=number + 1, layers=layers)
        await world.fill(GROUP, drawing_id=row_id, name="Fenster", entity_ids=json.dumps(["a", "b"]))


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


def of(route: str, drawing: str = SHARED) -> str:
    if route == "versions":
        return f"{API}drawings/{drawing}/versions/"
    return f"{API}{route}/?drawing_id={drawing}"


EMPTY = [Case("annotations of a drawing that is not there", API + "annotations/?drawing_id=" + SHARED, expect=404)]

CASES = [
    case
    for route, count in (("annotations", 3), ("pins", 2), ("groups", 1), ("versions", 2))
    for case in (
        Case(f"{route} of a drawing", of(route), check=size(count)),
        Case(f"{route} of a foreign drawing", of(route, FOREIGN), who="stranger", expect=404),
        Case(f"{route} of a drawing unknown", of(route, UNKNOWN), expect=404),
        Case(f"{route}, a role without the permission", of(route), who="nobody", expect=403),
    )
] + [
    Case("annotations of one kind", of("annotations") + "&type=area", check=size(1)),
    Case("annotations of an empty kind", of("annotations") + "&type=", check=size(0)),
    Case("annotations, a window", of("annotations") + "&limit=1&offset=1", check=size(1)),
    Case("annotations, too many asked", of("annotations") + "&limit=501", expect=422, by="python"),
    Case("annotations, no drawing", API + "annotations/", expect=422, by="python"),
]
