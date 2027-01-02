"""Non-conformance reports: the register and one report."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, at_once, removal_cases

TABLES = ["oe_ncr_ncr"]
LIST = "/api/v1/ncr/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8000-00000000000{}"
FULL, FOREIGN, FRACTION, ZERO = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)
PLACE = "7c2e1111-0000-4000-8000-000000000001"
SPOT = "7c2e1111-0000-4000-8000-000000000011"

_MANY = """
    INSERT INTO oe_ncr_ncr (id, created_at, updated_at, project_id, ncr_number, title, description, ncr_type, severity,
                            status, location_lat, location_lon)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i, 'compare ' || i,
           repeat('x', 200), CASE WHEN i % 5 = 0 THEN 'design' ELSE 'material' END, 'minor',
           CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'identified' END, i / 100.0, -i / 1000.0
      FROM generate_series(1, $3::int) AS i"""


PLAIN = {
    "ncr_number": "NCR-900",
    "title": "ncr",
    "description": "?",
    "ncr_type": "workmanship",
    "severity": "major",
    "status": "identified",
}


async def add_fraction(world: World) -> None:
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""
    own = world.projects["own"]
    await world.add("oe_ncr_ncr", **PLAIN, id=FRACTION, project_id=own, metadata='{"share": 0.5}')


async def seed(world: World) -> None:
    async def ncr(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "ncr_number": f"NCR-{at:03}",
            "title": f"ncr {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add("oe_ncr_ncr", **row)

    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000))
    await ncr(
        1,
        id=FULL,
        title="Tür Süd \u2013 Brandschutz",
        description='Смета «Б» "quoted"\n',
        ncr_type="documentation",
        severity="critical",
        root_cause="a",
        root_cause_category="b",
        corrective_action="c",
        preventive_action="",
        status="under_review",
        cost_impact="1250.50",
        schedule_impact_days=-2,
        location_description="Achse 3",
        location_lat=Decimal("52.52"),
        location_lon=Decimal("-13.4050001"),
        location_accuracy_m=Decimal("4.5"),
        linked_inspection_id="i",
        linked_document_ids=json.dumps(["d-2", "d-1"]),
        package_ref="P-1",
        change_order_id="co",
        document_id="doc",
        due_date=date(2026, 6, 1),
        verified_by=world.people["ann"],
        verified_at=START + timedelta(microseconds=120),
        created_by=world.people["ben"],
        location_anchor=json.dumps({"kind": "sheet", "page": 2}),
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
        location_id=PLACE,
    )
    await ncr(
        2,
        id=ZERO,
        location_lat=Decimal("0"),
        location_lon=Decimal("0.0000001"),
        location_accuracy_m=Decimal("0"),
        linked_document_ids="null",
        location_anchor="null",
    )
    await ncr(3, "foreign", id=FOREIGN)
    world.objects |= {"ncr_id_shared": FULL, "ncr_id_foreign": FOREIGN}
    for at, place in enumerate(("own", "company", "archived"), 950):
        world.objects[f"ncr_id_{place}"] = await ncr(at, place)
    for at, status in enumerate(("closed", "void"), 960):
        world.objects[status] = await ncr(at, "own", status=status)
    old = START - timedelta(days=400)
    fixed = {"status": "verification", "created_at": old, "root_cause": "Mörtel", "corrective_action": "neu verfugt"}
    for at, (name, values) in enumerate(
        {
            "fixed": {},
            "costly": {"cost_impact": "1250.50", "schedule_impact_days": 3, "due_date": date(2026, 6, 1)},
            "free": {"cost_impact": "0", "metadata": json.dumps({"b": 1})},
            "unexplained": {"root_cause": " "},
            "uncorrected": {"corrective_action": None},
            "corrected_with_blanks": {"corrective_action": "  "},
            "undescribed": {"cost_impact": "5", "description": " "},
        }.items(),
        970,
    ):
        world.objects[name] = await ncr(at, **{**fixed, **values})
    for project in ("foreign", "own", "company", "archived"):
        world.objects[f"open_{project}"] = await ncr(980, project, **fixed)
    world.objects["open_shared"] = world.objects["fixed"]
    await world.fill("oe_locations_location", id=SPOT, project_id=world.projects["own"], code="N-1")


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


FIRST = "Tür Süd \u2013 Brandschutz"
SHARED = LIST + "?project_id={shared}"
EMPTY = [Case("no reports", SHARED, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50})]
CASES = [
    Case("newest first", SHARED, check=lambda body: body["items"][0]["title"] == "ncr 2" and len(body["items"]) == 50),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=lambda body: body["items"] == []),
    Case("by type", SHARED + "&type=documentation", check=titles(FIRST)),
    Case("by status", SHARED + "&status=under_review", check=titles(FIRST)),
    Case("by severity", SHARED + "&severity=critical", check=titles(FIRST)),
    Case("by place", SHARED + "&location_id=" + PLACE, check=titles(FIRST)),
    Case("all filters", SHARED + "&type=material&status=closed&severity=minor&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty type", SHARED + "&type=", check=titles()),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "location_id=x", "location_id=")
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case("a bad page of a foreign project", LIST + "?project_id={foreign}&limit=0", expect=422, by="python"),
    Case("one report", LIST + FULL, check=lambda body: body["location_lat"] == "52.5200000"),
    Case("a report at zero", LIST + ZERO, check=lambda body: body["location_lat"] == "0E-7"),
    Case("report of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("report of the default company", LIST + FOREIGN, who="clerk"),
    Case("report of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown report", LIST + UNKNOWN, expect=404),
    Case("report id that is none", LIST + "nothing", expect=400, by="python"),
    Case("report id in capitals", LIST + FULL.upper(), by="python"),
    Case("a fraction in the metadata", LIST + "?project_id={own}", who="lead", by="python", before=add_fraction),
    Case("a report with a fraction", LIST + FRACTION, who="lead", by="python"),
]


CLOSE = LIST + "{ncr_id}/close/"
RECORDS = {"DELETE " + LIST + "{ncr_id}": True, CLOSE: "open"}
ONCE = {"DELETE oe_ncr_ncr": 1}
CASES += removal_cases(LIST + "{}", FULL, FOREIGN, ONCE)
CASES.append(at_once(LIST + "{}", FULL, ONCE))
CASES += [
    Case(f"removal of a {status} report{note}", LIST + f"{{{status}}}", method="DELETE", who="lead", expect=409, **how)
    for status in ("closed", "void")
    for note, how in (("", {"leaves": {}}), (", German", {"leaves": {}, "headers": {"Accept-Language": "de"}}))
]


def close(name: str, record: str, expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": {} if expect >= 400 else None} | how
    return Case(f"closing {name}", f"{LIST}{record}/close/", method="POST", expect=expect, **how)


CLOSED = {"UPDATE oe_ncr_ncr": 1, "INSERT oe_activity_log": 1}
CASES += [
    close(
        "a corrected report", "{fixed}", leaves=CLOSED, check=lambda body: body["verified_by"] and body["verified_at"]
    ),
    close("one that costs", "{costly}", check=lambda body: body["cost_impact"] == "1250.50"),
    close("one that costs nothing", "{free}", check=lambda body: body["status"] == "closed"),
    close("one without a cause", "{unexplained}", 422, by="python"),
    close("one without a correction", "{uncorrected}", 400),
    close("one with a blank correction", "{corrected_with_blanks}", 422, by="python"),
    close("a cost nobody describes", "{undescribed}", 422, by="python"),
    close("one that is under review", FULL, 400),
    close("one that is under review, German", FULL, 400, headers={"Accept-Language": "de"}),
    close("a closed one", "{closed}", 400, who="lead"),
    close("a void one", "{void}", 400, who="lead"),
    close("one of a foreign project", "{open_foreign}", 404, who="stranger"),
    close("nothing", UNKNOWN, 404),
    close("without the right", "{fixed}", 403, who="viewer"),
    close("twice", "{fixed}", again=400, leaves=CLOSED),
]


BODY = {"PATCH " + LIST + "{ncr_id}": {"title": "Wasserschaden"}}
RECORDS["PATCH " + LIST + "{ncr_id}"] = "open"


def edit(name: str, record: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": {} if expect >= 400 else None} | how
    return Case(f"editing {name}", LIST + record, method="PATCH", body=body, expect=expect, **how)


EDITED = {"UPDATE oe_ncr_ncr": 1}
MOVED = EDITED | {"INSERT oe_activity_log": 1}
EVERY = {
    "title": "  Neue Fuge  ",
    "description": "Riss in der Wand",
    "ncr_type": "design",
    "severity": "critical",
    "root_cause": "Frost",
    "root_cause_category": "weather",
    "corrective_action": "neu",
    "preventive_action": "abdecken",
    "status": "corrective_action",
    "cost_impact": "0",
    "schedule_impact_days": 0,
    "location_description": "Achse 4",
    "location_lat": "52.123456789",
    "location_lon": -13.5,
    "location_accuracy_m": "3.456",
    "linked_inspection_id": "none",
    "linked_document_ids": [],
    "package_ref": "P-1",
    "change_order_id": "",
    "document_id": None,
    "file_version_id": None,
    "due_date": "2999-01-31",
    "metadata": {"z": 1, "a": {"y": None}},
}
NOTHING = dict.fromkeys(("root_cause", "preventive_action", "schedule_impact_days", "due_date"))
CASES += [
    edit("every field", "{fixed}", EVERY, leaves=MOVED),
    edit("a place", "{open_own}", {"location_id": SPOT}, who="lead", leaves=EDITED),
    edit("nulls", "{free}", NOTHING, leaves=EDITED),
    edit("no field", "{fixed}", {}, leaves={}),
    edit("the same title", "{fixed}", {"title": "ncr 970"}, leaves=EDITED),
    edit("merged metadata", "{free}", {"metadata": {"zz": 2, "a": 1}}, leaves=EDITED),
    edit("a closed one", "{closed}", {"title": "x"}, 400, who="lead"),
    edit("a void one, German", "{void}", {}, 400, who="lead", headers={"Accept-Language": "de"}),
    edit("a jump", "{fixed}", {"status": "identified"}, 400),
    edit("the same status", "{fixed}", {"status": "verification"}, leaves=EDITED),
    edit("closed this way", "{fixed}", {"status": "closed"}, 400, by="python"),
    edit("half a position", "{fixed}", {"location_lat": 1}, 400),
    edit("a latitude out of range", "{fixed}", {"location_lat": 91, "location_lon": 1}, 422, by="python"),
    edit("an unknown document", "{fixed}", {"linked_document_ids": [UNKNOWN]}, 400),
    edit("no document id", "{fixed}", {"linked_document_ids": ["x"]}, 400, by="python"),
    edit("an unknown place", "{fixed}", {"location_id": UNKNOWN}, 422, by="python"),
    edit("an unknown change order", "{fixed}", {"change_order_id": UNKNOWN}, 400, by="python"),
    edit("an empty title", "{fixed}", {"title": "  "}, 422, by="python"),
    edit("a null title", "{fixed}", {"title": None}, 500, by="python"),
    edit("an overdue one", "{costly}", {"title": "x"}, by="python"),
    edit("a cost nobody describes", "{undescribed}", {"title": "x"}, by="python"),
    edit("one of a foreign project", "{open_foreign}", {"title": "x"}, 404, who="stranger"),
    edit("nothing", UNKNOWN, {"title": "x"}, 404),
    edit("without the right", "{fixed}", {"title": "x"}, 403, who="viewer"),
    edit("twice", "{fixed}", {"status": "corrective_action"}, again=200, leaves=MOVED | {"UPDATE oe_ncr_ncr": 2}),
]
