"""Setting out: settings, requests with their stakes, the records of a stake and the counts."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

ROOT = "/api/v1/setting-out/"
SETTINGS = ROOT + "projects/{shared}/settings"
REQUESTS = ROOT + "projects/{shared}/requests"
SUMMARY = ROOT + "projects/{shared}/summary"
ONE, STAKE_RECORDS = ROOT + "requests/{stakeout_full}", ROOT + "stakes/{stake_full}/records"

TABLES = [
    "oe_setting_out_record",
    "oe_setting_out_point",
    "oe_setting_out_request",
    "oe_setting_out_settings",
    "oe_setting_out_tolerance_profile",
]
MEASURES = (Decimal("500000.1234"), Decimal("0"), Decimal("-12.5"), Decimal("0.001"), Decimal("7"))


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    ticks = iter(range(1, 10000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks), microseconds=7)
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    shared, mine = world.projects["shared"], world.projects["mine"]
    await add("oe_setting_out_settings", project_id=shared, default_tolerance_key="din:Ü", auto_ncr=True)

    async def request(name: str, project: str, code: str, points: int) -> None:
        full = points > 3
        row = await add(
            "oe_setting_out_request",
            project_id=project,
            code=code,
            name=f"Absteckung {name} Ü",
            item_type="other",
            tolerance_key="k" if full else "",
            tolerance_label="",
            tolerance_source="",
            tolerance_reference="DIN 18202" if full else "",
            tol_h_mm=Decimal("5.0") if full else None,
            tol_v_mm=Decimal("0.0") if full else None,
            alignment=json.dumps({"name": "A1", "start": 0.0, "parts": [1, 2.5]}) if full else None,
            note="",
        )
        world.objects[f"stakeout_{name}"] = row
        for i in range(points):
            point = await add(
                "oe_setting_out_point",
                project_id=project,
                request_id=row,
                point_id=f"P{points - i:02d}",
                design_e=MEASURES[i % 5],
                design_n=MEASURES[(i + 1) % 5],
                design_z=MEASURES[(i + 2) % 5] if i % 2 else None,
                chainage=Decimal("100.5") if i % 2 else None,
                offset_m=None,
                code="",
                sort_order=i // 3,
            )
            if i == 3 or i == 0:
                world.objects[f"stake_{name}" if i == 3 else f"stake_{name}_bare"] = point
            # None, one and several records per stake, the later one with another verdict.
            for n in range(i % 4):
                await add(
                    "oe_setting_out_record",
                    project_id=project,
                    request_id=row,
                    point_id=point,
                    measured_e=MEASURES[(i + n) % 5],
                    measured_n=MEASURES[n % 5],
                    measured_z=None if n == 1 else MEASURES[2],
                    de_mm=Decimal("1.5"),
                    dn_mm=Decimal("0.0"),
                    d_mm=Decimal("-1.5"),
                    dz_mm=None if n else Decimal("2.0"),
                    tol_h_mm=Decimal("5.0"),
                    tol_v_mm=None,
                    verdict=("pass", "fail", "no_tolerance")[(i + n) % 3],
                    measured_by="Vermessung",
                    measured_at=start + timedelta(days=n, hours=i),
                    note="Ü" if n else "",
                    ncr_id=f"ncr-{i}" if (i + n) % 3 == 1 else None,
                    deviation_accepted_at=start if n == 2 else None,
                    deviation_accepted_by="lead" if n == 2 else "",
                )

    await request("full", shared, "SO-002", 9)
    await request("bare", shared, "SO-001", 0)
    await request("small", shared, "SO-003", 2)
    await request("foreign", world.projects["foreign"], "SO-001", 3)
    await request("elsewhere", mine, "SO-001", 1)

    # A project that opens no drafts on its own, so that a failed stake is Rust's to record.
    world.objects["stakeout_gauge"] = gauge = await add(
        "oe_setting_out_request",
        project_id=mine,
        code="SO-002",
        name="Messung",
        item_type="column",
        tol_h_mm=Decimal("10.0"),
        tol_v_mm=Decimal("5.0"),
        instrument="TS16",
        control_ref="PP1",
    )
    for i, z in enumerate((Decimal("34.3"), None)):
        world.objects[f"stake_gauge_{i}"] = await add(
            "oe_setting_out_point",
            project_id=mine,
            request_id=gauge,
            point_id=f"C-0{i + 3}",
            design_e=Decimal(389060 + 20 * i),
            design_n=Decimal("5819030"),
            design_z=z,
            sort_order=i,
        )


EMPTY = [
    Case("settings, none kept", SETTINGS),
    Case("requests, none", REQUESTS, check=lambda b: b["total"] == 0),
    Case("counts, none", SUMMARY, check=lambda b: b["requests"] == 0),
]

CASES = [
    Case("settings", SETTINGS, check=lambda b: b["auto_ncr"] is True),
    Case("settings, none kept", ROOT + "projects/{mine}/settings", check=lambda b: b["auto_ncr"] is False),
    Case("settings, foreign project", ROOT + "projects/{foreign}/settings", expect=404),
    Case("requests", REQUESTS, check=lambda b: b["total"] == 3 and b["items"][1]["fail_count"] > 0),
    Case("requests, one page", REQUESTS + "?limit=1&offset=1", check=lambda b: len(b["items"]) == 1),
    Case("requests, past the end", REQUESTS + "?offset=99", check=lambda b: b["items"] == []),
    Case("requests, limit too high", REQUESTS + "?limit=5001", expect=422, by="python"),
    Case("requests, foreign project", ROOT + "projects/{foreign}/requests", expect=404),
    Case("requests, unknown project", ROOT + "projects/{none}/requests", expect=404),
    Case("counts", SUMMARY, check=lambda b: b["requests"] == 3 and b["ncr_drafts"] > 0),
    Case("counts, foreign project", ROOT + "projects/{foreign}/summary", expect=404),
    Case("request", ONE, check=lambda b: len(b["stakes"]) == 9),
    Case("request, no stakes", ROOT + "requests/{stakeout_bare}", check=lambda b: b["stakes"] == []),
    Case("request, foreign project", ROOT + "requests/{stakeout_foreign}", expect=404),
    Case("request, unknown id", ROOT + "requests/{none}", expect=404, by="python"),
    Case("records", STAKE_RECORDS, check=lambda b: b["total"] == 3),
    Case("records, several", ROOT + "stakes/{stake_full}/records?limit=1", check=lambda b: len(b["items"]) == 1),
    Case("records, none yet", ROOT + "stakes/{stake_full_bare}/records", check=lambda b: b["total"] == 0),
    Case("records, foreign project", ROOT + "stakes/{stake_foreign_bare}/records", expect=404),
    Case("records, unknown id", ROOT + "stakes/{none}/records", expect=404, by="python"),
]

RECORD, POINT, REQUEST, KEPT, PROFILE = TABLES
AUDIT, ACTIVITY = "oe_core_audit_log", "oe_activity_log"
NOBODY = "00000000-0000-4000-8000-000000000000"
PROFILES = ROOT + "projects/{shared}/profiles"
MINE = ROOT + "projects/{mine}/settings"
NEW_PROFILE = {"name": "Büro", "reference": "§ 2", "items": {"wall": {"h_mm": 5, "v_mm": 2.5}, "default": {"h_mm": 10}}}


def logged(times: int = 1) -> dict[str, int]:
    return {f"INSERT {AUDIT}": times, f"INSERT {ACTIVITY}": times}


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "ann", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


CASES += [
    write("POST", "new profile", PROFILES, NEW_PROFILE, 201, leaves=logged() | {f"INSERT {PROFILE}": 1}),
    write(
        "POST", "new profile twice", PROFILES, NEW_PROFILE, 201, again=201, leaves=logged(2) | {f"INSERT {PROFILE}": 2}
    ),
    write(
        "POST",
        "new profiles at once",
        PROFILES,
        NEW_PROFILE,
        201,
        together=3,
        leaves=logged(3) | {f"INSERT {PROFILE}": 3},
    ),
    refused("POST", "a profile without tolerances", PROFILES, {"name": "x", "items": {}}, 422),
    refused("POST", "a tolerance of nothing", PROFILES, {"name": "x", "items": {"wall": {"h_mm": 0}}}, 422),
    refused("POST", "new profile as viewer", PROFILES, NEW_PROFILE, 403, who="viewer"),
    write("POST", "new profile from outside", ROOT + "projects/{foreign}/profiles", NEW_PROFILE, 404, who="stranger"),
    write("PUT", "switch a setting", SETTINGS, {"auto_ncr": False}, leaves=logged() | {f"UPDATE {KEPT}": 1}),
    write("PUT", "clear the profile", SETTINGS, {"default_tolerance_key": ""}, leaves=logged() | {f"UPDATE {KEPT}": 1}),
    write("PUT", "the settings as they are", SETTINGS, {"auto_ncr": True}, leaves=logged()),
    write("PUT", "nothing sent", SETTINGS, {}, leaves=logged()),
    write("PUT", "first settings", MINE, {"auto_ncr": True}, leaves=logged() | {f"INSERT {KEPT}": 1}),
    write(
        "PUT", "settings at once", SETTINGS, {"auto_ncr": False}, alone=(200,) * 3, leaves=logged(3) | {f"UPDATE {KEPT}": 1}
    ),
    write(
        "PUT",
        "the demo profile",
        SETTINGS,
        {"default_tolerance_key": "demo"},
        by="python",
        leaves=logged() | {f"UPDATE {KEPT}": 1},
    ),
    refused("PUT", "a profile nobody made", SETTINGS, {"default_tolerance_key": "project:" + NOBODY}, 422),
    refused("PUT", "settings as viewer", SETTINGS, {"auto_ncr": False}, 403, who="viewer"),
    write(
        "PUT", "settings from outside", ROOT + "projects/{foreign}/settings", {"auto_ncr": True}, 404, who="stranger"
    ),
    write("DELETE", "delete a request", ONE, expect=204, again=404, leaves=None),
    write(
        "DELETE",
        "delete an empty request",
        ROOT + "requests/{stakeout_bare}",
        expect=204,
        leaves=logged() | {f"DELETE {REQUEST}": 1},
    ),
    refused("DELETE", "delete a request of another project", ROOT + "requests/{stakeout_foreign}", None, 404),
    refused("DELETE", "delete a request as viewer", ONE, None, 403, who="viewer"),
    refused("DELETE", "delete no request", ROOT + "requests/" + NOBODY, None, 404),
]

# A new request, an edit of one and a stake added to it.
MADE, POINTS = "oe_setting_out_request", "oe_setting_out_point"
LOGS = ("oe_core_audit_log", "oe_activity_log")
EMPTIED, BARE = ROOT + "requests/{stakeout_bare}", ROOT + "requests/{stakeout_small}"
STAKES, BARE_STAKES = EMPTIED + "/stakes", BARE + "/stakes"
FULL_REQUEST = {
    "name": "  Achse Ü ",
    "item_type": "wall",
    "tol_h_mm": 5,
    "tol_v_mm": 2.25,
    "element_ref_type": "bim",
    "element_ref_id": "e-1",
    "element_ref_label": "Wand",
    "instrument": "TS16",
    "control_ref": "PP1",
    "note": "n",
}
FULL_STAKE = {
    "point_id": " A1 ",
    "e": 500000.12345,
    "n": -0.00055,
    "z": 12.5,
    "chainage": 7,
    "offset_m": -0.25,
    "code": "c",
}


def logged_once(table: str, verb: str, times: int = 1) -> dict[str, int]:
    rows = {f"INSERT {log}": times for log in LOGS}
    return rows | {f"{verb} {table}": times} if table else rows


def sent(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **({"who": "ann", "leaves": {}} | how))


def left(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return sent(method, name, path, body, expect, **({"by": "python"} | how))


def created(name: str, body: object, **how) -> Case:
    return sent("POST", name, REQUESTS, body, 201, **({"leaves": logged_once(MADE, "INSERT")} | how))


def edited(name: str, body: object, changed: bool = True, **how) -> Case:
    rows = logged_once(MADE if changed else "", "UPDATE")
    return sent("PATCH", name, ONE, body, 200, **({"leaves": rows} | how))


def staked(name: str, body: object, **how) -> Case:
    return sent("POST", name, STAKES, body, 201, **({"leaves": logged_once(POINTS, "INSERT")} | how))


CASES += [
    created("new request", FULL_REQUEST),
    created("new request, defaults", {"name": "x"}),
    created("new request, nulls", {"name": "x", "tol_h_mm": None, "tol_v_mm": None}),
    created("new request, halves", {"name": "x", "tol_h_mm": 0.25, "tol_v_mm": 0.35}),
    created("new request twice", {"name": "x"}, again=201, leaves=logged_once(MADE, "INSERT", 2)),
    created("new request with a profile", {"name": "x", "tolerance_key": "demo"}, by="python"),
    left("POST", "new request without a name", REQUESTS, {"name": "  "}, 422),
    left("POST", "new request of no kind", REQUESTS, {"name": "x", "item_type": "roof"}, 422),
    left("POST", "new request, no tolerance", REQUESTS, {"name": "x", "tol_h_mm": 0}, 422),
    left("POST", "new request, bad reference", REQUESTS, {"name": "x", "element_ref_type": "ifc"}, 422),
    left("POST", "new request as viewer", REQUESTS, {"name": "x"}, 403, who="viewer"),
    sent("POST", "new request from outside", ROOT + "projects/{foreign}/requests", {"name": "x"}, 404),
    edited("edit a request", {"name": " Neu ", "tol_h_mm": 7.25, "tol_v_mm": 1, "note": "n", "instrument": "i"}),
    edited("edit the references", {"element_ref_id": "e", "element_ref_label": "l", "control_ref": "c"}),
    edited("clear the tolerances", {"tol_h_mm": None, "tol_v_mm": None}),
    edited("a request as it is", {"tol_h_mm": 5, "note": ""}, changed=False),
    edited("edit with nothing", {}, changed=False),
    edited("edit with a null name", {"name": None}, changed=False),
    edited(
        "edit a request at once",
        {"name": "z"},
        alone=(200,) * 3,
        leaves=logged_once("", "UPDATE", 3) | {f"UPDATE {MADE}": 1},
    ),
    edited("edit the kind", {"item_type": "wall", "tolerance_key": "demo"}, by="python", leaves=None),
    left("PATCH", "edit the kind, the profile is gone", ONE, {"item_type": "wall"}, 422),
    left("PATCH", "edit to no name", ONE, {"name": ""}, 422),
    left("PATCH", "edit to too wide", ONE, {"tol_h_mm": 10001}, 422),
    left("PATCH", "edit as viewer", ONE, {"name": "y"}, 403, who="viewer"),
    sent("PATCH", "edit a foreign request", ROOT + "requests/{stakeout_foreign}", {"name": "y"}, 404),
    left("PATCH", "edit an unknown request", ROOT + "requests/{none}", {"name": "y"}, 404),
    staked("new stake", FULL_STAKE),
    staked("new stake, next to nothing", FULL_STAKE | {"n": -0.00005}, by="python"),
    staked("new stake, only a place", {"point_id": "A1", "e": 1, "n": 2}),
    sent("POST", "new stake after others", BARE_STAKES, {"point_id": "A1", "e": 1, "n": 2}, 201, leaves=None),
    left("POST", "a stake id taken", BARE_STAKES, {"point_id": "P01", "e": 1, "n": 2}, 409),
    staked("new stake twice", {"point_id": "A1", "e": 1, "n": 2}, again=409),
    left("POST", "a stake with no place", STAKES, {"point_id": "A1", "e": 1}, 422),
    left("POST", "a stake with no id", STAKES, {"e": 1, "n": 2}, 422),
    left("POST", "a stake as viewer", STAKES, {"point_id": "A1", "e": 1, "n": 2}, 403, who="viewer"),
    sent(
        "POST",
        "a stake on a foreign request",
        ROOT + "requests/{stakeout_foreign}/stakes",
        {"point_id": "A1", "e": 1, "n": 2},
        404,
    ),
]

# Alignments by intersection points, the stake list of a road, measurements and the demo.
PREVIEW, ROAD_LIST = ROOT + "alignment/preview", ROOT + "road/stake-list"
DEMO, DEMO_ROAD = ROOT + "projects/{project_id}/demo/riverside", ROOT + "projects/{project_id}/demo/riverside/road"
ALIGN, MEASURED = ROOT + "requests/{request_id}/alignment", ROOT + "requests/{request_id}/measured"
TAKEN = ROOT + "stakes/{stake_id}/records"
GAUGE, GAUGED = ROOT + "requests/{stakeout_gauge}", ROOT + "stakes/{stake_gauge_0}/records"


def ip(e: float, n: float, radius: float = 0, name: str = "") -> dict[str, object]:
    return {"e": e, "n": n, "radius": radius, "name": name}


ROAD = {
    "name": " Zufahrt Ü ",
    "ips": [
        ip(388950, 5818950),
        ip(389050, 5818950, 120, "IP eins"),
        ip(389120, 5819010, 60),
        ip(389120, 5819090, 45),
        ip(389200.25, 5819120.5),
    ],
    "start_chainage": 12.5,
    "design_speed_kmh": 50,
}
TIGHT = {"ips": [ip(0, 0), ip(100, 0, 90), ip(100, 60, 90), ip(200, 60)], "design_speed_kmh": 30}
LANDXML = """<?xml version="1.0" encoding="UTF-8"?>
<!-- a road -->
<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.landxml.org/schema/LandXML-1.2 x.xsd" version="1.2">
  <CgPoints><CgPoint name="A">1 2 3</CgPoint><CgPoint name="A">1 2</CgPoint><CgPoint>1 2</CgPoint></CgPoints>
  <Alignments name="all">
    <Alignment name="B &amp; C" length="1" staStart="100.0">
      <CoordGeom>
        <Line><Start>1000 2000</Start><End>1100 2000</End></Line>
        <Curve rot="cw"><Start>1100 2000</Start><Center>1100 2050</Center><End>1150 2050</End></Curve>
        <Spiral length="50" radiusStart="INF" radiusEnd="100" rot="cw" spiType="clothoid">
          <Start>1150 2050</Start><PI>1150 2070</PI><End>1146 2099</End>
        </Spiral>
        <Spiral length="50" rot="cw"><Start>1150 2050</Start></Spiral>
        <Chain>1 2</Chain>
      </CoordGeom>
      <Profile><ProfAlign name="P"><PVI>100 10</PVI><ParaCurve length="40">180 12.5</ParaCurve><PVI>250 11</PVI>
      </ProfAlign></Profile>
    </Alignment>
    <Alignment name="bare"><CoordGeom><Line><Start>0 0</Start><End>0 50</End></Line></CoordGeom></Alignment>
  </Alignments>
