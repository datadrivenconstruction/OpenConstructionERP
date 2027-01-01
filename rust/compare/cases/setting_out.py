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
