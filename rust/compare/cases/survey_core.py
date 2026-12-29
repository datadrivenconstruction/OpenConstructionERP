"""Survey register: points, sets, traverses, profiles, control, and what the plan editor reads."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from kit import Case, World

TABLES = [
    "oe_survey_control_check",
    "oe_survey_point",
    "oe_survey_point_set",
    "oe_survey_traverse",
    "oe_survey_profile",
    "oe_survey_edit",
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
            "oe_survey_point", point_set_id=values.pop("set", first), point_id=point_id, e=D(e), n=D(n), **values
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
    control = await point("CP1", "356100.0000", "5812300.0000", kind="control", source_line=2)
    await point("CP2", "356200.1000", "5812300.2000", z=D("0.0000"), kind="control", source_line=3)
    await point(
        "P_1", "356000.5000", "5812000.2500", z=D("-3.5000"), code="EDGE", source_line=4, description="kerb \\ edge"
    )
    await point("P%2", "0.0000", "-12.3400", z=D("999999.9999"), method="polar", inputs='{"a": 1}')
    await point("P1", "9999999999.9999", "0.0001", set=second, source_line=1)

    async def check(control_id: str, minutes: int, e: str, n: str, **values: Any) -> None:
        await add(
            "oe_survey_control_check", control_point_id=control_id, e=D(e), n=D(n), created_at=at(minutes), **values
        )

    await check(control, 1, "356100.0030", "5812299.9960", note="first")
    await check(control, 2, "356099.9999", "5812300.0000", z=D("5.0000"), created_by=world.people["ann"])
    await check(benchmark, 3, "356123.4867", "5812345.0401", z=D("101.2300"), measured_point_id=control)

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
        {"leg": "1", "from": "CP1", "to": "CP2", "length_m": 100.1, "d_e": 100.1, "d_n": 0.2},
        {"leg": "2", "from": "CP2", "to": "BM1", "length_m": 76.655, "d_e": -76.6433, "d_n": 44.7},
        {"leg": "3", "from": "BM1", "to": None, "length_m": 0, "d_e": -0.0, "d_n": 12},
    ]
    observations = {"stations": [{"name": "CP1", "angle": 89.99972222222222}], "ok": True}
    await add(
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
        "oe_survey_traverse", name="no correction", legs=json.dumps(legs), length_m=D("176.755"), created_at=at(7)
    )

    async def edit(entity_type: str, entity_id: str, rev: int, minutes: int, after: Any, before: Any = None) -> None:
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
    await edit("point", control, 2, 2, shape(356100.25, 5812299.9), before=shape(356100.0, 5812300.0))
    line = {"type": "LineString", "coordinates": [[0, 0], [1.5, 2.25]]}
    await edit("sketch", "s-b", 1, 3, {"layer": "walls", "geometry": line, "properties": {"z": 1, "a": "x"}})
    await edit("sketch", "s-a", 1, 4, {"geometry": line, "layer": ""})
    await edit("sketch", "s-a", 2, 5, {"geometry": None, "properties": None})
    await edit("sketch", "s-c", 1, 6, {"geometry": line})
    await edit("sketch", "s-c", 2, 7, None, before={"geometry": line})


def case(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, expect=expect, **how)


def reads(path: str) -> list[Case]:
    return [case(f"{path}", OF + path), case(f"{path}, nothing on file", ROOT + "projects/{mine}/" + path)]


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


EMPTY = [
    case("no points yet", OF + "points"),
    case("no profile anywhere", OF + "profile", check=lambda body: body["scope"] == "none"),
    case("no default profile", ROOT + "profile", check=lambda body: body["scope"] == "none"),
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
    case("default profile", ROOT + "profile", check=lambda body: body["scope"] == "workspace"),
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
    *(refused("points?" + query) for query in ("kind=other", "set_id=x", "limit=1001", "limit=0", "offset=-1")),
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
    case("control verdicts", OF + "control", check=lambda body: body["failing"] >= 1 and body["total"] == 3),
    case("sketch layers", OF + "sketch", check=lambda body: [f["id"] for f in body["features"]] == ["s-a", "s-b"]),
    case("points of another project", ROOT + "projects/{own}/points", 404),
]