</LandXML>
"""
LIST = {
    "landxml": LANDXML,
    "interval": 25,
    "offsets": [0, -3.5, 3.5],
    "crossfall_pct": 2.5,
    "measured": [{"chainage": 125, "z": 10.75}, {"chainage": 150, "offset": 3.5, "z": 11}, {"chainage": 275, "z": 1}],
}
FILE = (
    "point;e;n;z;instrument;control;by;note\n"
    "C-03;389060,012;5819029,991;34,302;;;;\n"
    'C-04;389080,004;5819029,997;;TS2;CP9;Öz;"a;b"\n'
    "\n"
    "C-99;1;2;;;;;\n"
    "C-03;x;2;;;;;\n"
)
ON_SPOT = {"measured_e": 0.001, "measured_n": 7}

BASE = {
    f"PUT {ALIGN}": ROOT + "requests/{stakeout_full}/alignment",
    f"POST {MEASURED}": ROOT + "requests/{stakeout_full}/measured",
    f"POST {TAKEN}": STAKE_RECORDS,
    f"PATCH {ROOT}requests/{{request_id}}": ONE,
    f"POST {ROOT}requests/{{request_id}}/stakes": STAKES,
}
BODY = {
    f"POST {PREVIEW}": ROAD,
    f"POST {ROAD_LIST}": LIST,
    f"PUT {ALIGN}": ROAD,
    f"POST {MEASURED}": {"text": "P06,0.001,7\n"},
    f"POST {TAKEN}": ON_SPOT,
    f"PATCH {ROOT}requests/{{request_id}}": {"name": "z"},
    f"POST {ROOT}requests/{{request_id}}/stakes": {"point_id": "A1", "e": 1, "n": 2},
    f"POST {ROOT}projects/{{project_id}}/requests": {"name": "x"},
    f"POST {ROOT}projects/{{project_id}}/profiles": NEW_PROFILE,
    f"PUT {ROOT}projects/{{project_id}}/settings": {"auto_ncr": False},
}
#: Python saves the request first and its alignment and stakes after it.
IN_STEPS = {f"POST {DEMO}", f"POST {DEMO_ROAD}"}


def shown(name: str, body: object, **how) -> Case:
    return sent("POST", name, PREVIEW, body, 200, **how)


def listed(name: str, body: dict, **how) -> Case:
    return sent("POST", name, ROAD_LIST, {"landxml": LANDXML} | body, 200, **how)


def aligned(name: str, body: object, request: str = "{stakeout_gauge}", **how) -> Case:
    how = {"leaves": logged_once(MADE, "UPDATE")} | how
    return sent("PUT", name, ROOT + f"requests/{request}/alignment", body, 200, **how)


def measured(name: str, body: object, **how) -> Case:
    return sent("POST", name, GAUGED, body, 201, **({"leaves": logged_once(RECORD, "INSERT")} | how))


def demo(name: str, path: str, project: str, expect: int = 200, **how) -> Case:
    path = path.replace("{project_id}", project)
    return Case(name, path, method="POST", expect=expect, **({"who": "ann", "leaves": None} | how))


CASES += [
    shown("design a road", ROAD, check=lambda b: b["fits"] and len(b["curves"]) == 3 and len(b["findings"]) == 1),
    shown("design a road, no speed", {"ips": ROAD["ips"]}, check=lambda b: b["min_radius"] is None),
    shown("design a road, other ticks", ROAD | {"tick_interval": 7.3, "label_interval": 36.5, "start_chainage": -50}),
    shown("design a straight", {"ips": [ip(0, 0), ip(3, 4)]}, check=lambda b: b["length"] == 5),
    shown("design a corner without a curve", {"ips": [ip(0, 0), ip(50, 0), ip(50, 50), ip(0, 90, 20), ip(0, 200)]}),
    shown("curves that overlap", TIGHT, check=lambda b: not b["fits"] and b["alignment"] is None),
    shown("curves that overlap, faster", TIGHT | {"design_speed_kmh": 400}, check=lambda b: len(b["findings"]) == 3),
    Case("design a road, German", PREVIEW + "?locale=de", method="POST", body=ROAD, who="ann", leaves={}),
    left("POST", "design a road, unknown language", PREVIEW + "?locale=xx", ROAD, 200),
    left("POST", "design from one point", PREVIEW, {"ips": [ip(0, 0)]}, 422),
    left("POST", "design from one place", PREVIEW, {"ips": [ip(1, 1), ip(1, 1)]}, 422),
    left("POST", "design that doubles back", PREVIEW, {"ips": [ip(0, 0), ip(9, 0, 1), ip(0, 0)]}, 422),
    left("POST", "design with a negative radius", PREVIEW, {"ips": [ip(0, 0), ip(9, 0, -1), ip(9, 9)]}, 422),
    listed("stake list", LIST, check=lambda b: len(b["rows"]) > 20 and len(b["findings"]) == 2 and b["has_profile"]),
    listed("stake list, as built", LIST | {"mode": "as_built"}, check=lambda b: any(r["cut_fill"] for r in b["rows"])),
    listed("stake list, a part", {"interval": 7.5, "start": 110, "end": 171.3}),
    listed("stake list, beyond the ends", {"start": 0, "end": 500, "interval": 50}),
    listed("stake list, by name", {"alignment_name": "bare"}, check=lambda b: not b["has_profile"] and b["problems"]),
    left("POST", "stake list, no such name", ROAD_LIST, LIST | {"alignment_name": "none"}, 422),
    left("POST", "stake list, end before start", ROAD_LIST, LIST | {"start": 150, "end": 110}, 422),
    left("POST", "stake list, no XML", ROAD_LIST, {"landxml": "a road"}, 422),
    left("POST", "stake list, other XML", ROAD_LIST, {"landxml": "<Road/>"}, 422),
    left("POST", "stake list, no interval", ROAD_LIST, LIST | {"interval": 0}, 422),
    aligned("store an alignment", ROAD, check=lambda b: b["saved"]),
    aligned("replace an alignment", ROAD, "{stakeout_full}"),
    aligned("store an alignment twice", ROAD, again=200, leaves=logged_once("", "", 2) | {f"UPDATE {MADE}": 1}),
    left("PUT", "store curves that overlap", GAUGE + "/alignment", TIGHT, 422),
    left("PUT", "store an alignment as viewer", ONE + "/alignment", ROAD, 403, who="viewer"),
    left("PUT", "store a foreign alignment", ROOT + "requests/{stakeout_foreign}/alignment", ROAD, 404),
    left("PUT", "store an alignment nowhere", ROOT + "requests/{none}/alignment", ROAD, 404),
    measured(
        "a stake within its tolerance",
        {"measured_e": 389060.004, "measured_n": 5819029.997, "measured_z": 34.298, "note": " ok "},
        check=lambda b: b["verdict"] == "pass" and b["d_mm"] == 5 and b["dz_mm"] == -2 and b["instrument"] == "TS16",
    ),
    measured(
        "a stake off its place",
        {"measured_e": 389060.012, "measured_n": 5819029.991, "instrument": "", "control_ref": "CP7"},
        check=lambda b: b["verdict"] == "fail" and b["d_mm"] == 15 and b["instrument"] == "",
    ),
    measured(
        "a stake off its height",
        {"measured_e": 389060, "measured_n": 5819030, "measured_z": 34.31},
        check=lambda b: b["verdict"] == "fail",
    ),
    measured("a stake measured twice", ON_SPOT, again=201, leaves=logged_once(RECORD, "INSERT", 2)),
    sent(
        "POST",
        "a stake without a tolerance",
        ROOT + "stakes/{stake_elsewhere_bare}/records",
        ON_SPOT,
        201,
        leaves=logged_once(RECORD, "INSERT"),
        check=lambda b: b["verdict"] == "no_tolerance",
    ),
    left(
        "POST",
        "a failed stake with a draft of its own",
        STAKE_RECORDS,
        {"measured_e": 1, "measured_n": 7},
        201,
        leaves=None,
    ),
    left("POST", "a measurement without a north", GAUGED, {"measured_e": 1}, 422),
    left("POST", "a measurement as viewer", STAKE_RECORDS, ON_SPOT, 403, who="viewer"),
    left("POST", "a measurement of a foreign stake", ROOT + "stakes/{stake_foreign_bare}/records", ON_SPOT, 404),
    left("POST", "a measurement of no stake", ROOT + "stakes/{none}/records", ON_SPOT, 404),
    sent(
        "POST",
        "measurements from a file",
        GAUGE + "/measured",
        {"text": FILE, "filename": "m.csv"},
        200,
        leaves=logged_once(RECORD, "INSERT", 2),
        check=lambda b: (b["recorded"], b["passed"], b["failed"], len(b["problems"])) == (2, 1, 1, 2),
    ),
    sent(
        "POST",
        "measurements without headings",
        GAUGE + "/measured",
        {"text": "C-04,389080.004,5819029.997\r\nC-04,389080,5819030,1.5"},
        200,
        leaves=logged_once(RECORD, "INSERT", 2),
    ),
    sent("POST", "a file of unknown stakes", GAUGE + "/measured", {"text": "a\tb\tc\nq\t1\t2"}, 200),
    sent("POST", "a file of blanks", GAUGE + "/measured", {"text": " \n,\n"}, 200, check=lambda b: b["recorded"] == 0),
    left("POST", "a file of nothing", GAUGE + "/measured", {"text": ""}, 422),
    left("POST", "a file as viewer", ONE + "/measured", {"text": "a"}, 403, who="viewer"),
    left("POST", "a file for a foreign request", ROOT + "requests/{stakeout_foreign}/measured", {"text": "a"}, 404),
    demo("load the demo", DEMO, "{mine}", check=lambda b: b["point_count"] == 2 and b["stakes"][0]["chainage"] == 60),
    demo("load the demo twice", DEMO, "{mine}", again=200),
    demo("load the demo as viewer", DEMO, "{shared}", 403, who="viewer", by="python", leaves={}),
    demo("load the demo elsewhere", DEMO, "{foreign}", 404, leaves={}),
    demo("load the road", DEMO_ROAD, "{mine}", check=lambda b: b["saved"] and len(b["findings"]) == 1),
    demo("load the road twice", DEMO_ROAD, "{mine}", again=200),
    demo("load the road as viewer", DEMO_ROAD, "{shared}", 403, who="viewer", by="python", leaves={}),
    demo("load the road elsewhere", DEMO_ROAD, "{foreign}", 404, leaves={}),
]
