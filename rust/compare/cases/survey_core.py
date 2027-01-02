"""Survey register: points, sets, traverses, profiles, control, and what the plan editor reads."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import shipped
from kit import SUCCESS, UNKNOWN, Case, Reader, World

TABLES = [
    "oe_survey_volume",
    "oe_survey_surface",
    "oe_survey_plan_settings",
    "oe_survey_code_library",
    "oe_file_reference",
    "oe_daily_diary_entry",
    "oe_daily_diary_diary",
    "oe_documents_document",
    "oe_documents_photo",
    "oe_survey_control_check",
    "oe_survey_point",
    "oe_survey_point_set",
    "oe_survey_traverse",
    "oe_survey_profile",
    "oe_survey_edit",
    "oe_survey_geodesy",
    "oe_survey_project_crs",
]
ROOT = "/api/v1/survey-core/"
OF = ROOT + "projects/{shared}/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, micro: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=micro)


async def seed(world: World) -> None:
    project = world.projects["shared"]

    async def add(table: str, **values: Any) -> str:
        return await world.add(table, **{"project_id": project, **values})

    first = await add(
        "oe_survey_point_set",
        name='Aufnahme "Süd"',
        source_filename="süd.csv",
        instrument="TS16",
        survey_date=date(2026, 3, 4),
        source_epsg=25832,
        stored_epsg=25832,
        transformed=True,
        rows_read=7,
        point_count=6,
        note="Zeile 1\nZeile 2",
        created_by=world.people["ann"],
        created_at=at(1),
    )
    second = await add("oe_survey_point_set", name="second", created_at=at(2, 120000))
    world.objects["set_id"] = first

    async def point(point_id: str, e: str, n: str, **values: Any) -> str:
        return await add(
            "oe_survey_point",
            point_set_id=values.pop("set", first),
            point_id=point_id,
            e=D(e),
            n=D(n),
            **values,
        )

    benchmark = await point(
        "BM1",
        "356123.4567",
        "5812345.0001",
        z=D("101.2340"),
        kind="benchmark",
        code="BM",
        sigma=D("0.0030"),
        source_line=1,
        description="Höhenbolzen 100%",
    )
    control = await point(
        "CP1", "356100.0000", "5812300.0000", kind="control", source_line=2
    )
    await point(
        "CP2",
        "356200.1000",
        "5812300.2000",
        z=D("0.0000"),
        kind="control",
        source_line=3,
    )
    topo = await point(
        "P_1",
        "356000.5000",
        "5812000.2500",
        z=D("-3.5000"),
        code="EDGE",
        source_line=4,
        description="kerb \\ edge",
    )
    await point(
        "P%2",
        "0.0000",
        "-12.3400",
        z=D("999999.9999"),
        method="polar",
        inputs='{"a": 1}',
    )
    await point("P1", "9999999999.9999", "0.0001", set=second, source_line=1)

    common = {"x": 1, "y": -2.5, "e": 356100, "n": 5812300.125}
    kept: tuple[tuple[str, list[dict[str, Any]], dict[str, Any]], ...] = (
        (
            "shared",
            [
                {"point_id": "Süd 1", **common, "more": 1},
                {"point_id": "b", **common, "use": False},
            ],
            {
                "linear_unit": "ftUS",
                "local_grid_epsg": 25832,
                "residual_tol_mm": D("12.5"),
                "scale_tol_ppm": D("0.5"),
                "csf_height_m": D("-12.345"),
                "reference_distance_m": D("100"),
            },
        ),
        (
            "foreign",
            [
                {"point_id": "a", **common},
                {"point_id": "b", **common, "x": 9, "use": False},
            ],
            {"apply_local_grid": True},
        ),
        ("archived", [{"point_id": "a", **common}], {}),
    )
    for name, points, values in kept:
        await world.add(
            "oe_survey_geodesy",
            project_id=world.projects[name],
            local_points=json.dumps(points),
            **values,
        )
    await system("mine", 25832, local=True)(world)
    for name, point_id in (
        ("mine", "m"),
        ("own", "o"),
        ("company", "c"),
        ("foreign", "f"),
        ("foreign", "g"),
    ):
        of = world.projects[name]
        group = await world.add("oe_survey_point_set", project_id=of, name=name)
        await world.add(
            "oe_survey_point",
            project_id=of,
            point_set_id=group,
            point_id=point_id,
            e=D("8.6821"),
            n=D("50.1109"),
        )

    async def check(
        control_id: str, minutes: int, e: str, n: str, **values: Any
    ) -> str:
        return await add(
            "oe_survey_control_check",
            control_point_id=control_id,
            e=D(e),
            n=D(n),
            created_at=at(minutes),
            **values,
        )

    world.objects["check_id_shared"] = await check(
        control, 1, "356100.0030", "5812299.9960", note="first"
    )
    world.objects |= {
        "control_point_id_shared": control,
        "benchmark": benchmark,
        "topo": topo,
    }
    await check(
        control,
        2,
        "356099.9999",
        "5812300.0000",
        z=D("5.0000"),
        created_by=world.people["ann"],
    )
    await check(
        benchmark,
        3,
        "356123.4867",
        "5812345.0401",
        z=D("101.2300"),
        measured_point_id=control,
    )

    profile = {
        "label": "Kataster",
        "source": "user",
        "traverse_min_ratio": 5000,
        "level_k_mm": D("12.00"),
        "control_tol_mm": D("10.00"),
        "coverage_min_pct": D("95.50"),
    }
    await add("oe_survey_profile", **profile, created_at=at(1))
    await world.add(
        "oe_survey_profile",
        project_id=None,
        label="Workspace",
        source="pack",
        angular_k_sec=D("20.00"),
        created_at=at(1),
    )

    legs = [
        {
            "leg": "1",
            "from": "CP1",
            "to": "CP2",
            "length_m": 100.1,
            "d_e": 100.1,
            "d_n": 0.2,
        },
        {
            "leg": "2",
            "from": "CP2",
            "to": "BM1",
            "length_m": 76.655,
            "d_e": -76.6433,
            "d_n": 44.7,
        },
        {"leg": "3", "from": "BM1", "to": None, "length_m": 0, "d_e": -0.0, "d_n": 12},
    ]
    observations = {
        "stations": [{"name": "CP1", "angle": 89.99972222222222}],
        "ok": True,
    }
    ring = await add(
        "oe_survey_traverse",
        name="Ring 1",
        legs=json.dumps(legs),
        length_m=D("176.755"),
        f_e=D("0.0123"),
        f_n=D("-0.0045"),
        misclosure_m=D("0.0131"),
        ratio=13493,
        profile_ratio=5000,
        verdict="pass",
        profile_label="Kataster",
        angle_count=3,
        ang_misclosure_sec=D("-12.50"),
        ang_k_sec=D("20.00"),
        ang_allowed_sec=D("34.64"),
        observations=json.dumps(observations),
        created_at=at(5),
    )
    await add(
        "oe_survey_traverse",
        name="Nivellement",
        kind="level",
        legs="[]",
        length_m=D("0"),
        distance_km=D("1.2500"),
        misclosure_mm=D("-3.00"),
        k_mm=D("12.00"),
        allowed_mm=D("13.42"),
        observations="null",
        created_at=at(6),
    )
    await add(
        "oe_survey_traverse",
        name="no correction",
        legs=json.dumps(legs),
        length_m=D("176.755"),
        created_at=at(7),
    )

    world.objects["point_id"] = benchmark
    world.objects["traverse_id"] = ring
    await linked(world, project, first, ring)
    await records_to_link(world)

    async def edit(
        entity_type: str,
        entity_id: str,
        rev: int,
        minutes: int,
        after: Any,
        before: Any = None,
    ) -> None:
        await add(
            "oe_survey_edit",
            entity_type=entity_type,
            entity_id=entity_id,
            rev=rev,
            op="create" if before is None else "update",
            created_at=at(minutes),
            before=None if before is None else json.dumps(before),
            after=None if after is None else json.dumps(after),
            author=world.people["ann"],
            author_name="Änn",
            note="",
        )

    def shape(e: float, n: float) -> dict[str, Any]:
        return {"geometry": {"type": "Point", "coordinates": [e, n]}}

    await edit("point", control, 1, 1, shape(356100.0, 5812300.0))
    await edit(
        "point",
        control,
        2,
        2,
        shape(356100.25, 5812299.9),
        before=shape(356100.0, 5812300.0),
    )
    line = {"type": "LineString", "coordinates": [[0, 0], [1.5, 2.25]]}
    await edit(
        "sketch",
        "s-b",
        1,
        3,
        {"layer": "walls", "geometry": line, "properties": {"z": 1, "a": "x"}},
    )
    await edit("sketch", "s-a", 1, 4, {"geometry": line, "layer": ""})
    await edit("sketch", "s-a", 2, 5, {"geometry": None, "properties": None})
    await edit("sketch", "s-c", 1, 6, {"geometry": line})
    await edit("sketch", "s-c", 2, 7, None, before={"geometry": line})


async def records_to_link(world: World) -> None:
    """One traverse and one point set of every project under one id, for the cases of each project.

    Outside the shared project, which has its own, also a control point with a check shot.
    """
    for name in ("shared", "own", "company", "foreign", "archived"):
        project, record = world.projects[name], str(uuid.uuid4())
        await world.add(
            "oe_survey_point_set",
            id=record,
            project_id=project,
            name=name,
            created_at=at(0),
        )
        await world.add(
            "oe_survey_traverse",
            id=record,
            project_id=project,
            name=name,
            legs="[]",
            length_m=D("0"),
            created_at=at(0),
        )
        for kind in ("target_id", "traverse_id", "set_id"):
            world.objects[f"{kind}_{name}"] = record
        if name == "shared":
            continue
        of = {"project_id": project, "e": D("10.0000"), "n": D("20.0000")}
        point = await world.add(
            "oe_survey_point", **of, point_set_id=record, point_id="C1", kind="control"
        )
        world.objects[f"control_point_id_{name}"] = point
        world.objects[f"check_id_{name}"] = await world.add(
            "oe_survey_control_check", **of, control_point_id=point
        )


async def linked(world: World, project: str, point_set: str, traverse: str) -> None:
    """What a point set and a traverse are used by and linked to, and the settings of two other projects."""
    ann = world.people["ann"]
    surface = await world.add(
        "oe_survey_surface",
        project_id=project,
        code="DGM-1",
        name="Gelände",
        point_set_id=point_set,
        vertices="[]",
        faces="[]",
    )
    await world.add(
        "oe_survey_volume",
        project_id=project,
        code="V-1",
        name="Aushub",
        base_surface_id=surface,
        status="confirmed",
    )
    diary = await world.add(
        "oe_daily_diary_diary",
        project_id=project,
        # Long ago, because the cases of the daily diary check the latest days.
        diary_date="2001-01-01",
        labour_count=0,
        equipment_count=0,
        status="open",
    )
    await world.add(
        "oe_daily_diary_entry",
        diary_id=diary,
        entry_type="event",
        entry_time=at(3),
        title="Polygonzug",
        source_module="survey_core",
        source_ref=traverse,
        metadata=json.dumps({"crew": "Müller", "weather": ""}),
    )
    document = await world.add(
        "oe_documents_document",
        project_id=project,
        name="Riss.pdf",
        description="",
        category="other",
        file_size=1,
        mime_type="application/pdf",
        file_path="riss.pdf",
        version=1,
        uploaded_by=ann,
    )
    photo = await world.add(
        "oe_documents_photo",
        project_id=project,
        filename="foto.jpg",
        file_path="foto.jpg",
        category="site",
        created_by=ann,
    )
    for n, (kind, file_id) in enumerate(
        (("document", document), ("photo", photo), ("document", "gone")), 1
    ):
        await world.add(
            "oe_file_reference",
            project_id=project,
            file_kind=kind,
            file_id=file_id,
            target_type="survey_traverse",
            target_id=traverse,
            created_at=at(n),
        )
    await world.add(
        "oe_survey_code_library",
        project_id=world.projects["own"],
        codes=json.dumps([{"code": "ZAUN", "label": "Zaun", "smooth": False}]),
    )
    await world.add(
        "oe_survey_plan_settings",
        project_id=world.projects["own"],
        conventions=json.dumps(
            {"axis": "NE", "linearUnit": "yard", "angleDecimals": 2, "other": 1}
        ),
    )
    await world.db.execute(
        "UPDATE oe_projects_project SET country_code = 'CH' WHERE id = $1",
        world.projects["company"],
    )


def system(name: str, epsg: int, *, local: bool = False):
    """Only a system from the library needs the library, so the general cases have none."""

    async def change(world: World) -> None:
        project = world.projects[name]
        await world.db.execute(
            "DELETE FROM oe_survey_project_crs WHERE project_id = $1", project
        )
        await world.add(
            "oe_survey_project_crs",
            project_id=project,
            horizontal_epsg=epsg,
            is_local_grid=local,
        )

    return change


async def one_name(world: World) -> None:
    sql = "UPDATE oe_survey_point SET point_id = 'f' WHERE project_id = $1"
    await world.db.execute(sql, world.projects["foreign"])


def common_points(name: str, *points: dict[str, Any]):
    async def change(world: World) -> None:
        sql = "UPDATE oe_survey_geodesy SET local_points = $2 WHERE project_id = $1"
        await world.db.execute(sql, world.projects[name], json.dumps(points))

    return change


def case(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, expect=expect, **how)


def reads(path: str) -> list[Case]:
    return [
        case(f"{path}", OF + path),
        case(f"{path}, nothing on file", ROOT + "projects/{mine}/" + path),
    ]


def refused(path: str) -> Case:
    return case(f"refused {path}", OF + path, 422, by="python")


def paged(path: str) -> list[Case]:
    return [
        case(f"{path} first", OF + path + "?limit=1"),
        case(f"{path} second", OF + path + "?limit=1&offset=1"),
        case(f"{path} beyond", OF + path + "?offset=90"),
        refused(path + "?limit=0"),
        refused(path + "?limit=5001"),
        refused(path + "?offset=-1"),
    ]


SPOT = {"point_id": "a", "x": 1, "y": -2.5, "e": 356100, "n": 5812300.125}
EMPTY = [
    case("no points yet", OF + "points"),
    case(
        "no profile anywhere",
        OF + "profile",
        check=lambda body: body["scope"] == "none",
    ),
    case(
        "no default profile",
        ROOT + "profile",
        check=lambda body: body["scope"] == "none",
    ),
]
CASES = [
    *reads("points"),
    *reads("point-sets"),
    *reads("traverses"),
    *reads("profile"),
    *reads("control"),
    *reads("plan-points"),
    *reads("sketch"),
    *reads("edits"),
    case(
        "default profile",
        ROOT + "profile",
        check=lambda body: body["scope"] == "workspace",
    ),
    *(
        case(f"points, {query}", OF + "points?" + query)
        for query in (
            "kind=control",
            "kind=",
            "code=EDGE",
            "code=%20EDGE%20",
            "set_id={set_id}",
            "set_id={nowhere}",
            "q=p",
            "q=%25",
            "q=_",
            "q=%5C",
            "q=h%C3%B6hen",
            "q=%20",
            "limit=2&offset=1",
            "offset=600",
        )
    ),
    *(
        refused("points?" + query)
        for query in ("kind=other", "set_id=x", "limit=1001", "limit=0", "offset=-1")
    ),
    *paged("point-sets"),
    *paged("traverses"),
    *(
        case(f"edits, {query}", OF + "edits?" + query)
        for query in (
            "entity_type=sketch",
            "entity_type=point",
            "entity_id=s-a",
            "entity_type=point&entity_id=nothing",
            "limit=1",
        )
    ),
    refused("edits?limit=1001"),
    refused("edits?entity_type=" + "x" * 33),
    case(
        "control verdicts",
        OF + "control",
        check=lambda body: body["failing"] >= 1 and body["total"] == 3,
    ),
    case(
        "sketch layers",
        OF + "sketch",
        check=lambda body: [f["id"] for f in body["features"]] == ["s-a", "s-b"],
    ),
    *reads("codes"),
    *reads("plan-settings"),
    case("own code library", ROOT + "projects/{own}/codes", who="lead"),
    case("own conventions", ROOT + "projects/{own}/plan-settings", who="lead"),
    case(
        "conventions of a country",
        ROOT + "projects/{company}/plan-settings",
        who="lead",
    ),
    case(
        "codes of a country without its own",
        ROOT + "projects/{company}/codes",
        who="lead",
    ),
    case("one point", ROOT + "points/{point_id}", check=lambda body: body["locked"]),
    case("point, stranger", ROOT + "points/{point_id}", 404, who="stranger"),
    case("point, unknown", ROOT + f"points/{UNKNOWN}", 404, by="python"),
    case("links of a traverse", OF + "survey-links/traverse/{traverse_id}"),
    case("links of a point set", OF + "survey-links/point_set/{set_id}"),
    case(
        "links, no traverse", OF + f"survey-links/traverse/{UNKNOWN}", 404, by="python"
    ),
    case(
        "links, no point set",
        OF + f"survey-links/point_set/{UNKNOWN}",
        404,
        by="python",
    ),
    *reads("plan"),
    *reads("geodesy"),
    *reads("scale-factor"),
    case(
        "plan, the layers",
        OF + "plan",
        check=lambda body: body["properties"] == {"epsg": None, "local_grid": True},
    ),
    case(
        "plan in degrees",
        ROOT + "projects/{company}/plan",
        who="lead",
        before=system("company", 4326),
        check=lambda b: len(b["features"]) == 3,
    ),
    case(
        "plan on a national grid",
        ROOT + "projects/{own}/plan",
        who="lead",
        by="python",
        before=system("own", 25832),
    ),
    case(
        "plan with two points of one name",
        ROOT + "projects/{foreign}/plan",
        who="ben",
        by="python",
        before=one_name,
    ),
    case(
        "geodesy with a point",
        OF + "geodesy",
        check=lambda body: body["effective_unit"] == "ftUS",
    ),
    case(
        "geodesy on a national grid",
        ROOT + "projects/{own}/geodesy",
        who="lead",
        by="python",
        before=system("own", 25832),
    ),
    case(
        "geodesy with a grid to fit",
        ROOT + "projects/{foreign}/geodesy",
        who="ben",
        by="python",
        before=common_points("foreign", SPOT, {**SPOT, "x": 9}),
    ),
    case(
        "geodesy with an odd point",
        ROOT + "projects/{archived}/geodesy",
        who="lead",
        by="python",
        before=common_points("archived", {**SPOT, "x": "1"}),
    ),
    case(
        "scale on a national grid",
        ROOT + "projects/{own}/scale-factor",
        who="lead",
        by="python",
        before=system("own", 25832),
    ),
    case(
        "scale at a spot",
        OF + "scale-factor?e=8.5&n=-50&h=-500&d=100000",
        check=lambda body: body is None,
    ),
    case("scale at a spot in another spelling", OF + "scale-factor?e=1e3", by="python"),
    *(
        refused("scale-factor?" + query)
        for query in ("h=-501", "h=9001", "d=0", "d=100001", "e=x", "n=")
    ),
    *(
        case(f"{path}, stranger", OF + path, 404, who="stranger")
        for path in ("plan", "geodesy", "scale-factor", "scale-factor?e=1&n=2")
    ),
    case("points of another project", ROOT + "projects/{own}/points", 404),
]
CASES += shipped.cases(
    "/api/v1/survey-core/calc/demo",
    "/api/v1/survey-core/calc/field-book/demo/riverside",
)

# ── Writes ───────────────────────────────────────────────────────────────

CHECKS = ROOT + "projects/{project_id}/control/checks"
SHOTS = OF + "control/checks"
PROFILE, PARSE, SOLVE = (
    ROOT + "profile",
    ROOT + "calc/field-book/parse",
    ROOT + "local-grid/solve",
)
RECORDS = dict.fromkeys(
    (
        f"POST {CHECKS}",
        f"DELETE {CHECKS}/{{check_id}}",
        f"DELETE {ROOT}traverses/{{traverse_id}}",
        f"DELETE {ROOT}point-sets/{{set_id}}",
    ),
    True,
)
#: Python asks for a second permission, which starts at the manager, and words the refusal.
READERS = {
    f"PUT {PROFILE}": Reader(("manager", "superuser", "lead", "clerk", "stranger"))
}
GERMAN = {"Accept-Language": "de"}
CONTROL = "{control_point_id_shared}"
SHOT = {"control_point_id": CONTROL, "e": 356100.012, "n": 5812299.984}
THRESHOLDS = {
    "label": "Büro",
    "traverse_min_ratio": 10000,
    "level_k_mm": 10,
    "control_tol_mm": 15.5,
    "coverage_min_pct": 0,
    "angular_k_sec": 12.25,
}
BOOK = """#name,Ring, more
#Shape , link
#angle_mode
#start,CP1,356100,5812300.25
#end,CP2
#backsight, BM1 ,10.3015
#crew,Müller
#,empty

