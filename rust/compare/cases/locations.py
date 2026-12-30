"""Locations of a project with the path built from the codes above."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, World

LOCATION = "oe_locations_location"
TABLES = [
    "oe_ncr_ncr",
    "oe_punchlist_item",
    "oe_rfi_rfi",
    "oe_inspections_inspection",
    "oe_cc_asbuilt_record",
    "oe_progress_entry",
    "oe_progress_plan",
    "oe_documents_photo",
    LOCATION,
]
ROOT = "/api/v1/locations/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800c-0000000000{:02}"
SITE, FLOOR, ZONE, LOOP, FOREIGN = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(99)
SHARED = ROOT + "?project_id={shared}"


async def seed(world: World) -> None:
    async def add(row_id: str, code: str, parent: str | None, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "parent_id": parent,
            "kind": "zone",
            "code": code,
            "name": f"name {code}",
            "bim_element_ids": "[]",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=len(code), microseconds=1200),
            **values,
        }
        await world.add(LOCATION, **row)

    await add(SITE, "SITE", None, kind="site", description="Gelände – Süd", sort_order=1)
    await add(
        FLOOR,
        "L02",
        SITE,
        sort_order=2,
        sheet_document_id=UNKNOWN,
        sheet_page=3,
        polygon=json.dumps([[0.5, 0.25], [1, 0], [1, 1]]),
        bim_storey="EG",
        bim_group_id=UNKNOWN,
        bim_element_ids=json.dumps(["a", "Ü"]),
        takt_location_id=UNKNOWN,
        area_sqm=Decimal("12.50"),
        metadata=json.dumps({"z": 1.5, "a": None}),
    )
    await add(ZONE, "Z1", FLOOR, sort_order=2)
    await add(LOOP, "R", None, sort_order=-1)
    await world.db.execute(f"UPDATE {LOCATION} SET parent_id = id WHERE id = $1", LOOP)
    await add(FOREIGN, "F", None, "foreign")
    # What points at the tree: at a location itself, below it, and in a project ann may not open.
    for table, location, project in (
        ("oe_ncr_ncr", SITE, "shared"),
        ("oe_punchlist_item", ZONE, "shared"),
        ("oe_punchlist_item", FLOOR, "shared"),
        ("oe_rfi_rfi", ZONE, "shared"),
        ("oe_inspections_inspection", SITE, "shared"),
        ("oe_cc_asbuilt_record", ZONE, "shared"),
        ("oe_progress_entry", FLOOR, "shared"),
        ("oe_progress_plan", FLOOR, "shared"),
        ("oe_documents_photo", ZONE, "shared"),
        ("oe_rfi_rfi", FOREIGN, "foreign"),
    ):
        owner = "own" if project == "shared" else project
        await world.fill(table, project_id=world.projects[owner], location_id=location)


def paths(*wanted: str):  # noqa: ANN201
    return lambda body: [row["path"] for row in body] == list(wanted)


EMPTY = []

CASES = [
    Case("locations, in order", SHARED, check=paths("R", "SITE", "SITE / L02", "SITE / L02 / Z1")),
    Case("locations, German", SHARED, headers={"Accept-Language": "de"}),
    Case("locations of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("locations, a role without the permission", SHARED, who="nobody", expect=403),
    Case("locations, no project", ROOT, expect=422, by="python"),
    Case("a location", ROOT + ZONE, check=lambda body: body["path"] == "SITE / L02 / Z1"),
    Case("a location with a shape", ROOT + FLOOR),
    Case("a location that is its own parent", ROOT + LOOP),
    Case("a location, no sign-in", ROOT + ZONE, who=None, expect=401),
    Case("a location, a role without the permission", ROOT + ZONE, who="nobody", expect=403),
    Case("a location of a foreign project", ROOT + FOREIGN, who="stranger", expect=404),
    Case("a location, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a location, an id that is none", ROOT + "nothing", expect=400, by="python"),
    Case("references of a site", ROOT + SITE + "/references", check=lambda body: len(body) == 8),
    Case("references of a zone", ROOT + ZONE + "/references", check=lambda body: len(body) == 4),
    Case("references of a loop", ROOT + LOOP + "/references", check=lambda body: body == []),
    Case("references, someone else's", ROOT + FOREIGN + "/references", who="stranger", expect=404),
    Case("references, no sign-in", ROOT + SITE + "/references", who=None, expect=401),
    Case("references, a role without the permission", ROOT + SITE + "/references", who="nobody", expect=403),
    Case("references, unknown", ROOT + UNKNOWN + "/references", expect=404, by="python"),
]
CASES += shipped.cases("/api/v1/locations/presets")
