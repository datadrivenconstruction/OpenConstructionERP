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
    "oe_locations_settings",
    LOCATION,
]
ROOT = "/api/v1/locations/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800c-0000000000{:02}"
SITE, FLOOR, ZONE, LOOP, FOREIGN = (ID.format(i) for i in range(5))
TOWER, LEVEL, ROOM, GRID = (ID.format(i) for i in range(10, 14))
UNKNOWN = ID.format(99)
LINKED, MENTION = ID.format(60), ID.format(61)
SHARED = ROOT + "?project_id={shared}"


async def seed(world: World) -> None:
    async def add(
        row_id: str,
        code: str,
        parent: str | None,
        project: str = "shared",
        **values: Any,
    ) -> None:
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

    await world.fill("oe_locations_settings", project_id=world.projects["own"], preset="DE")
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
        named = {"ncr_number": "NCR-LOC"} if table == "oe_ncr_ncr" else {}
        await world.fill(table, project_id=world.projects[owner], location_id=location, **named)
    # A branch nothing points at, for the writes.
    await add(TOWER, "T", None, kind="building", sort_order=9, name="Türm", bim_storey=" eg ")
    await add(
        LEVEL,
        "T1",
        TOWER,
        kind="level",
        sort_order=1,
        bim_storey="OG",
        takt_location_id=LINKED,
    )
    await add(ROOM, "Z01", TOWER, kind="room", sort_order=2, bim_storey="eg")
    await add(GRID, "T3", TOWER, kind="grid_area", sort_order=3, bim_storey="EG")


#: Per project a programme and a takt schedule in it. They belong to another module's cases, so they are
#: there only while these run.
TAKT = {
    name: (ID.format(20 + i), ID.format(30 + i))
    for i, name in enumerate(("shared", "own", "company", "foreign", "archived"))
}
PREFIX = "oe_schedule_advanced_"


async def arrive(world: World) -> None:
    for name, (programme, takt) in TAKT.items():
        await world.fill(
            PREFIX + "master_schedule",
            id=programme,
            project_id=world.projects[name],
            name="Takt",
        )
        await world.fill(PREFIX + "takt_schedule", id=takt, master_schedule_id=programme, name="Takt")
        world.objects[f"takt_id_{name}"] = takt
    zones = [
        (LINKED, 3, "linked", None),
        (ID.format(62), 2, "Süd", None),
        (ID.format(63), 1, "Nord", "120.50"),
    ]
    for key, order, name, area in zones:
        await world.fill(
            PREFIX + "takt_location",
            id=key,
            takt_schedule_id=TAKT["shared"][1],
            sequence_order=order,
            name=name,
            description=f"about {name}",
            work_area_sqm=Decimal(area) if area else None,
        )
    # Elements on two storeys of a model, and one on a storey that no location names.
    await world.fill("oe_bim_model", id=MODEL, project_id=world.projects["shared"], name="Model", status="ready")
    for key, storey in (("a", "EG"), ("b", " og "), ("c", "Roof")):
        await world.fill("oe_bim_element", model_id=MODEL, stable_id=f"location-{key}", storey=storey)
    # A question about the zone, which keeps it and what is above it.
    await world.fill("oe_rfi_rfi", id=MENTION, project_id=world.projects["shared"], location_id=ZONE)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_rfi_rfi WHERE id = $1", MENTION)
    await world.db.execute("DELETE FROM oe_bim_model WHERE id = $1", MODEL)
    programmes, takts = zip(*TAKT.values(), strict=True)
    for table, column, ids in (
        ("takt_location", "takt_schedule_id", takts),
        ("takt_schedule", "id", takts),
        ("master_schedule", "id", programmes),
    ):
        await world.db.execute(f"DELETE FROM {PREFIX}{table} WHERE {column} = ANY($1)", list(ids))


def paths(*wanted: str):  # noqa: ANN201
    return lambda body: [row["path"] for row in body] == list(wanted)


MODEL = ID.format(70)
POINT = ROOT + "at-point?project_id={shared}&document_id=" + UNKNOWN
ELEMENTS = ROOT + "element-map?project_id={shared}"
PATHS = (
    "R",
    "SITE",
    "T / T1",
    "SITE / L02",
    "T / Z01",
    "SITE / L02 / Z1",
    "T / T3",
    "T",
)
EMPTY = []