station,bs,fs,face_l,distance,note,other
A,,B,90.0000, 12.5 ,"""
BOOK_ROWS = "\nB,A,C,181.3000,44,Höhe,x,more\r\n  \nC\n"


def common(
    point_id: str, x: float, y: float, e: float, n: float, **more: Any
) -> dict[str, Any]:
    return {"point_id": point_id, "x": x, "y": y, "e": e, "n": n, **more}


#: A site grid turned by some 30 degrees, measured with small errors.
GRID = [
    common("A", 1000, 2000, 356100.123, 5812300.456),
    common("B", 1100, 2000, 356186.741, 5812350.471),
    common("C", 1100, 2080.5, 356146.483, 5812420.179, use=True),
    common("D", 1000.25, 2080.5, 356060.092, 5812370.301),
    common("Prüfpunkt", 1050, 2040, 356123.456, 5812360.1, use=False),
]
BODY = {
    f"POST {CHECKS}": {"control_point_id": "{control_point_id}", "e": 10.004, "n": 20},
    f"PUT {PROFILE}": THRESHOLDS,
    f"POST {PARSE}": {"text": BOOK},
    f"POST {SOLVE}": {"points": GRID},
}
AUDITED = {"INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}


def write(
    method: str,
    name: str,
    path: str,
    body: Any = None,
    expect: int = SUCCESS,
    **how: Any,
) -> Case:
    if expect != SUCCESS and expect >= 300:
        how = {"leaves": {}, **how}
    return Case(name, path, method=method, body=body, expect=expect, **how)


def shot(
    name: str, body: dict[str, Any], expect: int = 201, times: int = 1, **how: Any
) -> Case:
    leaves = {"INSERT oe_survey_control_check": 1, **AUDITED} if expect == 201 else {}
    how = {"leaves": {kind: count * times for kind, count in leaves.items()}, **how}
    return write("POST", f"check shot, {name}", SHOTS, body, expect, **how)


def thresholds(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    leaves = {"UPDATE oe_survey_profile": 1, **AUDITED} if expect == 200 else {}
    return write(
        "PUT",
        f"thresholds, {name}",
        PROFILE,
        body,
        expect,
        **{"who": "manager", "leaves": leaves, **how},
    )


def remove(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return write("DELETE", f"remove {name}", ROOT + path, None, expect, **how)


def parse(name: str, text: str, expect: int = 200, **how: Any) -> Case:
    return write(
        "POST",
        f"field book, {name}",
        PARSE,
        {"text": text},
        expect,
        **{"leaves": {}, **how},
    )


def solve(name: str, points: Any, expect: int = 200, **how: Any) -> Case:
    return write(
        "POST",
        f"site grid, {name}",
        SOLVE,
        {"points": points},
        expect,
        **{"leaves": {}, **how},
    )


async def no_default(world: World) -> None:
    await world.db.execute("DELETE FROM oe_survey_profile WHERE project_id IS NULL")


async def pack_default(world: World) -> None:
    await no_default(world)
    values = {
        "label": "Büro",
        "source": "pack",
        "traverse_min_ratio": 10000,
        "level_k_mm": D("10.00"),
    }
    values |= {
        "control_tol_mm": D("15.50"),
        "coverage_min_pct": D("0.00"),
        "angular_k_sec": D("12.25"),
    }
    await world.add("oe_survey_profile", project_id=None, **values, created_at=at(1))


async def own_default(world: World) -> None:
    await pack_default(world)
    await world.db.execute(
        "UPDATE oe_survey_profile SET source = 'user' WHERE project_id IS NULL"
    )


CASES += [
    shot(
        "typed",
        SHOT,
        check=lambda body: body["d2d_mm"] == 20.0 and body["verdict"] == "fail",
    ),
    shot(
        "within the tolerance",
        {**SHOT, "e": 356100.003, "n": 5812300},
        check=lambda body: body["verdict"] == "pass",
    ),
    shot(
        "every field",
        {**SHOT, "control_point_id": "{benchmark}", "z": 101.23456, "note": " Süd \n"},
    ),
    shot(
        "a height the control has not",
        {**SHOT, "z": 5},
        check=lambda body: body["dz_mm"] is None,
    ),
    shot("nulls", {**SHOT, "z": None, "measured_point_id": None}),
    shot(
        "more decimals than are kept", {**SHOT, "e": 356100.00125, "n": 5812300.00005}
    ),
    shot("whole numbers", {**SHOT, "e": 356100, "n": 5812301}),
    shot(
        "measured",
        {
            "control_point_id": CONTROL,
            "measured_point_id": "{benchmark}",
            "e": 1,
            "n": 1,
        },
    ),
    shot(
        "measured, German",
        {"control_point_id": "{benchmark}", "measured_point_id": "{topo}"},
        headers=GERMAN,
    ),
    shot("twice", SHOT, times=2, again=201),
    shot("four at once", SHOT, times=4, together=4),
    shot(
        "the control itself",
        {"control_point_id": CONTROL, "measured_point_id": CONTROL},
        422,
        by="python",
    ),
    shot(
        "on a topo point",
        {**SHOT, "control_point_id": "{topo}"},
        422,
        by="python",
        headers=GERMAN,
    ),
    shot("no coordinates", {"control_point_id": CONTROL, "e": 5}, 422, by="python"),
    shot("unknown control", {**SHOT, "control_point_id": UNKNOWN}, 404, by="python"),
    shot(
        "unknown measured",
        {"control_point_id": CONTROL, "measured_point_id": UNKNOWN},
        404,
        by="python",
    ),
    shot(
        "control of another project",
        {**SHOT, "control_point_id": "{control_point_id_own}"},
        404,
        by="python",
    ),
    shot(
        "measured in another project",
        {"control_point_id": CONTROL, "measured_point_id": "{control_point_id_own}"},
        404,
        by="python",
    ),
    shot("no control", {"e": 1, "n": 2}, 422, by="python"),
    shot("beyond the schema", {**SHOT, "e": 1e11}, 422, by="python"),
    shot("a long note", {**SHOT, "note": "x" * 256}, 422, by="python"),
    shot("number as text", {**SHOT, "e": "356100.012"}, by="python"),
    shot("viewer", SHOT, 403, who="viewer"),
    remove(
        "a check shot",
        "projects/{shared}/control/checks/{check_id_shared}",
        leaves={"DELETE oe_survey_control_check": 1},
        again=404,
    ),
    remove(
        "a check shot of another project",
        "projects/{shared}/control/checks/{check_id_own}",
        404,
        by="python",
    ),
    remove(
        "an unknown check shot",
        f"projects/{{shared}}/control/checks/{UNKNOWN}",
        404,
        by="python",
        headers=GERMAN,
    ),
    remove(
        "a traverse",
        "traverses/{traverse_id}",
        leaves={"DELETE oe_survey_traverse": 1},
        again=404,
    ),
    remove(
        "a traverse, at once",
        "traverses/{traverse_id}",
        together=3,
        statuses=(204, 404),
    ),
    remove("an unknown traverse", f"traverses/{UNKNOWN}", 404),
    remove("an unknown traverse, German", f"traverses/{UNKNOWN}", 404, headers=GERMAN),
    remove("a traverse, viewer", "traverses/{traverse_id}", 403, who="viewer"),
    remove("a traverse, stranger", "traverses/{traverse_id}", 404, who="stranger"),
    # Its points go along with their check shots, and the surface made of it stays without a source.
    remove("a point set in use", "point-sets/{set_id}", again=404),
    remove(
        "an empty point set",
        "point-sets/{near_set}",
        leaves={"DELETE oe_survey_point_set": 1},
    ),
    remove(
        "an unknown point set, German", f"point-sets/{UNKNOWN}", 404, headers=GERMAN
    ),
    remove("a point set, stranger", "point-sets/{set_id}", 404, who="stranger"),
    thresholds(
        "every field", THRESHOLDS, check=lambda body: body["control_tol_mm"] == 15.5
    ),
    thresholds(
        "defaults",
        {},
        check=lambda body: body["scope"] == "workspace" and body["level_k_mm"] is None,
    ),
    thresholds("nulls", dict.fromkeys(list(THRESHOLDS)[1:])),
    thresholds(
        "a half to the even digit",
        {"level_k_mm": 2.125, "control_tol_mm": 2.135, "angular_k_sec": 0.015},
    ),
    thresholds(
        "the largest",
        {"level_k_mm": 1000, "control_tol_mm": 10000, "coverage_min_pct": 100},
    ),
    thresholds(
        "German, administrator", {"label": " Süd "}, who="admin", headers=GERMAN
    ),
    thresholds(
        "twice",
        THRESHOLDS,
        again=200,
        leaves={"UPDATE oe_survey_profile": 1} | dict.fromkeys(AUDITED, 2),
    ),
    thresholds(
        "a first one",
        THRESHOLDS,
        before=no_default,
        leaves={"INSERT oe_survey_profile": 1, **AUDITED},
    ),
    thresholds("only the source", THRESHOLDS, before=pack_default),
    thresholds("no change", THRESHOLDS, before=own_default, leaves=AUDITED),
    thresholds("an editor", THRESHOLDS, 403, who="ann", by="python"),
    thresholds("a viewer", THRESHOLDS, 403, who="viewer"),
    thresholds("a null label", {"label": None}, 422, by="python"),
    thresholds("a tolerance of zero", {"control_tol_mm": 0}, 422, by="python"),
    thresholds("a ratio too small", {"traverse_min_ratio": 99}, 422, by="python"),
    parse(
        "headers and one row",
        BOOK,
        check=lambda body: body["start"]["n"] == 5812300.25 and len(body["rows"]) == 1,
    ),
    parse("more rows", BOOK + BOOK_ROWS, check=lambda body: len(body["rows"]) == 3),
    parse("no rows", "#name,Ring", check=lambda body: body["rows"] == []),
    parse("only a break", "\n"),
    parse("quotes", 'station,note\nA,"x, y"', by="python"),
    parse("a column twice", "note,note\na", by="python"),
    parse("another break", "station\rA", by="python"),
    parse("a start that is no number", "#start,A,x,1", 422, by="python"),
    parse("a start in another spelling", "#start,A,1e3,+1", by="python"),
    parse("nothing", "", 422, by="python"),
    solve(
        "four points and a check point", GRID, check=lambda body: body["fitted"] == 4
    ),
    solve("two points", GRID[:2], check=lambda body: body["rms_mm"] == 0.0),
    solve(
        "shifted only",
        [
            common("a", 0, 0, 1000, 2000),
            common("b", 100, 0, 1100, 2000),
            common("c", 0, 50, 1000, 2050),
        ],
    ),
    solve("one point", GRID[:1], 422, by="python", headers=GERMAN),
    solve("one point to fit", GRID[3:], 422, by="python"),
    solve("no points", [], 422, by="python"),
    solve("one spot", [GRID[0], GRID[0]], 422, by="python"),
    solve("a point without a name", [common("", 0, 0, 0, 0)], 422, by="python"),
]

OWN = ROOT + "projects/{project_id}/profile"
BODY |= {f"PUT {OWN}": THRESHOLDS}
READERS |= {f"PUT {OWN}": Reader(("manager", "superuser", "lead", "clerk", "stranger"))}


def both(*hooks: Any):  # noqa: ANN201
    async def run(world: World) -> None:
        for hook in hooks:
            await hook(world)

    return run


async def no_own(world: World) -> None:
    await world.db.execute(
        "DELETE FROM oe_survey_profile WHERE project_id = $1", world.projects["shared"]
    )


def own_profile(
    name: str,
    body: dict[str, Any],
    expect: int = 200,
    path: str = OF + "profile",
    **how: Any,
) -> Case:
    leaves = {"INSERT oe_survey_profile": 1, **AUDITED} if expect == 200 else {}
    if expect == 200:
        before = how.get("before")
        how |= {"before": both(no_own, before) if before else no_own, "borrowed": True}
    return write(
        "PUT",
        f"project thresholds, {name}",
        path,
        body,
        expect,
        **{"who": "manager", "leaves": leaves, **how},
    )


CASES += [
    own_profile("the first of the project", THRESHOLDS),
    own_profile("the defaults stay", THRESHOLDS, before=pack_default),
    own_profile(
        "sent twice",
        THRESHOLDS,
        again=200,
        leaves={
            "INSERT oe_survey_profile": 1,
            "INSERT oe_core_audit_log": 2,
            "INSERT oe_activity_log": 2,
        },
    ),
    own_profile(
        "a foreign project", THRESHOLDS, 404, path=ROOT + "projects/{foreign}/profile"
    ),
    own_profile("an editor", THRESHOLDS, 403, who="ann", by="python"),
    own_profile("a ratio too small", {"traverse_min_ratio": 99}, 422, by="python"),
]

PLAN_SETTINGS, VIEW = OF + "plan-settings", OF + "view-transform"
CHOSEN = {
    "conventions": {
        "angleUnit": "gon",
        "precision": "cm",
        "angleDecimals": 1,
        "axis": "no such",
        "other": 1,
    }
}
BODY |= {f"PUT {ROOT}projects/{{project_id}}/plan-settings": CHOSEN}


async def own_conventions(world: World) -> None:
    await world.add(
        "oe_survey_plan_settings",
        project_id=world.projects["shared"],
        conventions='{"axis": "NE"}',
    )


async def no_system(world: World) -> None:
    await world.db.execute(
        "DELETE FROM oe_survey_project_crs WHERE project_id = $1",
        world.projects["shared"],
    )


def conventions(
    name: str, body: dict[str, Any], expect: int = 200, kind: str = "", **how: Any
) -> Case:
    leaves = {f"{kind} oe_survey_plan_settings": 1} if kind else {}
    # The row a hook adds is taken back, so that the next case finds the project without one.
    if "before" in how:
        how["borrowed"] = True
    return write(
        "PUT",
        f"plan settings, {name}",
        PLAN_SETTINGS,
        body,
        expect,
        **{"leaves": leaves, **how},
    )


CASES += [
    conventions("the first", CHOSEN, kind="INSERT", before=no_system),
    conventions(
        "changed", CHOSEN, kind="UPDATE", before=both(no_system, own_conventions)
    ),
    conventions(
        "dropped",
        {"conventions": None},
        kind="DELETE",
        before=both(no_system, own_conventions),
    ),
    conventions("nothing to drop", {}, before=no_system),
    conventions("not a record", {"conventions": [1]}, 422, by="python"),
    conventions("by a viewer", CHOSEN, 403, who="viewer"),
    write(
        "PUT",
        "plan settings, foreign",
        ROOT + "projects/{foreign}/plan-settings",
        CHOSEN,
        404,
    ),
    Case("view of a local grid", VIEW, before=no_system),
    Case(
        "view of a foreign project",
        ROOT + "projects/{foreign}/view-transform",
        expect=404,
    ),
]

# ── Points, codes, computed points ───────────────────────────

rows_of_the_reads = seed


async def seed(world: World) -> None:  # noqa: F811
    """What the reads have, a point of every project under its own name, and two sets nothing uses."""
    await rows_of_the_reads(world)
    for name in ("shared", "own", "company", "foreign", "archived"):
        of = {"project_id": world.projects[name], "e": D("10.0000"), "n": D("20.0000")}
        record = world.objects[f"set_id_{name}"]
        # "P1" of the shared project is taken, and two points of one name have no order.
        point_id = "S1" if name == "shared" else "P1"
        row = await world.add(
            "oe_survey_point", **of, point_set_id=record, point_id=point_id
        )
        world.objects[f"point_id_{name}"] = row
    shared = world.projects["shared"]
    for name, epsg in (("free", 25832), ("near", 25832), ("far", 25833)):
        world.objects[f"{name}_set"] = await world.add(
            "oe_survey_point_set",
            project_id=shared,
            name=name,
            stored_epsg=epsg,
            point_count=2 if name == "free" else 0,
            created_at=at(3),
        )
    for name in ("free_a", "free_b"):
        world.objects[name] = await world.add(
            "oe_survey_point",
            project_id=shared,
            point_set_id=world.objects["free_set"],
            point_id=name,
            e=D("356100.0000"),
            n=D("5812300.0000"),
            code="ALT",
        )


#: The database decides which of two points goes first, the one shot or the one it was compared with.
IN_STEPS = {f"DELETE {ROOT}point-sets/{{set_id}}"}
ONE = ROOT + "points/{free_a}"
BULK = OF + "points/bulk"
CODES = OF + "codes"
COMPUTED = OF + "computed-points"
_SPOT = {"point_id": "C9", "e": 356100.125, "n": 5812300, "method": "intersection"}
RECORDS |= dict.fromkeys(
    (
        f"PATCH {ROOT}points/{{point_id}}",
        f"DELETE {ROOT}points/{{point_id}}",
        f"POST {ROOT}projects/{{project_id}}/points/bulk",
        f"PUT {ROOT}projects/{{project_id}}/codes",
        f"POST {ROOT}projects/{{project_id}}/computed-points",
    ),
    True,
)
BODY |= {
    f"PATCH {ROOT}points/{{point_id}}": {"code": "NEU"},
    f"POST {ROOT}projects/{{project_id}}/points/bulk": {
        "ids": ["{free_a}"],
        "action": "set_code",
        "value": "X",
    },
    f"PUT {ROOT}projects/{{project_id}}/codes": {"items": [{"code": "ed"}]},
    f"POST {ROOT}projects/{{project_id}}/computed-points": {
        "points": [_SPOT],
        "name": "Schnitte",
    },
}
_CHANGED = {"UPDATE oe_survey_point": 1, **AUDITED}
_REMOVED = {"DELETE oe_survey_point": 1, "UPDATE oe_survey_point_set": 1, **AUDITED}


def point(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return write(
        "PATCH",
        f"point, {name}",
        ONE,
        body,
        expect,
        **{"leaves": _CHANGED if expect == 200 else {}, **how},
    )


def many(name: str, action: str, expect: int = 200, **how: Any) -> Case:
    body = {"ids": ["{free_a}"], "action": action}
    body |= {
        key: how.pop(key) for key in ("ids", "value", "target_set_id") if key in how
    }
    return write("POST", f"points, {name}", BULK, body, expect, **how)


CASES += [
    point(
        "every field",
        {
            "point_id": " N1 ",
            "e": 356101.00125,
            "n": 5812301,
            "z": 101.5,
            "code": " WALL ",
            "kind": "stake",
            "description": " Süd ",
            "sigma": 0.00015,
        },
    ),
    point("a deviation next to nothing", {"sigma": 0.00005}, by="python"),
    point("height removed", {"clear_z": True, "z": 5}, leaves=AUDITED),
    point("nothing new", {"code": "ALT", "e": 356100}, leaves=AUDITED),
    point("nothing sent", {}, leaves=AUDITED),
    point("an unknown kind", {"kind": "x"}, 422, by="python"),
    write("PATCH", "point, unknown", ROOT + "points/" + UNKNOWN, {}, 404),
    write(
        "PATCH",
        "point, a confirmed volume uses it",
        ROOT + "points/{benchmark}",
        {"code": "X"},
        409,
    ),
    point("from outside", {"code": "X"}, 404, who="stranger"),
    point("by a viewer", {"code": "X"}, 403, who="viewer"),
    write("DELETE", "remove point", ONE, None, 204, leaves=_REMOVED),
    write("DELETE", "remove point twice", ONE, None, 204, leaves=_REMOVED, again=404),
    write("DELETE", "remove a locked point", ROOT + "points/{benchmark}", None, 409),
    write("DELETE", "remove an unknown point", ROOT + "points/" + UNKNOWN, None, 404),
    many("a code", "set_code", value=" WALL ", leaves=_CHANGED),
    many("the code they have", "set_code", value="ALT", leaves=AUDITED),
    many("a kind", "set_kind", value="stake", leaves=_CHANGED),
    many("an unknown kind", "set_kind", 422, value="x"),
    many(
        "to a set",
        "move_to_set",
        target_set_id="{near_set}",
        leaves={
            "UPDATE oe_survey_point": 1,
            "UPDATE oe_survey_point_set": 2,
            **AUDITED,
        },
    ),
    many(
        "to the set they are in",
        "move_to_set",
        target_set_id="{free_set}",
        leaves=AUDITED,
    ),
    many("to another system", "move_to_set", 422, target_set_id="{far_set}"),
    many("to no set", "move_to_set", 404),
    many("to an unknown set", "move_to_set", 404, target_set_id=UNKNOWN),
    many("removed", "delete", leaves=_REMOVED),
    many(
        "a locked and a free one",
        "delete",
        ids=["{benchmark}", "{free_a}"],
        leaves=_REMOVED,
    ),
    many("an unknown point", "delete", ids=[UNKNOWN], leaves=AUDITED),
    many("no ids", "delete", 422, ids=[], by="python"),
    many(
        "removed twice",
        "delete",
        leaves=_REMOVED | dict.fromkeys(AUDITED, 2),
        again=200,
    ),
    write(
        "PUT",
        "codes, a library",
        CODES,
        {
            "items": [
                {
                    "code": "ed",
                    "label": "Ränder",
                    "symbol": "x",
                    "line": "open",
                    "smooth": True,
                    "layer": "l",
                    "colour": "topo-2",
                    "more": 1,
                },
                {"code": "BM"},
            ]
        },
        leaves={"INSERT oe_survey_code_library": 1},
    ),
    write(
        "PUT",
        "codes, twice",
        CODES,
        {"items": [{"code": "ed"}]},
        again=200,
        leaves={"INSERT oe_survey_code_library": 1},
    ),
    write(
        "PUT",
        "codes, an empty library",
        CODES,
        {"items": []},
        leaves={"INSERT oe_survey_code_library": 1},
    ),
    write("PUT", "codes, taken away", CODES, {"items": None}, by="python"),
    write(
        "PUT",
        "codes, one twice",
        CODES,
        {"items": [{"code": "a"}, {"code": "A"}]},
        422,
        by="python",
    ),
    write(
        "PUT", "codes, a bad code", CODES, {"items": [{"code": "1"}]}, 422, by="python"
    ),
    write("PUT", "codes, from outside", CODES, {"items": []}, 404, who="stranger"),
    write("PUT", "codes, by a viewer", CODES, {"items": []}, 403, who="viewer"),
    write(
        "POST",
        "computed, two points",
        COMPUTED,
        {
            "name": "Neu",
            "points": [
                _SPOT,
                {
                    **_SPOT,
                    "point_id": "C10",
                    "z": 1.5,
                    "kind": "stake",
                    "code": "a",
                    "description": "d",
                    "inputs": {"b": 1, "a": [2.5]},
                },
            ],
        },
        201,
        leaves={
            "INSERT oe_survey_point_set": 1,
            "INSERT oe_survey_point": 2,
            **AUDITED,
        },
    ),
    write(
        "POST",
        "computed, unnamed",
        COMPUTED,
        {"points": [_SPOT]},
        201,
        leaves={
            "INSERT oe_survey_point_set": 1,
            "INSERT oe_survey_point": 1,
            **AUDITED,
        },
    ),
    write(
        "POST",
        "computed, more places than are kept",
        COMPUTED,
        {"points": [{**_SPOT, "e": 1.000000001}]},
        201,
        by="python",
    ),
    write("POST", "computed, none", COMPUTED, {"points": []}, 422, by="python"),
    write(
        "POST",
        "computed, from outside",
        COMPUTED,
        {"points": [_SPOT]},
        404,
        who="stranger",
    ),
    write(
        "POST",
        "computed, by a viewer",
        COMPUTED,
        {"points": [_SPOT]},
        403,
        who="viewer",
    ),
]

RUNS = "/api/v1/survey-core/projects/{shared}/traverses"


def level(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(
        name,
        RUNS,
        method="POST",
        body={"name": " Run ", "kind": "level", **body},
        expect=expect,
        **how,
    )


CASES += [
    level(
        "a level run",
        {"distance_km": 1.44, "misclosure_mm": -3.125, "k_mm": 12, "note": "x"},
    ),
    level(
        "a level run beyond its class",
        {"distance_km": 0.5, "misclosure_mm": 30, "k_mm": 12.345},
    ),
    level("a level run under the profile", {"distance_km": 2, "misclosure_mm": 1}),
    level("a level run without its figures", {"distance_km": 1}, 422, by="python"),
    level(
        "a level run, a viewer",
        {"distance_km": 1, "misclosure_mm": 1},
        403,
        who="viewer",
        leaves={},
    ),
    level(
        "a level run, an outsider",
        {"distance_km": 1, "misclosure_mm": 1},
        404,
        who="stranger",
        leaves={},
    ),
]

CONFIRM = OF + "crs/confirm"
READERS[f"POST {ROOT}projects/{{project_id}}/crs/confirm"] = Reader(
    ("manager", "superuser", "lead", "clerk", "stranger")
)


async def every_system(world: World) -> None:
    """A stored system for every project the cases ask about."""
    for name in ("shared", "own", "company", "foreign", "archived"):
        await system(name, 25832)(world)


def confirm(name: str, expect: int = 200, path: str = CONFIRM, **how: Any) -> Case:
    leaves = {"UPDATE oe_survey_project_crs": 1, **AUDITED} if expect == 200 else {}
    how = {"before": every_system, "leaves": leaves, **how}
    return write("POST", f"confirm the system, {name}", path, None, expect, **how)


CASES += [
    confirm("by a manager", who="manager"),
    confirm("twice", who="manager", again=200, leaves=None),
    confirm("by an editor", 403, who="ann", by="python"),
    confirm("by a viewer", 403, who="viewer", by="python"),
    confirm(
        "of a foreign project",
        404,
        ROOT + "projects/{foreign}/crs/confirm",
        who="manager",
    ),
    confirm("with no system", 404, who="manager", by="python", before=no_system),
]

# What a hook changes is taken back after its case, so that the timings meet the rows as they were seeded.
CASES[:] = [replace(case, borrowed=True) if case.before else case for case in CASES]
