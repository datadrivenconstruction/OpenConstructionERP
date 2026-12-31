"""Off-site units: the register, one unit and its events, the board and the figures."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_prefab_production_event", "oe_prefab_unit"]
API = "/api/v1/prefab/"
ID = "7c2e0000-0000-4000-8011-{:012d}"
UNKNOWN = ID.format(999)
LINKED, BY_ASSEMBLY, BARE, ODD_RATE, FOREIGN, GONE = (ID.format(i) for i in range(1, 7))
POSITION, BROKEN, ASSEMBLY, BILL = (ID.format(i) for i in range(21, 25))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    async def add(table: str, ident: str, **values: Any) -> None:
        await world.add(table, id=ident, **values)

    await add(
        "oe_boq_boq",
        BILL,
        project_id=world.projects["shared"],
        name="units",
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )
    for ident, ordinal, rate in ((POSITION, "1", "1234.565"), (BROKEN, "2", "n/a")):
        await add(
            "oe_boq_position",
            ident,
            boq_id=BILL,
            ordinal=ordinal,
            description="unit",
            unit="pcs",
            quantity="1",
            unit_rate=rate,
            total="0",
            source="manual",
            classification="{}",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=int(ordinal),
            version=1,
        )
    await add(
        "oe_assemblies_assembly",
        ASSEMBLY,
        code="PF-1",
        name="pod",
        category="prefab",
        unit="pcs",
        total_rate="900",
        currency="EUR",
        description="",
        classification="{}",
        bid_factor="1.0",
        regional_factors="{}",
        parameters="[]",
        is_template=True,
        is_active=True,
        metadata="{}",
    )

    async def unit(ident: str, ref: str, status: str, at: int, project: str = "shared", **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        row = {"project_id": world.projects[project], "ref": ref, "unit_type": "module", "status": status}
        await add("oe_prefab_unit", ident, created_at=moment, updated_at=START, **{**row, **values})

    await unit(
        LINKED,
        "POD-02",
        "qa",
        1,
        unit_type="pod",
        boq_position_id=POSITION,
        assembly_id=ASSEMBLY,
        target_install_date=date(2026, 7, 1),
        drawing_ref="A-101",
        bim_element_ids=json.dumps(["w1", "w2"]),
        notes="S\u00fcd \u2013 level 3",
        created_by=world.people["ann"],
        qr_token="qr-compare-0001",
        delivery_note_ref="DN 7",
        element_ref="P-12",
    )
    await unit(BY_ASSEMBLY, "POD-01", "in_production", 2, assembly_id=ASSEMBLY, bim_element_ids="[]")
    await unit(BARE, "SIP-03", "installed", 3, unit_type="panel", boq_position_id=GONE, assembly_id=ASSEMBLY)
    await unit(ODD_RATE, "X-04", "shelved", 4, unit_type="skid", boq_position_id=BROKEN)
    await unit(GONE, "Z-05", "design", 5, boq_position_id=POSITION, bim_element_ids="null")
    await unit(FOREIGN, "F-1", "delivered", 6, project="foreign")

    for n, (stage, before) in enumerate(
        (("approved_for_production", "design"), ("in_production", "approved_for_production"), ("qa", None))
    ):
        await add(
            "oe_prefab_production_event",
            ID.format(40 + n),
            unit_id=LINKED,
            stage=stage,
            from_stage=before,
            at=START + timedelta(hours=n),
            note="checked" if n else None,
            created_by=world.people["ann"] if n else None,
        )


def of_project(name: str, tail: str, **how: Any) -> list[Case]:
    path = f"{API}{tail}?project_id="
    return [
        Case(f"{name} of the project", path + "{shared}", **how),
        Case(f"{name} of an empty project", path + "{own}", who="lead"),
        Case(f"{name}, somebody else's project", path + "{shared}", who="stranger", expect=404),
        Case(f"{name}, foreign project, administrator", path + "{foreign}", who="admin"),
        Case(f"{name} by a viewer", path + "{shared}", who="viewer"),
        Case(f"{name} without the permission", path + "{shared}", who="field_worker", expect=403),
        Case(f"{name} without sign-in", path + "{shared}", who=None, expect=401),
        Case(f"{name} without a project", API + tail, expect=422, by="python"),
    ]


def of_unit(name: str, tail: str) -> list[Case]:
    path = API + "units/"
    return [
        Case(f"{name} of a linked unit", path + LINKED + tail),
        Case(f"{name} of a unit valued by its assembly", path + BY_ASSEMBLY + tail),
        Case(f"{name} of a unit whose position is gone", path + BARE + tail),
        Case(f"{name} of a unit with a rate that is none", path + ODD_RATE + tail),
        Case(f"{name} of an unknown unit", path + UNKNOWN + tail, expect=404),
        Case(f"{name}, somebody else's project", path + LINKED + tail, who="stranger", expect=404),
        Case(f"{name}, foreign unit, administrator", path + FOREIGN + tail, who="admin"),
        Case(f"{name} without the permission", path + LINKED + tail, who="field_worker", expect=403),
        Case(f"{name} without sign-in", path + LINKED + tail, who=None, expect=401),
    ]


LIST = API + "units/?project_id={shared}"
CASES = [
    Case("stages", API + "stages", check=lambda body: len(body["stages"]) == 7),
    Case("stages with a slash", API + "stages/", who="viewer"),
    Case("stages without the permission", API + "stages", who="field_worker", expect=403),
    Case("stages without sign-in", API + "stages/", who=None, expect=401),
    *of_project("units", "units", check=lambda body: [row["ref"] for row in body][:2] == ["POD-01", "POD-02"]),
    *of_project("units with a slash", "units/"),
    *of_project("figures", "stats", check=lambda body: body["total"] == 5),
    *of_project("figures with a slash", "stats/"),
    *of_project("board", "board", check=lambda body: body["columns"][-1]["stage"] == "shelved"),
    *of_project("board with a slash", "board/"),
    Case("units by status", LIST + "&status=qa", check=lambda body: body[0]["earned_value"] == "617.28"),
    Case("units by type", LIST + "&type=module", check=lambda body: len(body) == 2),
    Case("units by an empty status", LIST + "&status=", check=lambda body: body == []),
    Case("a page of units", LIST + "&limit=2&offset=1", check=lambda body: len(body) == 2),
    Case("units after the end", LIST + "&offset=100000", check=lambda body: body == []),
    Case("too many units", LIST + "&limit=101", expect=422, by="python"),
    Case("a negative offset", LIST + "&offset=-1", expect=422, by="python"),
    *of_unit("one unit", ""),
    *of_unit("events", "/events/"),
]
EMPTY = [Case("no units", API + "units/?project_id={shared}", check=lambda body: body == [])]


def delete(name: str, unit: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, API + "units/" + unit, method="DELETE", expect=expect, **how)


ONE_GONE = {"DELETE oe_prefab_unit": 1}

CASES += [
    delete(
        "a unit with its events", LINKED, leaves={"DELETE oe_prefab_unit": 1, "DELETE oe_prefab_production_event": 3}
    ),
    delete("a unit without events", BARE, leaves=ONE_GONE),
    delete("an unknown unit", ID.format(99), 404),
    delete("somebody else's unit", BARE, 404, who="stranger"),
    delete("a unit without the permission", BARE, 403, who="viewer"),
    delete("a unit deleted twice", BARE, again=404, leaves=ONE_GONE),
    delete("a unit deleted four times at once", BARE, 0, together=4, statuses=(204, 404), leaves=ONE_GONE),
]


CHANGED = {"UPDATE oe_prefab_unit": 1}


def patch(name: str, unit: str, body: dict, expect: int = 200, leaves: dict | None = None, **how: Any) -> Case:
    leaves = (CHANGED if expect == 200 else {}) if leaves is None else leaves
    return Case(name, API + "units/" + unit, method="PATCH", body=body, expect=expect, leaves=leaves, **how)


def link(name: str, body: dict, expect: int = 200, leaves: dict | None = None, **how: Any) -> Case:
    return patch(name, f"{BARE}/link", body, expect, leaves, **how)


CASES += [
    patch(
        "every field of a unit",
        BARE,
        {
            "ref": " SIP-09 ",
            "unit_type": "skid",
            "target_install_date": "2026-09-30",
            "drawing_ref": "D-1",
            "bim_element_ids": [" a ", "b"],
            "element_ref": "E-1",
            "notes": "ü",
        },
    ),
    patch(
        "fields emptied",
        BARE,
        {
            "target_install_date": None,
            "drawing_ref": None,
            "bim_element_ids": None,
            "element_ref": None,
            "notes": None,
        },
    ),
    patch("an edit with no field", BARE, {}, leaves={}),
    patch("the reference it has", BARE, {"ref": "SIP-03"}),
    patch("a reference that is taken", BARE, {"ref": "POD-01"}, 409),
    patch("a reference emptied", BARE, {"ref": None}, 0, leaves={}, by="python"),
    patch("a type that is none", BARE, {"unit_type": "house"}, 422, by="python"),
    patch("an unknown unit edited", ID.format(99), {}, 404),
    patch("somebody else's unit edited", BARE, {}, 404, who="stranger"),
    patch("an edit without the permission", BARE, {}, 403, who="viewer"),
    link("linked to a position and an assembly", {"boq_position_id": POSITION, "assembly_id": ASSEMBLY}),
    link("a position taken off", {"boq_position_id": None}),
    link("a link with nothing sent", {}, leaves={}),
    link("an unknown position", {"boq_position_id": ID.format(98)}, 404),
    link("an unknown assembly", {"assembly_id": ID.format(98)}, 404),
    link("a position id that is none", {"boq_position_id": "x"}, 422, by="python"),
    link("a link without the permission", {}, 403, who="viewer"),
]
