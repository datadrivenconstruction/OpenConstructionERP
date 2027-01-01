"""Construction control: criteria, inspections, materials, tests, as-built records, gates, handover."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from generated.construction_control import CASES as GENERATED
from generated.construction_control import ROWS
from kit import UNKNOWN, Case, Reader, World, put

ROOT = "/api/v1/construction-control/"
CRITERION, GATE = "oe_cc_acceptance_criterion", "oe_cc_hold_gate"
INSPECTION, MATERIAL, TEST = "oe_cc_inspection", "oe_cc_material_record", "oe_cc_test_result"
ASBUILT, HANDOVER, ELEMENT = "oe_cc_asbuilt_record", "oe_cc_handover_package", "oe_cc_element_ref"
TABLES = [ELEMENT, INSPECTION, MATERIAL, TEST, ASBUILT, HANDOVER, *ROWS]

START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
MADE = "7c5e0000-0000-4000-8003-{:012d}"
#: Of a shared, the own, a foreign, an archived project.
PLACES = ("shared", "own", "foreign", "archived", "company")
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
    await seed_records(world)
    await seed_states(world)


async def seed_records(world: World) -> None:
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
                # The package in the middle is one that can be revoked.
                state = {"status": "issued"} if kind == 5 and number == 1 else {}
                await world.add(table, id=made(kind, at), **{**common, **values, **state})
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


def extra(number: int) -> str:
    return MADE.format(7000 + number)


def first_of(table: str, place: str) -> str:
    return next(row["id"] for row in ROWS[table] if row["project_id"] == f"{{{place}}}")


#: A range criterion of the own project, one that records are judged against, and the states of each kind.
RANGE, JUDGED = extra(1), extra(2)
LINKED = {INSPECTION: extra(10), MATERIAL: extra(20), TEST: extra(30), ASBUILT: extra(40), HANDOVER: extra(50)}
CLOSED, HELD, WITH_CRITERION = extra(11), extra(12), extra(13)
ACCEPTED, REVIEWED = extra(21), extra(22)
RECORDED = extra(31)
SURVEYED, OUT, VERIFIED, SEALED_ASBUILT, IN_RANGE = (extra(n) for n in range(41, 46))
ISSUED, GATED = extra(51), extra(52)
#: A criterion nothing was judged against, with metadata that Rust reads.
PLAIN = extra(72)


async def seed_states(world: World) -> None:
    own = world.projects["own"]
    base: dict[str, Any] = {"project_id": own, "created_by": world.people["ann"], "metadata": '{"k": 1}'}

    criterion = {**base, "title": "Ebenheit", "unit": "mm", "is_active": True}
    bounds = {"acceptance_rule": "range", "tolerance_lower": "1", "tolerance_upper": "3"}
    await world.add(CRITERION, id=RANGE, code="R-1", **criterion, **bounds)
    await world.add(CRITERION, id=JUDGED, code="R-2", **criterion, **bounds)
    await world.add(CRITERION, id=PLAIN, code="R-3", **criterion, **bounds)

    async def inspection(row: str, state: str, **values: Any) -> None:
        await world.add(
            INSPECTION,
            id=row,
            inspection_number=f"INS-{row[-4:]}",
            inspection_type="wir",
            party_role="qc",
            title="Wand",
            status=state,
            **base,
            **values,
        )

    async def material(row: str, state: str, **values: Any) -> None:
        await world.add(MATERIAL, id=row, record_number=f"MAT-{row[-4:]}", name="Stahl", status=state, **base, **values)

    async def test(row: str, state: str, **values: Any) -> None:
        await world.add(TEST, id=row, result_number=f"TST-{row[-4:]}", title="Zug", status=state, **base, **values)

    async def asbuilt(row: str, state: str, **values: Any) -> None:
        await world.add(
            ASBUILT,
            id=row,
            record_number=f"AB-{row[-4:]}",
            title="Decke",
            status=state,
            capture_method="manual",
            accuracy_class="standard",
            source_kind="manual",
            **base,
            **values,
        )

    async def handover(row: str, state: str) -> None:
        await world.add(HANDOVER, id=row, package_number=f"HO-{row[-4:]}", title="Los", status=state, **base)

    await inspection(LINKED[INSPECTION], "draft")
    await inspection(CLOSED, "closed")
    await inspection(HELD, "in_progress")
    await inspection(WITH_CRITERION, "scheduled", criterion_id=JUDGED)
    await material(LINKED[MATERIAL], "submitted")
    await material(ACCEPTED, "accepted")
    await material(REVIEWED, "under_review", reviewed_at="2026-04-05")
    await test(LINKED[TEST], "draft")
    await test(RECORDED, "recorded", inspection_id=HELD)
    await asbuilt(LINKED[ASBUILT], "draft")
    await asbuilt(SURVEYED, "surveyed", criterion_id=RANGE, measured_value="2", tolerance_result="within")
    await asbuilt(OUT, "surveyed", criterion_id=RANGE, measured_value="4", tolerance_result="out_of_tolerance")
    await asbuilt(VERIFIED, "verified", criterion_id=RANGE, measured_value="2", tolerance_result="within")
    await asbuilt(SEALED_ASBUILT, "recorded")
    await asbuilt(IN_RANGE, "draft", criterion_id=RANGE, surveyed_by="Meier")
    await handover(LINKED[HANDOVER], "draft")
    await handover(ISSUED, "issued")
    await handover(GATED, "ready")
    for number, (table, row) in enumerate(LINKED.items()):
        owner = ("inspection", "material_record", "test_result", "asbuilt", "handover_package")[number]
        for link in range(2):
            await world.add(
                ELEMENT,
                owner_type=owner,
                owner_id=row,
                project_id=own,
                stable_id=f"w-{link}",
                metadata="{}",
                created_at=START + timedelta(seconds=link),
            )
    gate: dict[str, Any] = {"project_id": own, "point_type": "witness", "title": "g", "status": "pending"}
    await world.add(GATE, id=extra(60), gate_number="G-60", inspection_id=HELD, **gate)
    await world.add(GATE, id=extra(61), gate_number="G-61", attached_kind="handover_package", attached_id=GATED, **gate)
    await world.fill("oe_ncr_ncr", project_id=own, linked_inspection_id=HELD)

    company = world.projects["company"]
    await world.add(CRITERION, id=extra(70), project_id=company, code="F-1", title="c", is_active=True, metadata="{}")
    await world.add(
        GATE, id=extra(71), project_id=company, gate_number="G-71", point_type="hold", title="g", status="pending"
    )
    for at, place in enumerate(PLACES):
        first = at * 3
        world.objects |= {
            f"insp_{place}": made(1, first),
            f"mat_{place}": made(2, first + 2),
            f"test_{place}": made(3, first),
            f"ab_{place}": made(4, first),
            f"ho_{place}": made(5, first),
            f"issued_{place}": made(5, first + 1),
            f"crit_{place}": extra(70) if place == "company" else first_of(CRITERION, place),
            f"gate_{place}": extra(71) if place == "company" else first_of(GATE, place),
        }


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


# Writes. The records of the shared project are written by "manager", those made for a state by "lead".

CRITERIA, INSPECTIONS, MATERIALS = ROOT + "criteria", ROOT + "inspections", ROOT + "materials"
TESTS, ASBUILTS, GATES, HANDOVERS = (ROOT + name for name in ("test-results", "asbuilt", "gates", "handover"))
GERMAN = {"Accept-Language": "de"}


def changed(table: str) -> dict[str, int]:
    return {f"UPDATE {table}": 1}


def gone(table: str, links: int = 0) -> dict[str, int]:
    return {f"DELETE {table}": 1, **({f"DELETE {ELEMENT}": links} if links else {})}


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("leaves", {})
    how.setdefault("who", "lead")
    return Case(f"{method} {name}", path, method=method, expect=expect, body=body, **how)


def edit(name: str, path: str, table: str, body: object, expect: int = 200, **how: Any) -> Case:
    if expect == 200 and body and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", changed(table))
    return write("PATCH", name, path, expect, body, **how)


def delete(name: str, path: str, table: str, expect: int = 204, links: int = 0, **how: Any) -> Case:
    if expect == 204 and "together" not in how:
        how.setdefault("leaves", gone(table, links))
    return write("DELETE", name, path, expect, **how)


def post(name: str, path: str, table: str, body: object, expect: int = 200, **how: Any) -> Case:
    if expect == 200 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", changed(table))
    return write("POST", name, path, expect, body, **how)


def common(what: str, base: str, table: str, row: str, small: dict[str, Any]) -> list[Case]:
    """What every change of one record is asked."""
    one, unknown = f"{base}/{row}", f"{base}/{UNKNOWN}"
    return [
        edit(f"{what}, nothing", one, table, {}),
        edit(f"{what}, unknown", unknown, table, small, 404),
        edit(f"{what}, unknown, German", unknown, table, small, 404, headers=GERMAN),
        edit(f"{what}, a foreign project", one, table, small, 404, who="stranger"),
        edit(f"{what}, no sign-in", one, table, small, 401, who=None),
        edit(f"{what}, a viewer", one, table, small, 403, who="viewer"),
        edit(f"{what}, twice", one, table, small, again=200, leaves={f"UPDATE {table}": 2}),
        edit(f"{what}, at once", one, table, small, together=4, leaves=changed(table)),
        delete(f"{what}, unknown", unknown, table, 404),
        delete(f"{what}, a foreign project", one, table, 404, who="stranger"),
        delete(f"{what}, an editor", one, table, 403, who="ann"),
    ]


def removal(what: str, base: str, table: str, row: str, links: int = 0) -> list[Case]:
    one = f"{base}/{row}"
    return [
        delete(f"{what}", one, table, links=links),
        delete(f"{what}, twice", one, table, links=links, again=404),
        delete(f"{what}, at once", one, table, 0, together=4, statuses=(204, 404), leaves=gone(table, links)),
    ]


CRIT_AT = CRITERIA + "/{crit_own}"
NEW_CRITERION = {"project_id": "{own}", "code": "N-1", "title": "Neu"}
EVERY_CRITERION = {
    "description": " d ",
    "standard_ref": "EN 206",
    "discipline": "structural",
    "category": "c",
    "characteristic": "h",
    "method": "m",
    "unit": "MPa",
    "acceptance_rule": "min",
    "nominal_value": "30",
    "tolerance_lower": "25",
    "tolerance_upper": "35",
    "is_active": False,
    "metadata": {"z": 1, "a": ["ü", None]},
}


def a_criterion(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", {f"INSERT {CRITERION}": 1})
    return write("POST", f"a criterion, {name}", CRITERIA, expect, {**NEW_CRITERION, **body}, **how)


RESULT = {"result": "pass", "measured_value": " 12,5 ", "notes": "ok", "performed_at": "2026-04-01T10:00:00Z"}

WRITES = [
    a_criterion("the defaults", {}, check=lambda body: (body["acceptance_rule"], body["is_active"]) == ("text", True)),
    a_criterion("every field", EVERY_CRITERION),
    a_criterion("nulls", {"description": None, "unit": None}),
    a_criterion(
        "a range upside down",
        {"acceptance_rule": "range", "tolerance_lower": "5", "tolerance_upper": "1"},
        422,
        by="python",
    ),
    a_criterion("a code that is taken", {"code": "R-1"}, 0, by="python"),
    a_criterion("no title", {"title": "  "}, 422, by="python"),
    a_criterion("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    a_criterion("a viewer", {}, 403, who="viewer"),
    a_criterion("sent twice", {}, again=0, leaves={f"INSERT {CRITERION}": 1}),
    *common("a criterion", CRITERIA, CRITERION, RANGE, {"title": "T"}),
    edit("a criterion, every field", f"{CRITERIA}/{PLAIN}", CRITERION, {"code": "R-9", "title": "T", **EVERY_CRITERION}),
    edit("a criterion, nulls", CRIT_AT, CRITERION, {"description": None, "tolerance_upper": None, "metadata": None}),
    edit("a criterion, only a null metadata", CRIT_AT, CRITERION, {"metadata": None}, leaves={}),
    edit("a criterion, a null title", CRIT_AT, CRITERION, {"title": None}, 0, by="python"),
    edit("a criterion, bounds nothing was judged against", CRIT_AT, CRITERION, {"tolerance_upper": "9"}),
    edit(
        "a criterion, bounds of a judged one",
        f"{CRITERIA}/{JUDGED}",
        CRITERION,
        {"unit": "cm", "tolerance_lower": "0"},
        409,
    ),
    edit(
        "a criterion, bounds of a judged one, German",
        f"{CRITERIA}/{JUDGED}",
        CRITERION,
        {"unit": "cm"},
        409,
        headers=GERMAN,
    ),
    edit(
        "a criterion, the same bounds of a judged one", f"{CRITERIA}/{JUDGED}", CRITERION, {"unit": "mm", "title": "x"}
    ),
    *removal("a criterion", CRITERIA, CRITERION, "{crit_own}"),
    delete("a criterion in use", f"{CRITERIA}/{JUDGED}", CRITERION, 409),
    delete("a criterion in use, German", f"{CRITERIA}/{JUDGED}", CRITERION, 409, headers=GERMAN),
    delete("a criterion as-builts are judged against", f"{CRITERIA}/{RANGE}", CRITERION, 409),
]

INSP_AT = f"{INSPECTIONS}/{LINKED[INSPECTION]}"
WRITES += [
    *common("an inspection", INSPECTIONS, INSPECTION, LINKED[INSPECTION], {"title": "T"}),
    edit(
        "an inspection, every field",
        INSP_AT,
        INSPECTION,
        {
            "inspection_type": "mir",
            "party_role": "tpi",
            "intervention_point": "hold",
            "title": " Ü ",
            "description": "d",
            "location_description": "l",
            "activity_id": "a-1",
            "criterion_id": RANGE,
            "status": "scheduled",
            "scheduled_at": "2026-05-01",
            "metadata": {"n": 2},
        },
    ),
    edit(
        "an inspection, nulls",
        INSP_AT,
        INSPECTION,
        {"intervention_point": None, "description": None, "criterion_id": None, "metadata": None},
    ),
    edit("an inspection, a result by patch", INSP_AT, INSPECTION, {"status": "passed"}, 409),
    edit("an inspection, a criterion of elsewhere", INSP_AT, INSPECTION, {"criterion_id": "{crit_foreign}"}),
    edit(
        "an inspection, another criterion after the result",
        f"{INSPECTIONS}/{made(1, 4)}",
        INSPECTION,
        {"criterion_id": RANGE},
        409,
    ),
    edit("an inspection, a closed one", f"{INSPECTIONS}/{CLOSED}", INSPECTION, {"title": "T"}, 400),
    edit("an inspection, no such status", INSP_AT, INSPECTION, {"status": "x"}, 422, by="python"),
    delete("an inspection with links", INSP_AT, INSPECTION, links=2),
    delete("an inspection that passed", f"{INSPECTIONS}/{made(1, 4)}", INSPECTION, 409),
    delete("an inspection that is held", f"{INSPECTIONS}/{HELD}", INSPECTION, 409),
    delete("an inspection that is held, German", f"{INSPECTIONS}/{HELD}", INSPECTION, 409, headers=GERMAN),
    *removal("an inspection", INSPECTIONS, INSPECTION, "{insp_own}"),
    post("a result, every field", f"{INSP_AT}/record-result", INSPECTION, {**RESULT, "ncr_severity": "minor"}),
    post("a result, the least", f"{INSP_AT}/record-result", INSPECTION, {"result": "pass"}),
    post(
        "a result, twice",
        f"{INSP_AT}/record-result",
        INSPECTION,
        {"result": "pass"},
        again=400,
        leaves=changed(INSPECTION),
    ),
    post(
        "a result, at once",
        f"{INSP_AT}/record-result",
        INSPECTION,
        {"result": "pass"},
        0,
        together=4,
        statuses=(200, 400),
        leaves=changed(INSPECTION),
    ),
    post("a result, not open", f"{INSPECTIONS}/{CLOSED}/record-result", INSPECTION, {"result": "pass"}, 400),
    post(
        "a result, not open, German",
        f"{INSPECTIONS}/{CLOSED}/record-result",
        INSPECTION,
        {"result": "pass"},
        400,
        headers=GERMAN,
    ),
    post("a result, unknown", f"{INSPECTIONS}/{UNKNOWN}/record-result", INSPECTION, {"result": "pass"}, 404),
    post("a result, a fail", f"{INSP_AT}/record-result", INSPECTION, {"result": "fail"}, by="python", leaves=None),
    post("a result, none", f"{INSP_AT}/record-result", INSPECTION, {}, 422, by="python"),
]

MAT_AT = f"{MATERIALS}/{LINKED[MATERIAL]}"
EVERY_MATERIAL = {
    **{
        name: name
        for name in (
            "material_type",
            "spec_grade",
            "manufacturer",
            "supplier",
            "supplier_id",
            "product_code",
            "cert_number",
            "cert_issuer",
            "cert_document_id",
            "dop_number",
            "issued_at",
            "batch_number",
            "heat_number",
            "lot_number",
            "quantity",
            "unit",
            "po_id",
            "gr_id",
            "gr_item_id",
            "received_at",
        )
    },
    "name": " Ü ",
    "cert_type": "3.1",
    "ce_marking": True,
    "ukca_marking": True,
    "valid_from": "2026-01-01",
    "valid_until": "2099-01-01",
    "criterion_id": RANGE,
    "status": "under_review",
    "metadata": {"n": 2},
}
WRITES += [
    *common("a material", MATERIALS, MATERIAL, LINKED[MATERIAL], {"name": "N"}),
    edit("a material, every field", MAT_AT, MATERIAL, EVERY_MATERIAL),
    edit("a material, nulls", MAT_AT, MATERIAL, {"cert_type": None, "valid_until": None, "criterion_id": None}),
    edit("a material, run out", MAT_AT, MATERIAL, {"valid_until": "2020-01-01"}, check=lambda body: body["is_expired"]),
    edit(
        "a material, dates upside down",
        MAT_AT,
        MATERIAL,
        {"valid_from": "2026-02-01", "valid_until": "2026-01-01"},
        422,
        by="python",
    ),
    edit("a material, accepted by patch", MAT_AT, MATERIAL, {"status": "accepted"}, 422, by="python"),
    edit("a material, a settled one", f"{MATERIALS}/{ACCEPTED}", MATERIAL, {"name": "N"}, 400),
    edit("a material, a criterion that is none", MAT_AT, MATERIAL, {"criterion_id": UNKNOWN}, 404),
    edit("a material, a criterion of elsewhere", MAT_AT, MATERIAL, {"criterion_id": "{crit_foreign}"}, 404),
    delete("a material with links", MAT_AT, MATERIAL, links=2),
    delete("a material that was accepted", f"{MATERIALS}/{ACCEPTED}", MATERIAL, 409),
    delete("a material that was reviewed", f"{MATERIALS}/{REVIEWED}", MATERIAL, 409),
    delete("a material that was reviewed, German", f"{MATERIALS}/{REVIEWED}", MATERIAL, 409, headers=GERMAN),
    delete("a material with a test", f"{MATERIALS}/{made(2, 3)}", MATERIAL, 409),
    *removal("a material", MATERIALS, MATERIAL, "{mat_own}"),
    post(
        "a review, every field",
        f"{MAT_AT}/review",
        MATERIAL,
        {"decision": "pass", "notes": "n", "reviewed_at": "2026-04-02", "ncr_severity": "minor"},
    ),
    post("a review, the least", f"{MAT_AT}/review", MATERIAL, {"decision": "pass"}),
    post("a review, twice", f"{MAT_AT}/review", MATERIAL, {"decision": "pass"}, again=400, leaves=changed(MATERIAL)),
    post("a review, a settled one", f"{MATERIALS}/{ACCEPTED}/review", MATERIAL, {"decision": "pass"}, 400),
    post("a review, unknown", f"{MATERIALS}/{UNKNOWN}/review", MATERIAL, {"decision": "pass"}, 404),
    post("a review, conditional", f"{MAT_AT}/review", MATERIAL, {"decision": "conditional"}, by="python", leaves=None),
]

TEST_AT = f"{TESTS}/{LINKED[TEST]}"
WRITES += [
    *common("a test", TESTS, TEST, LINKED[TEST], {"title": "T"}),
    edit(
        "a test, every field",
        TEST_AT,
        TEST,
        {
            "title": " Ü ",
            "description": "d",
            "inspection_id": HELD,
            "sample_id": "s",
            "test_method": "m",
            "lab_name": "l",
            "lab_accreditation": "a",
            "measured_value": "1",
            "unit": "MPa",
            "sampled_at": "2026",
            "status": "void",
            "material_record_id": LINKED[MATERIAL],
            "criterion_id": RANGE,
            "is_accredited": True,
            "specimen_age_days": 28,
            "metadata": {"n": 2},
        },
    ),
    edit(
        "a test, nulls",
        TEST_AT,
        TEST,
        {"material_record_id": None, "criterion_id": None, "specimen_age_days": None, "unit": None},
    ),
    edit("a test, recorded by patch", TEST_AT, TEST, {"status": "recorded"}, 409),
    edit("a test, a recorded one", f"{TESTS}/{RECORDED}", TEST, {"title": "T"}, 400),
    edit("a test, a criterion of elsewhere", TEST_AT, TEST, {"criterion_id": "{crit_foreign}"}, 404),
    edit("a test, a material that is none", TEST_AT, TEST, {"material_record_id": UNKNOWN}, 404),
    edit("a test, a material of elsewhere", TEST_AT, TEST, {"material_record_id": made(2, 6)}, 404),
    delete("a test with links", TEST_AT, TEST, links=2),
    delete("a test that is recorded", f"{TESTS}/{RECORDED}", TEST, 409),
    delete("a test that is recorded, German", f"{TESTS}/{RECORDED}", TEST, 409, headers=GERMAN),
    *removal("a test", TESTS, TEST, "{test_own}"),
    post(
        "an outcome, every field",
        f"{TEST_AT}/record-result",
        TEST,
        {"result": "pass", "measured_value": "31", "notes": "n", "tested_at": "2026-04-03", "ncr_severity": "major"},
    ),
    post("an outcome, the least", f"{TEST_AT}/record-result", TEST, {"result": "pass"}),
    post(
        "an outcome, at once",
        f"{TEST_AT}/record-result",
        TEST,
        {"result": "pass"},
        0,
        together=4,
        statuses=(200, 400),
        leaves=changed(TEST),
    ),
    post("an outcome, not a draft", f"{TESTS}/{RECORDED}/record-result", TEST, {"result": "pass"}, 400),
    post("an outcome, unknown", f"{TESTS}/{UNKNOWN}/record-result", TEST, {"result": "pass"}, 404),
    post("an outcome, a fail", f"{TEST_AT}/record-result", TEST, {"result": "fail"}, by="python", leaves=None),
]

AB_AT = f"{ASBUILTS}/{LINKED[ASBUILT]}"
SURVEY = f"{ASBUILTS}/{IN_RANGE}/record-survey"
WRITES += [
    *common("an as-built", ASBUILTS, ASBUILT, LINKED[ASBUILT], {"title": "T"}),
    edit(
        "an as-built, every field",
        AB_AT,
        ASBUILT,
        {
            "title": " Ü ",
            "discipline": "mep",
            "location_description": "l",
            "capture_method": "gnss",
            "instrument": "i",
            "instrument_calibration_ref": "c",
            "accuracy_class": "coarse",
            "accuracy_value": "2",
            "accuracy_unit": "mm",
            "coordinate_system": "s",
            "survey_date": "2026-01-01",
            "surveyed_by": "x",
            "criterion_id": RANGE,
            "measured_value": "2",
            "source_kind": "cde_document",
            "source_ref": "r",
            "deviation_map_uri": "u",
            "status": "superseded",
            "metadata": {"n": 2},
        },
    ),
    edit("an as-built, nulls", AB_AT, ASBUILT, {"discipline": None, "criterion_id": None, "location_id": None}),
    edit("an as-built, a location that is none", AB_AT, ASBUILT, {"location_id": UNKNOWN}, 422, by="python"),
    edit("an as-built, surveyed by patch", AB_AT, ASBUILT, {"status": "surveyed"}, 409),
    edit("an as-built, verified by patch", AB_AT, ASBUILT, {"status": "verified"}, 409),
    edit("an as-built, a verified one reopened", f"{ASBUILTS}/{VERIFIED}", ASBUILT, {"status": "draft"}, 409),
    edit("an as-built, a verified one superseded", f"{ASBUILTS}/{VERIFIED}", ASBUILT, {"status": "superseded"}),
    edit(
        "an as-built, another value after the survey",
        f"{ASBUILTS}/{SURVEYED}",
        ASBUILT,
        {"measured_value": "9", "criterion_id": None},
        409,
    ),
    edit("an as-built, another value once verified", f"{ASBUILTS}/{VERIFIED}", ASBUILT, {"measured_value": "9"}, 409),
    edit("an as-built, the same value after the survey", f"{ASBUILTS}/{SURVEYED}", ASBUILT, {"measured_value": "2"}),
    edit("an as-built, a recorded one", f"{ASBUILTS}/{SEALED_ASBUILT}", ASBUILT, {"title": "T"}, 400),
    delete("an as-built with links", AB_AT, ASBUILT, links=2),
    delete("an as-built that was verified", f"{ASBUILTS}/{VERIFIED}", ASBUILT, 409),
    delete("an as-built that was verified, German", f"{ASBUILTS}/{VERIFIED}", ASBUILT, 409, headers=GERMAN),
    *removal("an as-built", ASBUILTS, ASBUILT, "{ab_own}"),
    post(
        "a survey, within",
        SURVEY,
        ASBUILT,
        {"measured_value": "3.0"},
        check=lambda body: (body["tolerance_result"], body["surveyed_by"]) == ("within", "Meier"),
    ),
    post(
        "a survey, out",
        SURVEY,
        ASBUILT,
        {"measured_value": "3.001"},
        check=lambda body: body["tolerance_result"] == "out_of_tolerance",
    ),
    post(
        "a survey, nothing measured", SURVEY, ASBUILT, {}, check=lambda body: body["tolerance_result"] == "not_assessed"
    ),
    post(
        "a survey, every field",
        SURVEY,
        ASBUILT,
        {
            "measured_value": "2",
            "deviation_value": "0.1",
            "accuracy_value": "1",
            "accuracy_unit": "mm",
            "survey_date": "2026-04-04",
            "notes": "n",
        },
    ),
    post("a survey, the surveyor", f"{AB_AT}/record-survey", ASBUILT, {}),
    post("a survey, a number in another form", SURVEY, ASBUILT, {"measured_value": "2,5"}, by="python", leaves=None),
    post("a survey, twice", SURVEY, ASBUILT, {"measured_value": "2"}, again=200, leaves={f"UPDATE {ASBUILT}": 2}),
    post("a survey, verified", f"{ASBUILTS}/{VERIFIED}/record-survey", ASBUILT, {}, 400),
    post("a survey, verified, German", f"{ASBUILTS}/{VERIFIED}/record-survey", ASBUILT, {}, 400, headers=GERMAN),
    post("a survey, unknown", f"{ASBUILTS}/{UNKNOWN}/record-survey", ASBUILT, {}, 404),
    post("a verification", f"{ASBUILTS}/{SURVEYED}/verify", ASBUILT, {"notes": "n", "ncr_severity": "minor"}),
    post("a verification, out of tolerance", f"{ASBUILTS}/{OUT}/verify", ASBUILT, {}, by="python", leaves=None),
    post("a verification, not surveyed", f"{AB_AT}/verify", ASBUILT, {}, 400),
    post("a verification, unknown", f"{ASBUILTS}/{UNKNOWN}/verify", ASBUILT, {}, 404),
    post("a verification, a foreign project", f"{ASBUILTS}/{SURVEYED}/verify", ASBUILT, {}, 404, who="stranger"),
    post("a verification, no sign-in", f"{ASBUILTS}/{SURVEYED}/verify", ASBUILT, {}, 401, who=None),
    post("a verification, an editor", f"{ASBUILTS}/{SURVEYED}/verify", ASBUILT, {}, 403, who="ann"),
    post(
        "a verification, at once",
        f"{ASBUILTS}/{SURVEYED}/verify",
        ASBUILT,
        {},
        0,
        together=4,
        statuses=(200, 400),
        leaves=changed(ASBUILT),
    ),
]

GATE_AT, HO_AT = f"{GATES}/{extra(60)}", f"{HANDOVERS}/{LINKED[HANDOVER]}"
WRITES += [
    *common("a gate", GATES, GATE, extra(60), {"title": "T"}),
    edit(
        "a gate, every field",
        GATE_AT,
        GATE,
        {
            "point_type": "review",
            "title": " Ü ",
            "description": "d",
            "required_party_role": "ahj",
            "inspection_id": LINKED[INSPECTION],
            "criterion_id": RANGE,
            "attached_kind": "cx_stage",
            "attached_id": "s-1",
            "blocks_progress": False,
            "metadata": {"n": 2},
        },
    ),
    edit(
        "a gate, nulls",
        GATE_AT,
        GATE,
        {"description": None, "inspection_id": None, "criterion_id": None, "attached_kind": None},
    ),
    edit("a gate, a criterion of elsewhere", GATE_AT, GATE, {"criterion_id": "{crit_foreign}"}, 404),
    edit("a gate, an inspection of elsewhere", GATE_AT, GATE, {"inspection_id": made(1, 6)}, 404),
    edit("a gate, a released one", f"{GATES}/{made(6, 2)}", GATE, {"title": "T"}, 400, who="manager"),
    delete("a gate that was released", f"{GATES}/{made(6, 2)}", GATE, 409, who="manager"),
    delete("a gate that was released, German", f"{GATES}/{made(6, 2)}", GATE, 409, who="manager", headers=GERMAN),
    *removal("a gate", GATES, GATE, "{gate_own}"),
    *common("a handover package", HANDOVERS, HANDOVER, LINKED[HANDOVER], {"title": "T"}),
    edit(
        "a handover package, every field",
        HO_AT,
        HANDOVER,
        {
            "title": " Ü ",
            "completion_regime": "practical",
            "completion_type": "partial",
            "section_ref": "s",
            "regime_code": "de_vob",
            "package_refs": [" a ", "ü"],
            "certificate_no": "C-1",
            "metadata": {"n": 2},
        },
    ),
    edit(
        "a handover package, nulls",
        HO_AT,
        HANDOVER,
        {"section_ref": None, "regime_code": None, "package_refs": None, "certificate_no": None},
    ),
    edit("a handover package, no such code", HO_AT, HANDOVER, {"regime_code": "DE"}, 422, by="python"),
    edit("a handover package, an issued one", f"{HANDOVERS}/{ISSUED}", HANDOVER, {"title": "T"}, 400),
    delete("a handover package with links", HO_AT, HANDOVER, links=2),
    delete("a handover package that was issued", f"{HANDOVERS}/{ISSUED}", HANDOVER, 409),
    delete("a handover package with a gate", f"{HANDOVERS}/{GATED}", HANDOVER, 409),
    delete("a handover package with a gate, German", f"{HANDOVERS}/{GATED}", HANDOVER, 409, headers=GERMAN),
    *removal("a handover package", HANDOVERS, HANDOVER, "{ho_own}"),
]

CASES += WRITES

_INSPECTION, _MATERIAL = INSPECTIONS + "/{inspection_id}", MATERIALS + "/{material_id}"
_TEST, _ASBUILT = TESTS + "/{result_id}", ASBUILTS + "/{record_id}"
_CRITERION, _GATE = CRITERIA + "/{criterion_id}", GATES + "/{gate_id}"
_HANDOVER = HANDOVERS + "/{package_id}"

RECORDS = {
    f"{method} {path}": name
    for path, name in (
        (_CRITERION, "crit"),
        (_INSPECTION, "insp"),
        (_MATERIAL, "mat"),
        (_TEST, "test"),
        (_ASBUILT, "ab"),
        (_GATE, "gate"),
        (_HANDOVER, "ho"),
    )
    for method in ("PATCH", "DELETE")
}
RECORDS |= {
    f"POST {_INSPECTION}/record-result": "insp",
    f"POST {_MATERIAL}/review": "mat",
    f"POST {_TEST}/record-result": "test",
    f"POST {_ASBUILT}/record-survey": "ab",
    f"POST {_HANDOVER}/revoke": "issued",
}
# Most records of the cases are in the own project, which ann may not open.
BASE = {
    route: re.sub(r"{\w+}", f"{{{name}_shared}}", route.partition(" ")[2]) for route, name in RECORDS.items()
}
BODY = {
    "POST " + CRITERIA: {**NEW_CRITERION, "project_id": "{project_id}"},
    "PATCH " + _CRITERION: {"title": "T"},
    "PATCH " + _INSPECTION: {"title": "T"},
    "PATCH " + _MATERIAL: {"name": "N"},
    "PATCH " + _TEST: {"title": "T"},
    "PATCH " + _ASBUILT: {"title": "T"},
    "PATCH " + _GATE: {"title": "T"},
    "PATCH " + _HANDOVER: {"title": "T"},
    f"POST {_INSPECTION}/record-result": {"result": "pass"},
    f"POST {_MATERIAL}/review": {"decision": "pass"},
    f"POST {_TEST}/record-result": {"result": "pass"},
    f"POST {_ASBUILT}/record-survey": {},
    f"POST {_ASBUILT}/verify": {},
}

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    ("POST /api/v1/construction-control/asbuilt/{record_id}/verify",),
    Reader(("lead",), refused=404, by="rust"),
)


REVOKED = {**changed(HANDOVER), "INSERT oe_activity_log": 1}


def _revoke(name: str, row: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", REVOKED if expect == 200 else {})
    return write("POST", name, f"{HANDOVERS}/{row}/revoke", expect, None, **how)


CASES += [
    _revoke("revoke an issued certificate", ISSUED),
    _revoke("revoke a draft package", LINKED[HANDOVER], 400),
    _revoke("revoke a ready package", GATED, 400),
    _revoke("revoke an unknown package", extra(999), 404),
    _revoke("revoke a package of an outsider", ISSUED, 404, who="stranger"),
    _revoke("revoke, viewer", ISSUED, 403, who="viewer"),
    _revoke("revoked twice", ISSUED, again=400, leaves=REVOKED),
]


# Creating records. The number is the highest of the project plus one.
NEW = {
    INSPECTIONS: ({"inspection_type": "wir", "title": "Neu"}, INSPECTION, "cc inspection"),
    MATERIALS: ({"name": "Neu"}, MATERIAL, "a material"),
    TESTS: ({"title": "Neu"}, TEST, "a test"),
    ASBUILTS: ({"title": "Neu"}, ASBUILT, "an as-built"),
    HANDOVERS: ({"title": "Neu"}, HANDOVER, "a package"),
}
EVERY = {
    INSPECTIONS: {
        "party_role": "ahj",
        "intervention_point": "hold",
        "description": " d ",
        "location_description": "Achse A",
        "activity_id": "act-1",
        "criterion_id": RANGE,
        "scheduled_at": "2026-05-01",
    },
    MATERIALS: {
        **dict.fromkeys(
            ("material_type", "spec_grade", "manufacturer", "supplier", "supplier_id", "product_code"), "p"
        ),
        **dict.fromkeys(("cert_number", "cert_issuer", "cert_document_id", "dop_number", "batch_number"), "c"),
        **dict.fromkeys(("heat_number", "lot_number", "quantity", "unit", "po_id", "gr_id", "gr_item_id"), "q"),
        "cert_type": "3.1",
        "ce_marking": True,
        "ukca_marking": True,
        "issued_at": "2020-01-01",
        "valid_from": "2020-01-01",
        "valid_until": "2020-12-31",
        "criterion_id": RANGE,
        "status": "submitted",
        "received_at": "2020-02-01",
    },
    TESTS: {
        **dict.fromkeys(("description", "sample_id", "test_method", "lab_name", "lab_accreditation"), "x"),
        **dict.fromkeys(("measured_value", "unit", "sampled_at", "inspection_id"), "7"),
        "material_record_id": LINKED[MATERIAL],
        "criterion_id": RANGE,
        "is_accredited": True,
        "specimen_age_days": 28,
        "calibration_id": UNKNOWN,
    },
    ASBUILTS: {
        **dict.fromkeys(("discipline", "location_description", "instrument", "instrument_calibration_ref"), "x"),
        **dict.fromkeys(("accuracy_value", "accuracy_unit", "coordinate_system", "survey_date", "surveyed_by"), "1"),
        "capture_method": "gnss",
        "accuracy_class": "survey",
        "criterion_id": RANGE,
        "measured_value": "12",
        "source_kind": "cde_document",
        "source_ref": UNKNOWN,
        "deviation_map_uri": "s3://map",
    },
    HANDOVERS: {
        "completion_regime": "practical",
        "completion_type": "partial",
        "section_ref": "B",
        "regime_code": "vob_b",
        "package_refs": [" P-2 ", "P-1"],
    },
}
for path, (small, table, what) in NEW.items():
    body = {"project_id": "{own}", **small}
    full = {**body, **EVERY[path], "metadata": {"z": 1, "a": ["ü", None]}}
    one = {f"INSERT {table}": 1}
    CASES += [
        write("POST", f"{what}, the defaults", path, 201, body, leaves=one),
        write("POST", f"{what}, every field", path, 201, full, leaves=one),
        write("POST", f"{what}, nulls", path, 201, {**body, "element": None}, leaves=one),
        write(
            "POST",
            f"{what}, a linked element",
            path,
            201,
            {**body, "element": {"element_name": "W"}},
            by="python",
            leaves={**one, f"INSERT {ELEMENT}": 1},
        ),
        write("POST", f"{what}, no title", path, 422, {"project_id": "{own}"}, by="python"),
        write("POST", f"{what}, a foreign project", path, 404, {**body, "project_id": "{foreign}"}, who="stranger"),
        write("POST", f"{what}, no sign-in", path, 401, body, who=None),
        write("POST", f"{what}, a viewer", path, 403, body, who="viewer"),
        write("POST", f"{what}, twice", path, 201, body, again=201, leaves={f"INSERT {table}": 2}),
        write("POST", f"{what}, at once", path, 201, body, together=4, leaves={f"INSERT {table}": 4}),
    ]
    BODY["POST " + path] = {**small, "project_id": "{project_id}"}
for path in (INSPECTIONS, MATERIALS, TESTS, ASBUILTS):
    small, table, what = NEW[path]
    body = {"project_id": "{own}", **small}
    CASES += [
        write("POST", f"{what}, an unknown criterion", path, 404, {**body, "criterion_id": UNKNOWN}, by="python"),
        write(
            "POST",
            f"{what}, another project's criterion",
            path,
            404,
            {**body, "project_id": "{shared}", "criterion_id": RANGE},
        ),
    ]
CASES += [
    write(
        "POST",
        "a material, a window upside down",
        MATERIALS,
        422,
        {"project_id": "{own}", "name": "N", "valid_from": "2021-01-01", "valid_until": "2020-01-01"},
        by="python",
    ),
    write(
        "POST",
        "a test, an unknown material",
        TESTS,
        404,
        {"project_id": "{own}", "title": "T", "material_record_id": UNKNOWN},
        by="python",
    ),
    write(
        "POST",
        "a test, another project's material",
        TESTS,
        404,
        {"project_id": "{shared}", "title": "T", "material_record_id": LINKED[MATERIAL]},
    ),
]
