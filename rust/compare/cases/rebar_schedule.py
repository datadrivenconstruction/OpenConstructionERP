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
        world.objects["ins_" + number[-1]] = await world.add(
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
    await seed_pages(world)


async def seed_pages(world: World) -> None:
    """A member of the company project with a replaced drawing, ties, zones and bars."""
    company, ann = world.projects["company"], world.people["ann"]
    for key, current, revision in (("sheet_old", False, "A"), ("sheet_new", True, "B")):
        world.objects[key] = await world.add(
            "oe_documents_sheet",
            project_id=company,
            document_id=UNKNOWN,
            page_number=9,
            is_current=current,
            sheet_number="K-9",
            sheet_title="Stützen",
            revision=revision,
            created_by=ann,
        )
    await world.add(
        "oe_rebar_member",
        id=MEMBER.format(3),
        project_id=company,
        name="Stütze K",
        sheet_id=world.objects["sheet_old"],
        drawing_number="K-9",
        drawing_revision="A",
        width_mm=D("400.0"),
        length_mm=D("3000.0"),
        tie_zones=json.dumps(
            [{"length_mm": "600", "spacing_mm": "100"}, {"length_mm": "1750.0", "spacing_mm": "200"}]
        ),
        ties=json.dumps([{"bar_mark": "T1", "per_set": 2}, {"bar_mark": "T9", "per_set": 1}]),
        inspection_ids=json.dumps([world.objects["ins_1"]]),
    )
    for at, mark, shape, member, position in (
        (11, "T1", "51", 3, None),
        (12, "L1", "00", 3, None),
        (13, "L2", "11", None, None),
        (14, "X1", "zz", None, None),
    ):
        await world.add(
            "oe_rebar_bbs_entry",
            id=BAR.format(at),
            project_id=company,
            member="Stütze K",
            member_id=None if member is None else MEMBER.format(member),
            bar_mark=mark,
            diameter_mm=D("10.00"),
            shape_standard="BS8666",
            shape_code=shape,
            dim_a=D("350.0"),
            dim_b=D("350.0"),
            dim_c=D("100.0"),
            members_count=1,
            bars_per_member=20,
            lap_length_mm=D("400.0"),
            cut_length_mm=D("1400.0"),
            unit_weight_kg_m=D("0.7000"),
            total_length_m=D("28.000"),
            weight_kg=D("17.262"),
            boq_position_id=position,
        )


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
            # Construction control has inspections in this project as well.
            (
                len(body["sheets"]),
                [row["inspection_number"] for row in body["inspections"] if row["inspection_number"][:6] == "INS-00"],
            )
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


def send(name: str, path: str, body: Any = None, expect: int = 200, method: str = "POST", **how: Any) -> Case:
    return Case(name, ROOT + path, method=method, body=body, expect=expect, **how)


NEW_BAR = {
    "project_id": "{shared}",
    "member": "  Wall W1 ",
    "bar_mark": "W1",
    "diameter_mm": 12,
    "shape_standard": "BS8666",
    "shape_code": "11",
    "dim_a": 500,
    "dim_b": "300.25",
    "members_count": 3,
    "bars_per_member": 7,
    "steel_grade": "B500B",
    "lap_length_mm": 600,
    "boq_position_id": UNKNOWN,
    "notes": "Wand",
}
NEW_MEMBER = {
    "project_id": "{company}",
    "name": " Stütze N ",
    "sheet_id": "{sheet_new}",
    "width_mm": 400,
    "depth_mm": "400.25",
    "length_mm": 2400,
    "cover_mm": 0,
    "lap_note": "unten",
    "tie_zones": [{"spacing_mm": 100, "length_mm": 600}, {"length_mm": 1700, "spacing_mm": 300}],
    "ties": [{"per_set": 2, "bar_mark": "T1"}, {"bar_mark": "T2"}],
    "inspection_ids": ["{ins_2}", "{ins_1}", "{ins_2}"],
}
ADDED = {"INSERT oe_rebar_bbs_entry": 1}
BBS = "bbs/validation?project_id="
ONE = "bbs/" + BAR.format(4)
PAGE = "members/page?project_id={company}"
K = "members/" + MEMBER.format(3)

CASES += [
    *(
        case(f"check {tail}", BBS + tail)
        for tail in ("{shared}", "{shared}&lap_multiple=20&tolerance_pct=0", "{shared}&lap_multiple=62.5")
    ),
    case("check with a slash", "bbs/validation/?project_id={shared}"),
    case("check an unknown shape and a long lap", BBS + "{company}", who="lead"),
    case("check in German", BBS + "{company}&lap_multiple=50", who="lead", headers={"Accept-Language": "de"}),
    case("check nothing", BBS + "{foreign}", 404),
    *(refused(BBS + "{shared}&" + bad) for bad in ("lap_multiple=0", "lap_multiple=201", "tolerance_pct=-1")),
    send("add a bar mark", "bbs", NEW_BAR, 201, leaves=ADDED),
    send("add a bar mark with a slash, defaults", "bbs/", {
        "project_id": "{shared}", "member": "W2", "bar_mark": "1", "diameter_mm": "8.005",
        "shape_standard": "BS8666", "shape_code": "99", "dim_a": "1234.5",
    }, 201, leaves=ADDED),
    send("add a bar mark twice", "bbs", NEW_BAR, 201, again=409),
    send("add a bar mark at once", "bbs", NEW_BAR, 201, together=4, statuses=(201, 409), leaves=ADDED),
    send("add a mark that is there", "bbs", NEW_BAR | {"member": "Column C9", "bar_mark": "D1"}, 409, leaves={}),
    *(
        send(
            f"add a bar mark, bad {name}", "bbs", NEW_BAR | change, 422, by="python", leaves={},
        )
        for name, change in (
            ("diameter", {"diameter_mm": 0}),
            ("large diameter", {"diameter_mm": 101}),
            ("shape", {"shape_code": "zz"}),
            ("standard", {"shape_standard": "NONE"}),
            ("missing dimension", {"dim_b": None}),
            ("count", {"members_count": None}),
        )
    ),
    # A diameter that rounds to nothing is more than nothing when it is checked.
    send("add a bar mark, tiny diameter", "bbs", NEW_BAR | {"diameter_mm": "0.004"}, 201, by="python", leaves=ADDED),
    send("add a bar mark, viewer", "bbs", NEW_BAR, 403, who="viewer", leaves={}),
    send("add a bar mark to a foreign project", "bbs", NEW_BAR | {"project_id": "{foreign}"}, 404, leaves={}),
    send("change nothing of a bar mark", ONE, {}, method="PATCH", leaves={"UPDATE oe_rebar_bbs_entry": 1}),
    send("send a bar mark as it is", ONE, {"diameter_mm": 8, "notes": None}, method="PATCH"),
    send("move a bar mark to another member", ONE, {"member": "Other", "bars_per_member": 5}, method="PATCH"),
    send("reshape a bar mark", ONE, {
        "shape_code": "13", "dim_a": 400, "dim_b": "200.05", "dim_c": 400, "diameter_mm": "20",
    }, method="PATCH"),
    send("clear the texts of a bar mark", ONE, {
        "steel_grade": None, "notes": None, "lap_length_mm": None, "member": None, "members_count": None,
    }, method="PATCH"),
    send("take a needed dimension away", ONE, {"dim_a": None}, 422, method="PATCH", by="python", leaves={}),
    send("rename onto another mark", ONE, {"bar_mark": "D1"}, 409, method="PATCH", by="python", leaves={}),
    send("change a bar mark at once", ONE, {"notes": "x"}, method="PATCH", together=4),
    send("change no bar mark", "bbs/" + BAR.format(99), {}, 404, method="PATCH", leaves={}),
    send("change someone else's bar mark", "bbs/" + BAR.format(3), {}, 404, method="PATCH", who="stranger", leaves={}),
    case("page of a member", f"{PAGE}&member_id={MEMBER.format(3)}", who="lead"),
    case("page of a member by name", f"{PAGE}&name=st%C3%BCtze%20k", who="lead"),
    case("page by name, slash", "members/page/?project_id={company}&name=%20St%C3%BCtze%20K%20", who="lead"),
    case("page of a name without a member", f"{PAGE}&name=Nobody", who="lead"),
    case("page of a member of another project", f"{PAGE}&member_id={MEMBER.format(1)}", 404, who="lead", by="python"),
    case("page of nothing", PAGE, 422, who="lead", by="python"),
    case("page of an empty name", f"{PAGE}&name=", 422, who="lead", by="python"),
    case("page of a foreign project", "members/page?project_id={foreign}&name=a", 404),
    send("add a member", "members", NEW_MEMBER, 201, who="lead", leaves={"INSERT oe_rebar_member": 1}),
    send("add a bare member and take a bar", "members/", {
        "project_id": "{company}", "name": "Stütze K2", "entry_ids": [BAR.format(13), BAR.format(13)],
    }, 201, who="lead", leaves={"INSERT oe_rebar_member": 1, "UPDATE oe_rebar_bbs_entry": 1}),
    send("add a member twice", "members", NEW_MEMBER, 201, who="lead", again=409),
    send("add a member that is there", "members", NEW_MEMBER | {"name": "Stütze K"}, 409, who="lead", by="python"),
    send("add a member with a taken bar", "members", NEW_MEMBER | {"entry_ids": [BAR.format(11)]}, 409,
         who="lead", by="python", leaves={}),
    send("add a member with a foreign sheet", "members", NEW_MEMBER | {"sheet_id": UNKNOWN}, 422,
         who="lead", by="python", leaves={}),
    send("add a member with a foreign inspection", "members", NEW_MEMBER | {"inspection_ids": [UNKNOWN]}, 422,
         who="lead", by="python", leaves={}),
    send("add a member with a narrow zone", "members",
         NEW_MEMBER | {"tie_zones": [{"length_mm": 600, "spacing_mm": "9.9"}]}, 422,
         who="lead", by="python", leaves={}),
    send("add a member, viewer", "members", NEW_MEMBER, 403, who="viewer", leaves={}),
    send("change nothing of a member", K, {}, method="PATCH", who="lead", leaves={}),
    send("send a member as it is", K, {"width_mm": 400, "name": None, "tie_zones": None}, method="PATCH", who="lead"),
    send("change a member", K, {
        "name": "Stütze K3", "sheet_id": "{sheet_new}", "length_mm": 2350, "cover_mm": "35", "lap_note": "oben",
        "ties": [{"bar_mark": "T1", "per_set": 1}], "inspection_ids": None,
    }, method="PATCH", who="lead"),
    send("clear the drawing of a member", K, {"sheet_id": None, "width_mm": None}, method="PATCH", who="lead"),
    send("change ties without a count", K, {"ties": [{"bar_mark": "T1"}]}, 500, method="PATCH",
         who="lead", by="python"),
    send("change no member", "members/" + MEMBER.format(99), {}, 404, method="PATCH", by="python"),
    send("change someone else's member", "members/" + MEMBER.format(2), {}, 404, method="PATCH",
         who="stranger", leaves={}),
    send("link bars", K + "/bars", {"entry_ids": [BAR.format(13), BAR.format(11)]}, who="lead",
         leaves={"UPDATE oe_rebar_bbs_entry": 1}),
    send("link bars at once", K + "/bars", {"entry_ids": [BAR.format(13)]}, who="lead", together=4),
    send("link a bar of another project", K + "/bars", {"entry_ids": [BAR.format(4)]}, 404, who="lead",
         by="python", leaves={}),
    send("link no bar", K + "/bars", {"entry_ids": []}, 422, who="lead", by="python", leaves={}),
    send("unlink a bar", f"{K}/bars/{BAR.format(11)}", method="DELETE", who="lead",
         leaves={"UPDATE oe_rebar_bbs_entry": 1}, again=404),
    send("unlink a bar that is not linked", f"{K}/bars/{BAR.format(13)}", None, 404, method="DELETE",
         who="lead", by="python", leaves={}),
]
BASE |= {
    "PATCH " + ROOT + "bbs/{entry_id}": ROOT + ONE,
    "PATCH " + ROOT + "members/{member_id}": ROOT + "members/" + MEMBER.format(1),
    "POST " + ROOT + "members/{member_id}/bars": ROOT + "members/" + MEMBER.format(1) + "/bars",
    "DELETE " + ROOT + "members/{member_id}/bars/{entry_id}": ROOT + "members/" + MEMBER.format(1)
    + "/bars/" + BAR.format(1),
}
BODY = {
    **{f"POST {ROOT}bbs{slash}": NEW_BAR | {"project_id": "{project_id}"} for slash in ("", "/")},
    **{f"POST {ROOT}members{slash}": {"project_id": "{project_id}", "name": "Neu"} for slash in ("", "/")},
    "PATCH " + ROOT + "bbs/{entry_id}": {"notes": "x"},
    "PATCH " + ROOT + "members/{member_id}": {"lap_note": "x"},
    "POST " + ROOT + "members/{member_id}/bars": {"entry_ids": [BAR.format(1)]},
}
QUERY = {
    f"GET {ROOT}members/page{slash}": "&name=Column%20C9" for slash in ("", "/")
}
