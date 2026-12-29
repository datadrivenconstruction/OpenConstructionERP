"""Construction control: criteria, inspections, materials, tests, as-built records, gates, handover."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from generated.construction_control import CASES as GENERATED
from generated.construction_control import ROWS
from kit import UNKNOWN, Case, World, put

ROOT = "/api/v1/construction-control/"
CRITERION, GATE = "oe_cc_acceptance_criterion", "oe_cc_hold_gate"
INSPECTION, MATERIAL, TEST = "oe_cc_inspection", "oe_cc_material_record", "oe_cc_test_result"
ASBUILT, HANDOVER, ELEMENT = "oe_cc_asbuilt_record", "oe_cc_handover_package", "oe_cc_element_ref"
TABLES = [ELEMENT, INSPECTION, MATERIAL, TEST, ASBUILT, HANDOVER, *ROWS]

START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
MADE = "7c5e0000-0000-4000-8003-{:012d}"
#: Of a shared, the own, a foreign, an archived project.
PLACES = ("shared", "own", "foreign", "archived")
LOCATION = MADE.format(999)
QUERY = {f"{ROOT}gates/can-proceed": "&kind=activity&id=act-1"}

# A record the user may not open is answered here, not passed on.
LISTED = [replace(case, by="rust") if "a foreign project" in case.name else case for case in GENERATED]

# No two rows may tie in an order.
for rows in ROWS.values():
    for at, row in enumerate(rows):
        row["created_at"] = {"moment": (START + timedelta(minutes=at)).isoformat()}
        row["metadata"] = json.dumps({"z": at, "a": ["ü", None, 1.5]} if at % 2 else {})


def made(kind: int, at: int) -> str:
    return MADE.format(kind * 100 + at)


async def seed(world: World) -> None:
    await put(world, ROWS)
    for place_at, place in enumerate(PLACES):
        for number in range(3):
            at = place_at * 3 + number
            common: dict[str, Any] = {
                "project_id": world.projects[place],
                "status": ("draft", "passed", "draft")[number],
                "created_by": world.people["ann"],
                "metadata": json.dumps({"b": number, "a": "ü"} if number else {}),
                "created_at": START + timedelta(minutes=at),
            }
            records = (
                (
                    1,
                    INSPECTION,
                    "inspection",
                    {
                        "inspection_number": f"INS-{at}",
                        "inspection_type": ("incoming", "hidden_work", "incoming")[number],
                        "party_role": ("qc", "qa", "qc")[number],
                        "title": f"Schalung {at}",
                        "measured_value": None if number else "12,5",
                    },
                ),
                (
                    2,
                    MATERIAL,
                    "material_record",
                    {
                        "record_number": f"MAT-{at}",
                        "name": f"Beton {at}",
                        "material_type": ("concrete", "steel", None)[number],
                        "gr_id": ("gr-1", None, None)[number],
                        "valid_until": ("2020-01-01", "2099-01-01T00:00:00", None)[number],
                        "quantity": ("0", "1234.50", None)[number],
                        "ce_marking": number == 1,
                    },
                ),
                (
                    3,
                    TEST,
                    "test_result",
                    {
                        "result_number": f"TST-{at}",
                        "title": f"Würfel {at}",
                        "result": ("pass", "fail", None)[number],
                        "material_record_id": (made(2, place_at * 3), None, None)[number],
                        "specimen_age_days": (28, 0, None)[number],
                        "is_accredited": number == 1,
                    },
                ),
                (
                    4,
                    ASBUILT,
                    "asbuilt",
                    {
                        "record_number": f"AB-{at}",
                        "title": f"Achse {at}",
                        "discipline": ("structural", None, "mep")[number],
                        "source_kind": ("manual", "survey", "manual")[number],
                        "location_id": (LOCATION, None, None)[number],
                        "capture_method": "manual",
                        "accuracy_class": "standard",
                    },
                ),
                (
                    5,
                    HANDOVER,
                    "handover_package",
                    {
                        "package_number": f"HO-{at}",
                        "title": f"Übergabe {at}",
                        "completion_regime": ("taking_over", "practical", "taking_over")[number],
                        "completion_type": ("whole", "section", "whole")[number],
                        "package_refs": (None, "[]", '["b", "ä"]')[number],
                        "completeness_pct": (0, 100, 33)[number],
                    },
                ),
            )
            for kind, table, owner, values in records:
                await world.add(table, id=made(kind, at), **common, **values)
                for link in range(2 if number == 1 else 0):
                    await world.add(
                        ELEMENT,
                        owner_type=owner,
                        owner_id=made(kind, at),
                        project_id=world.projects[place],
                        stable_id=f"el-{link}",
                        element_name="Wand ü",
                        bbox=json.dumps({"min": [0, 0.5], "max": [1, 2]}) if link else None,
                        viewpoint="null" if link else None,
                        metadata="{}",
                        created_at=START + timedelta(seconds=link),
                    )
    for at, state in enumerate(("pending", "pending", "released")):
        await world.add(
            GATE,
            id=made(6, at),
            project_id=world.projects["shared"],
            gate_number=f"G-{at}",
            point_type="hold",
            title="gate",
            attached_kind="activity",
            attached_id="act-1",
            status=state,
            blocks_progress=True,
            created_at=START + timedelta(hours=1, minutes=at),
        )


def size(count: int):  # noqa: ANN201
    return lambda body: len(body) == count


def register(path: str, kind: int, filters: dict[str, int]) -> list[Case]:
    """A list of a project and the records of it."""
    base = ROOT + path + "?project_id={shared}"
    one = ROOT + path + "/{}"
    return [
        Case(f"{path}", base, check=size(3)),
        *(Case(f"{path} by {query}", f"{base}&{query}", check=size(count)) for query, count in filters.items()),
        Case(f"{path}, a page", base + "&limit=1&offset=1", check=size(1)),
        Case(f"{path}, a page after the end", base + "&offset=1000", check=size(0)),
        Case(f"{path}, German", base, headers={"Accept-Language": "de"}),
        Case(f"{path} of the own project", ROOT + path + "?project_id={own}", who="lead"),
        Case(f"{path} of a foreign project", ROOT + path + "?project_id={foreign}", who="stranger", expect=404),
        *(
            Case(f"{path} with {q}", f"{base}&{q}", expect=422, by="python")
            for q in ("limit=0", "limit=101", "offset=-1")
        ),
        *(Case(f"{path}, record {number}", one.format(made(kind, number))) for number in range(3)),
        Case(f"{path}, a record of the own project", one.format(made(kind, 4)), who="lead"),
        Case(f"{path}, a foreign record", one.format(made(kind, 7)), who="stranger", expect=404),
        Case(f"{path}, a record of the default company", one.format(made(kind, 7)), who="clerk"),
        Case(f"{path}, a foreign record, administrator", one.format(made(kind, 7)), who="admin"),
        Case(f"{path}, an archived record", one.format(made(kind, 10)), who="lead"),
        Case(f"{path}, no sign-in", one.format(made(kind, 0)), who=None, expect=401),
        Case(f"{path}, a role that is none", one.format(made(kind, 0)), who="nobody", expect=0),
        Case(f"{path}, unknown", one.format(UNKNOWN), expect=404, by="python"),
    ]


PROCEED = ROOT + "gates/can-proceed?project_id={shared}&kind=activity&id="

CASES = [
    *LISTED,
    *register("inspections", 1, {"type=incoming": 2, "status=passed": 1, "party_role=qa": 1, "status=": 0}),
    *register("materials", 2, {"status=passed": 1, "material_type=steel": 1, "gr_id=gr-1": 1}),
    *register("test-results", 3, {"result=fail": 1, f"material_record_id={made(2, 0)}": 1}),
    *register("asbuilt", 4, {"discipline=mep": 1, "source_kind=survey": 1, f"location_id={LOCATION}": 1}),
    *register("handover", 5, {"completion_regime=practical": 1, "completion_type=section": 1}),
    Case(
        "asbuilt, a location that is none", ROOT + "asbuilt?project_id={shared}&location_id=x", expect=422, by="python"
    ),
    Case("blocked", PROCEED + "act-1", check=lambda body: body["blocking_gate_numbers"] == ["G-0", "G-1"]),
    Case("free", PROCEED + "act-2", check=lambda body: body["can_proceed"] is True),
    Case("blocked, a foreign project", PROCEED.replace("{shared}", "{foreign}") + "act-1", who="stranger", expect=404),
    Case("blocked, no sign-in", PROCEED + "act-1", who=None, expect=401),
    Case(
        "blocked without an id", ROOT + "gates/can-proceed?project_id={shared}&kind=activity", expect=422, by="python"
    ),
]

EMPTY = [
    Case(f"no {path}", ROOT + path + "?project_id={shared}", check=size(0))
    for path in ("criteria", "gates", "inspections", "materials", "test-results", "asbuilt", "handover")
]
