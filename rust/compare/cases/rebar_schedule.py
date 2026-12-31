"""Reinforcement: imported bending files, the manual bar bending schedule and the vocabularies."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_documents_sheet",
    "oe_cc_inspection",
    "oe_rebar_shape",
    "oe_rebar_schedule_import",
    "oe_rebar_bbs_entry",
    "oe_rebar_member",
]
ROOT = "/api/v1/rebar-schedule/"
BAR = "4eba0000-0000-4000-8000-0000000000{:02}"
MEMBER = "4eba0000-0000-4000-8001-0000000000{:02}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    ann = world.people["ann"]
    for n, current in ((2, True), (1, True), (3, False)):
        await world.add(
            "oe_documents_sheet",
            # Not in the project whose sheets the cases of documents count.
            project_id=world.projects["company"],
            document_id=UNKNOWN,
            page_number=n,
            is_current=current,
            sheet_number=None if n == 2 else f"S-{n}",
            sheet_title="Decke über EG",
            created_by=ann,
        )
    for number in ("INS-001", "INS-002"):
        await world.add(
            "oe_cc_inspection",
            # Not in the project whose inspections the cases of construction control count.
            project_id=world.projects["company"],
            inspection_number=number,
            inspection_type="rebar",
            title="Bewehrungsabnahme",
        )

    async def imported(at: int, project_id: str = project, **values: Any) -> str:
        row = {
            "project_id": project_id,
            "filename": f"Liste {at}.abs",
            "content_sha256": f"{at:064d}",
            "encoding": "ascii",
            "created_at": START + timedelta(minutes=at),
            **values,
        }
        return await world.add("oe_rebar_schedule_import", **row)

    full = await imported(
        1,
        record_count=5,
        total_weight_kg=D("1234.500"),
        validation_status="warnings",
        warning_count=2,
        created_by=world.people["ann"],
    )
    await imported(2, encoding="cp1252", validation_status="passed")
    world.objects["import_id"] = full
    world.objects["import_id_foreign"] = await imported(3, project_id=world.projects["foreign"])

    async def shape(line: int, group: str, **values: Any) -> None:
        await world.add(
            "oe_rebar_shape",
            import_id=full,
            project_id=project,
            line_no=line,
            super_group=group,
            raw=f"{group}@Hj@r1@ ä",
            checksum_ok=values.pop("checksum_ok", True),
            **values,
        )

    geometry = {"kind": "segments", "segments": [{"length": 400.0, "angle": 90.0}, {"length": 1250.5}]}
    await shape(
        1,
        "BF2D",
        drawing_ref="S-101",
        position="1",
        length_mm=D("2450.00"),
        quantity=12,
        weight_kg=D("2.1756"),
        diameter_mm=D("12.00"),
        steel_grade="B500B",
        bending_roller_mm=D("48.00"),
        geometry=json.dumps(geometry),
        block_layout="HGC",
    )
    await shape(2, "BF2D", quantity=7, weight_kg=D("0.0001"), diameter_mm=D("12.00"))
    await shape(
        3,
        "BF3D",
        quantity=3,
        weight_kg=D("15.4000"),
        diameter_mm=D("10.00"),
        layer=2,
        stagger_group="A",
        geometry="null",
    )
    await shape(4, "BFMA", mesh_type="Q257A", width_mm=D("2300.00"), height_mm=D("6000.00"), checksum_ok=False)
    await shape(5, "BF2D", diameter_mm=D("32.00"))

    async def bar(member: str, mark: str, diameter: str, total: str, weight: str, **values: Any) -> None:
        row = {
            "project_id": project,
            "member": member,
            "bar_mark": mark,
            "diameter_mm": D(diameter),
            "shape_standard": "BS8666",
            "shape_code": "00",
            "dim_a": D("2500.0"),
            "members_count": 2,
            "bars_per_member": 4,
            "cut_length_mm": D("2500.0"),
            "unit_weight_kg_m": D("0.6165"),
            "total_length_m": D(total),
            "weight_kg": D(weight),
            **values,
        }
        await world.add("oe_rebar_bbs_entry", **row)

    await bar(
        "Column C1",
        "T1",
        "10.00",
        "20.000",
        "12.330",
        steel_grade="B500B",
        lap_length_mm=D("450.0"),
        notes="Stütze",
        created_by=world.people["ann"],
    )
    await bar("Column C1", "B1", "12.50", "0.001", "0.001", dim_b=D("0.0"), dim_e=D("12.5"))
    await bar("Beam B2", "B1", "100.00", "1234567.125", "99999.999")
    await bar("Beam B2", "B2", "10.00", "0.000", "0.000")
    await bar("Slab", "S1", "8.00", "3.300", "1.305")
    for at, where in ((1, "shared"), (2, "foreign")):
        await world.add(
            "oe_rebar_member", id=MEMBER.format(at), project_id=world.projects[where], name=f"Stütze {at}",
            tie_zones="[]", ties="[]", inspection_ids="[]",
        )  # fmt: skip
    for at, where, member in ((1, "shared", 1), (2, "shared", 1), (3, "foreign", 2), (4, "shared", None)):
        await bar(
            "Column C9", f"D{at}", "8.00", "1.000", "0.395", id=BAR.format(at), project_id=world.projects[where],
            member_id=None if member is None else MEMBER.format(member),
        )  # fmt: skip


def case(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case(name, ROOT + path, expect=expect, **how)


def refused(path: str) -> Case:
    return case(f"refused {path}", path, 422, by="python")


def both(path: str, query: str = "") -> list[Case]:
    return [case(f"{path}{slash}{query}", f"{path}{slash}{query}") for slash in ("", "/")]


EMPTY = [
    case("no imports yet", "imports?project_id={shared}"),
    case("no bars yet", "bbs?project_id={shared}", check=lambda body: body["total_weight_kg"] == "0"),
]
CASES = [
    *both("super-groups"),
    *both("shape-codes"),
    *both("members/options", "?project_id={shared}"),
    Case(
        "members/options with inspections",
        ROOT + "members/options?project_id={company}",
        who="lead",
        check=lambda body: (
            (len(body["sheets"]), [row["inspection_number"] for row in body["inspections"]])
            == (2, ["INS-002", "INS-001"])
        ),
    ),
    refused("members/options"),
    *both("imports", "?project_id={shared}"),
    *both("bbs", "?project_id={shared}"),
    *(
        case(f"imports, {query}", "imports?project_id={shared}&" + query)
        for query in (
            "limit=1",
            "limit=1&offset=1",
            "offset=9",
            "validation_status=warnings",
            "validation_status=none",
        )
    ),
    *(refused("imports?project_id={shared}&" + query) for query in ("limit=201", "limit=0", "offset=-1")),
    refused("imports"),
    refused("bbs"),
    case(
        "totals by diameter",
        "bbs?project_id={shared}",
        check=lambda body: (
            [total["diameter_mm"] for total in body["totals_by_diameter"]] == ["8", "1E+1", "12.5", "1E+2"]
        ),
    ),
    case("one import", "imports/{import_id}"),
    case("shapes", "imports/{import_id}/shapes"),
    case("cutting", "imports/{import_id}/cutting"),
    *(
        case(f"shapes, {query}", "imports/{import_id}/shapes?" + query)
        for query in (
            "limit=2",
            "limit=2&offset=2",
            "offset=50",
            "super_group=BF2D",
            "super_group=XXXX",
        )
    ),
    refused("imports/{import_id}/shapes?limit=1001"),
    refused("imports/{import_id}/shapes?super_group=TOOLONG"),
    *(
        case(f"foreign import {tail}", "imports/{import_id_foreign}" + tail, 404)
        for tail in ("", "/shapes", "/cutting")
    ),
    *(
        case(f"unknown import {tail}", f"imports/{UNKNOWN}" + tail, 404, by="python")
        for tail in ("", "/shapes", "/cutting")
    ),
]


def drop(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, ROOT + path, method="DELETE", expect=expect, **how)


ONE_BAR = {"DELETE oe_rebar_bbs_entry": 1}
FREED = {"DELETE oe_rebar_member": 1, "UPDATE oe_rebar_bbs_entry": 2}
CASES += [
    drop("delete a bar mark", "bbs/" + BAR.format(4), leaves=ONE_BAR, again=404),
    drop("delete a bar mark at once", "bbs/" + BAR.format(4), together=4, statuses=(204, 404)),
    drop("delete someone else's bar mark", "bbs/" + BAR.format(3), 404, who="stranger", leaves={}),
    drop("delete no bar mark", "bbs/" + BAR.format(99), 404, leaves={}),
    drop("delete a bar mark, viewer", "bbs/" + BAR.format(4), 403, who="viewer", leaves={}),
    drop("delete a bar mark, no sign-in", "bbs/" + BAR.format(4), 401, who=None),
    drop("delete a member", "members/" + MEMBER.format(1), leaves=FREED),
    drop("delete someone else's member", "members/" + MEMBER.format(2), 404, who="stranger", leaves={}),
    drop("delete no member", "members/" + MEMBER.format(99), 404, by="python"),
]
BASE = {
    "DELETE " + ROOT + "bbs/{entry_id}": ROOT + "bbs/" + BAR.format(4),
    "DELETE " + ROOT + "members/{member_id}": ROOT + "members/" + MEMBER.format(1),
}