CASES = [
    Case("locations, in order", SHARED, check=paths(*PATHS)),
    Case("locations, German", SHARED, headers={"Accept-Language": "de"}),
    Case(
        "locations of a foreign project",
        ROOT + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("locations, a role without the permission", SHARED, who="nobody", expect=403),
    Case("locations, no project", ROOT, expect=422, by="python"),
    Case("a location", ROOT + ZONE, check=lambda body: body["path"] == "SITE / L02 / Z1"),
    Case("a location with a shape", ROOT + FLOOR),
    Case("a location that is its own parent", ROOT + LOOP),
    Case("a location, no sign-in", ROOT + ZONE, who=None, expect=401),
    Case(
        "a location, a role without the permission",
        ROOT + ZONE,
        who="nobody",
        expect=403,
    ),
    Case("a location of a foreign project", ROOT + FOREIGN, who="stranger", expect=404),
    Case("a location, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a location, an id that is none", ROOT + "nothing", expect=400, by="python"),
    Case(
        "references of a site",
        ROOT + SITE + "/references",
        check=lambda body: len(body) == 8,
    ),
    Case(
        "references of a zone",
        ROOT + ZONE + "/references",
        check=lambda body: len(body) == 4,
    ),
    Case(
        "references of a loop",
        ROOT + LOOP + "/references",
        check=lambda body: body == [],
    ),
    Case(
        "references, someone else's",
        ROOT + FOREIGN + "/references",
        who="stranger",
        expect=404,
    ),
    Case("references, no sign-in", ROOT + SITE + "/references", who=None, expect=401),
    Case(
        "references, a role without the permission",
        ROOT + SITE + "/references",
        who="nobody",
        expect=403,
    ),
    Case("references, unknown", ROOT + UNKNOWN + "/references", expect=404, by="python"),
]
CASES += shipped.cases("/api/v1/locations/presets")
CASES += [
    Case(
        "settings, never saved",
        ROOT + "settings?project_id={shared}",
        check=lambda body: not body["auto_writeback"],
    ),
    Case(
        "settings of a foreign project",
        ROOT + "settings?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "a point in a zone",
        POINT + "&page=3&x=0.9&y=0.4",
        check=lambda body: body["location"]["code"] == "L02",
    ),
    Case(
        "a point on the edge",
        POINT + "&page=3&x=0.5&y=0.25",
        check=lambda body: len(body["matches"]) == 1,
    ),
    Case(
        "a point outside every zone",
        POINT + "&page=3&x=0.1&y=0.1",
        check=lambda body: body["matches"] == [],
    ),
    Case(
        "a point on another page",
        POINT + "&x=0.9&y=0.4",
        check=lambda body: body["location"] is None,
    ),
    Case("a point off the sheet", POINT + "&x=1.5&y=0.4", expect=422, by="python"),
    Case("where the elements are", ELEMENTS, check=lambda body: len(body) == 2),
    Case("where the elements of a model are", ELEMENTS + "&model_id=" + MODEL),
    Case(
        "where the elements of no model are",
        ELEMENTS + "&model_id=" + UNKNOWN,
        check=lambda body: body == {},
    ),
    Case(
        "elements of a foreign project",
        ROOT + "element-map?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
]

# Writes. Creating and changing a location stay in Python.

RESOLVE, IMPORT = ROOT + "resolve", ROOT + "import/takt"
BY_ID = "DELETE " + ROOT + "{location_id}"
BASE = {BY_ID: ROOT + TOWER}
QUERY = {ROOT + "at-point": f"&document_id={UNKNOWN}&page=3&x=0.9&y=0.4"}
POLICY = ROOT + "settings?project_id={shared}"
OWN_POLICY = ROOT + "settings?project_id={own}"
BODY = {
    f"PUT {ROOT}settings": {"auto_writeback": True},
    f"POST {RESOLVE}": {"project_id": "{project_id}", "code": "T"},
    f"POST {IMPORT}": {"project_id": "{project_id}", "takt_schedule_id": "{takt_id}"},
}
GERMAN = {"Accept-Language": "de"}
WHERE = {"project_id": "{shared}"}
ZONES = {**WHERE, "takt_schedule_id": "{takt_id_shared}"}


def find(name: str, code: str | None, /, **sent: Any) -> Case:
    """`code` is that of the location found, None when there is none."""
    check = (lambda body: body is None) if code is None else (lambda body: body["path"] == body["code"] == code)
    return Case(
        f"find {name}",
        RESOLVE,
        method="POST",
        body={**WHERE, **sent},
        expect=200,
        leaves={},
        check=check,
    )


TOLD_ONCE = "INSERT oe_integrations_delivery"
TOLD = {TOLD_ONCE: 1, "UPDATE oe_integrations_delivery": 1}


def bring(name: str, expect: int = 200, added: int = 0, **how: Any) -> Case:
    """An import. `added` is how many locations it leaves."""
    leaves = {f"INSERT {LOCATION}": added, **TOLD} if added else {}
    how = {"body": ZONES, "leaves": leaves, **how}
    return Case(f"import, {name}", IMPORT, method="POST", expect=expect, **how)


def remove(name: str, row: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    how = {"leaves": {}, **how} if expect != 204 else how
    return Case(f"removal, {name}", ROOT + row, method="DELETE", who=who, expect=expect, **how)


CASES += [
    find("by id", "L02", location_id=FLOOR, code="T"),
    find("by the id of another project", None, location_id=FOREIGN, code="T"),
    find("by an unknown id", None, location_id=UNKNOWN),
    find("by code", "L02", code=" L02 "),
    find("by a code in small letters", None, code="l02"),
    find("by text, a code", "L02", text=" l02 "),
    find("by text, a name", "T", text="TÜRM"),
    find("by storey, the first of the deepest", "Z01", storey=" Eg "),
    find(
        "by storey after a code and a text that are none",
        "T1",
        code="x",
        text="x",
        storey="og",
    ),
    find("by a blank storey, the first of the deepest without one", "R", storey=" "),
    find("by nothing", None),
    find("by empty texts", None, code="", text="", storey=""),
    find("by nulls", None, location_id=None, code=None, text=None, storey=None),
    Case(
        "find, by a viewer",
        RESOLVE,
        method="POST",
        who="viewer",
        body={**WHERE, "code": "T"},
        leaves={},
    ),
    Case(
        "find, bad id",
        RESOLVE,
        method="POST",
        body={**WHERE, "location_id": "x"},
        expect=422,
        by="python",
    ),
    Case(
        "find, bad code",
        RESOLVE,
        method="POST",
        body={**WHERE, "code": 1},
        expect=422,
        by="python",
    ),
    bring(
        "a number that is taken",
        added=2,
        check=lambda body: (
            [(row["code"], row["name"]) for row in body["created"]] == [("Z01-2", "Nord"), ("Z02", "Süd")]
            and body["existing"] == 1
        ),
    ),
    bring("below a location", added=2, body={**ZONES, "parent_id": TOWER}),
    bring("twice", added=2, again=200),
    # Of several at once Python fails those whose codes are taken by then.
    bring("at once", together=3, statuses=(200, 409, 500), leaves={f"INSERT {LOCATION}": 2, TOLD_ONCE: 1}),
    bring(
        "no zones",
        body={"project_id": "{own}", "takt_schedule_id": "{takt_id_own}"},
        who="lead",
    ),
    bring(
        "the schedule of another project",
        404,
        body={**WHERE, "takt_schedule_id": "{takt_id_foreign}"},
    ),
    bring("an unknown schedule", 404, body={**WHERE, "takt_schedule_id": UNKNOWN}),
    bring(
        "an unknown schedule, German",
        404,
        body={**WHERE, "takt_schedule_id": UNKNOWN},
        headers=GERMAN,
    ),
    bring(
        "below a location of another project",
        422,
        body={**ZONES, "parent_id": FOREIGN},
        by="python",
    ),
    bring("no schedule", 422, body=WHERE, by="python"),
    bring("by a viewer", 403, who="viewer"),
    bring("by a stranger", 404, who="stranger"),
    remove("a branch, twice", TOWER, again=404, leaves={f"DELETE {LOCATION}": 4, **TOLD}),
    remove("one location", ROOM, leaves={f"DELETE {LOCATION}": 1, **TOLD}),
    remove("its own parent", LOOP, leaves={f"DELETE {LOCATION}": 1, **TOLD}),
    # One without a tree below it: the second of Python tells of what the first has left of a tree.
    remove("at once", ROOM, together=3, statuses=(204, 404), python_repeats=True),
    remove("a location in use", ZONE, 409, by="python"),
    remove("above a location in use", SITE, 409, by="python"),
    remove("unknown", UNKNOWN, 404),
    remove("unknown, German", UNKNOWN, 404, headers=GERMAN),
    remove("a foreign one", FOREIGN, 404),
    remove("from outside the project", TOWER, 404, "stranger"),
    remove("without the right", TOWER, 403, "ann"),
]


SAVED = {"INSERT oe_locations_settings": 1}
ALTERED = {"UPDATE oe_locations_settings": 1}


def policy(name: str, sent: dict[str, Any], expect: int = 200, path: str = POLICY, **how: Any) -> Case:
    how = {"leaves": {} if expect != 200 else SAVED, **how}
    if path == OWN_POLICY:
        how = {"who": "lead", **how}
    return Case(f"policy, {name}", path, method="PUT", body=sent, expect=expect, **how)


def holds(preset: str, evidence: bool, writeback: bool) -> Any:
    names = ("preset", "require_progress_evidence", "auto_writeback")
    return lambda body: [body[n] for n in names] == [preset, evidence, writeback]


CASES += [
    policy("the first time", {"auto_writeback": True}),
    policy(
        "every field",
        {"preset": "GB", "require_progress_evidence": True, "auto_writeback": True},
        check=holds("GB", True, True),
    ),
    policy("nothing sent, nothing saved yet", {}),
    policy("twice", {"preset": "US"}, again=200),
    policy(
        "a saved one",
        {"require_progress_evidence": True, "preset": None},
        path=OWN_POLICY,
        leaves=ALTERED,
        check=holds("DE", True, False),
    ),
    policy("what it holds already", {"preset": "DE"}, path=OWN_POLICY, leaves={}),
    policy("no such preset", {"preset": "XX"}, 422, by="python"),
    policy("the note of the file", {"preset": "_doc"}, 422, by="python"),
    policy("a flag that is a word", {"auto_writeback": "perhaps"}, 422, by="python"),
    policy("by a viewer", {"preset": "DE"}, 403, who="viewer"),
    policy("by an editor", {"preset": "DE"}, 403, who="ann"),
    policy("by a stranger", {"preset": "DE"}, 404, who="stranger"),
    policy("no sign-in", {"preset": "DE"}, 401, who=None),
]
