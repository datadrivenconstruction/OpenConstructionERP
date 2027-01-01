"""Cases for the mine units and survey periods of a project, and for the plain records of a unit."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from kit import UNKNOWN, Case, Reader, World

API = "/api/v1/mine-survey/projects"
UNITS = f"{API}/{{shared}}/units"
PERIODS = f"{API}/{{shared}}/periods"
ID = "319e0000-0000-4000-8000-{:012}"

TABLES = ["oe_mine_period_entry", "oe_mine_period", "oe_mine_unit"]
ENTRY, UNIT, PERIOD = "oe_mine_period_entry", "oe_mine_unit", "oe_mine_period"
MATERIAL, PATTERN = "oe_mine_material", "oe_mine_blast_pattern"
FACE, PROFILE, VOLUME = (
    "oe_mine_drive_face",
    "oe_mine_drive_profile",
    "oe_survey_volume",
)


async def seed(world: World) -> None:
    shared = world.projects["shared"]
    units = [
        ("B-2", "bench", "2.7000"),
        ("A-1", "stope", None),
        ("C-3", "drive", "0.1000"),
    ]
    for at, (code, kind, density) in enumerate(units):
        await world.add(
            "oe_mine_unit", id=ID.format(at), project_id=shared, code=code, name=f"Sohle «{at}»", unit_type=kind,
            density_t_m3=Decimal(density) if density else None,
            design_ch_from_m=Decimal("1234567.125") if at == 2 else None,
            design_ch_to_m=Decimal("100.000") if at == 2 else None,
            design_area_m2=Decimal("0.001") if at == 2 else None,
        )  # fmt: skip
    for at, month in enumerate((1, 3, 2)):
        await world.add(
            "oe_mine_period", id=ID.format(10 + at), project_id=shared, label=f"2026-0{month}",
            period_start=date(2026, month, 1), period_end=date(2026, month, 28),
            band_lo_pct=Decimal("-5.00") if at else None, band_hi_pct=Decimal("5.50") if at else None,
        )  # fmt: skip
    for unit, period in ((0, 10), (0, 11), (1, 10)):
        world.objects[f"line_{unit}_{period}"] = await world.add(
            "oe_mine_period_entry",
            project_id=shared,
            unit_id=ID.format(unit),
            period_id=ID.format(period),
            details="{}",
        )


SHOWN_MATERIAL, SHOWN_PATTERN = ID.format(90), ID.format(91)


async def arrive(world: World) -> None:
    """What only the writes need. The reads do not see any of it."""
    shared = world.projects["shared"]
    world.objects["material_id"] = await world.fill(
        MATERIAL,
        project_id=shared,
        unit_id=ID.format(0),
        name="Erz",
        ring="[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]]",
    )
    world.objects["pattern_id"] = await world.fill(PATTERN, project_id=shared, unit_id=ID.format(0))
    world.objects["pattern_id"] = await world.fill(PATTERN, project_id=shared, unit_id=ID.format(0))
    for name, depth in (("H-1", "12.5"), ("H, 2", "9")):
        await world.fill(
            "oe_mine_blast_hole",
            project_id=shared,
            pattern_id=world.objects["pattern_id"],
            hole_id=name,
            design_e=Decimal("500000.1234"),
            design_n=Decimal("5400000.5"),
            design_depth_m=Decimal("10"),
            drilled_e=Decimal("500000.6"),
            drilled_n=Decimal("5400000.5"),
            drilled_depth_m=Decimal(depth),
        )
    await world.add(
        MATERIAL, id=SHOWN_MATERIAL, project_id=shared, unit_id=ID.format(2), name="Ärz", material="ore",
        ring="[[500000.5, 0.25], [500010.5, 0.25], [500010.5, 7.75], [500000.5, 7.75]]", source="manual",
        source_filename="",
    )  # fmt: skip
    await world.add(
        PATTERN, id=SHOWN_PATTERN, project_id=shared, code="SP-9", name="Sohle 9", note="",
        collar_tol_m=Decimal("0.100"), depth_tol_m=Decimal("0.200"),
    )  # fmt: skip
    # A hole in place, one off its collar and short, and one not drilled.
    for name, east, depth in (("H1", "0.0500", "10.100"), ("H2", "0.3000", "9.500"), ("H3", None, None)):
        await world.add(
            "oe_mine_blast_hole", project_id=shared, pattern_id=SHOWN_PATTERN, hole_id=name,
            design_e=Decimal("0"), design_n=Decimal("0"), design_depth_m=Decimal("10.000"),
            drilled_e=Decimal(east) if east else None, drilled_n=Decimal("0") if east else None,
            drilled_depth_m=Decimal(depth) if depth else None,
        )  # fmt: skip
    for name, status in (("draft_volume", "draft"), ("confirmed_volume", "confirmed")):
        world.objects[name] = await world.fill(VOLUME, project_id=shared, status=status, coverage_pct=Decimal(100))
    for line, column, value in (
        ("line_0_10", "actual_volume_id", world.objects["draft_volume"]),
        ("line_0_11", "claim_entry_id", UNKNOWN),
        ("line_1_10", "actual_volume_id", world.objects["confirmed_volume"]),
    ):
        await world.db.execute(
            f"UPDATE {ENTRY} SET {column} = $1 WHERE id = $2",
            value,
            world.objects[line],
        )


async def leave(world: World) -> None:
    await world.db.execute(f"UPDATE {ENTRY} SET actual_volume_id = NULL, claim_entry_id = NULL")
    await world.db.execute(f"DELETE FROM {MATERIAL} WHERE id = $1", world.objects["material_id"])
    await world.db.execute(f"DELETE FROM {PATTERN} WHERE id = $1", world.objects["pattern_id"])
    await world.db.execute(f"DELETE FROM {MATERIAL} WHERE id = $1", SHOWN_MATERIAL)
    await world.db.execute(f"DELETE FROM {PATTERN} WHERE id = $1", SHOWN_PATTERN)
    for name in ("draft_volume", "confirmed_volume"):
        await world.db.execute(f"DELETE FROM {VOLUME} WHERE id = $1", world.objects[name])


EMPTY = [
    Case("no units", UNITS, check=lambda body: body["total"] == 0),
    Case("no periods", PERIODS, check=lambda body: body["total"] == 0),
]

CASES = [
    Case(
        "units",
        UNITS,
        check=lambda body: [unit["entry_count"] for unit in body["items"]] == [1, 2, 0],
    ),
    Case("units, a page", f"{UNITS}?offset=1&limit=1"),
    Case(
        "units, past the end",
        f"{UNITS}?offset=9",
        check=lambda body: body["items"] == [],
    ),
    Case("units, too many", f"{UNITS}?limit=5001", expect=422, by="python"),
    Case("units, someone else's", f"{API}/{{foreign}}/units", expect=404),
    Case("periods", PERIODS, check=lambda body: body["total"] == 3),
    Case("periods, a page", f"{PERIODS}?offset=1&limit=1"),
    Case("periods, someone else's", f"{API}/{{foreign}}/periods", expect=404),
]

ROOT = "/api/v1/mine-survey"
ROCK, DRIVE_C = ID.format(0), ID.format(2)
UNIT_PATH, UNUSED = f"{ROOT}/units/{ROCK}", f"{ROOT}/units/{DRIVE_C}"
LINE = ROOT + "/entries/{line_0_10}"
CLAIMED = ROOT + "/entries/{line_0_11}"
CONFIRMED = ROOT + "/entries/{line_1_10}"
MATERIALS, FACES = f"{UNIT_PATH}/materials", f"{UNUSED}/faces"
PROFILES, IMPORT = f"{UNUSED}/profiles", f"{UNUSED}/profiles/import"
RING = [
    [500000.12345, 5400000.5],
    [500010.5, 5400000.5],
    [500010.5, 5400012.25],
    [500000.0, 5400012.25],
]
OUTLINE = [[0, 0], [4.5, 0], [4.5, 3.2], [0, 3.2]]
CSV = "Chainage;Area;design_area\n10,5;14,25;12\n20;;\nx;1\n\n30;15.5\n"


def post(name: str, path: str, body=None, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


def says(**wanted):  # noqa: ANN003, ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


def one(kind: str, table: str) -> dict[str, int]:
    return {f"{kind} {table}": 1}


BODY = {
    "POST " + f"{API}/{{project_id}}/units": {"name": "New unit"},
    "POST " + f"{API}/{{project_id}}/periods": {"label": "2027-02"},
    "PATCH " + f"{ROOT}/units/{{unit_id}}": {"name": " Renamed "},
    "POST " + f"{ROOT}/units/{{unit_id}}/materials": {"ring": RING},
    "POST " + f"{ROOT}/units/{{unit_id}}/faces": {"chainage_m": 12.5},
    "POST " + f"{ROOT}/units/{{unit_id}}/profiles": {
        "chainage_m": 12.5,
        "actual_area_m2": 14.2,
    },
    "POST " + f"{ROOT}/units/{{unit_id}}/profiles/import": {"text": CSV},
}

FULL_UNIT = {
    "name": " Ärzgang ",
    "unit_type": "drive",
    "density_t_m3": 2.71828,
    "note": "Sohle",
    "design_ch_from_m": 0,
    "design_ch_to_m": 250.5,
    "design_area_m2": 14.4,
}
FULL_PERIOD = {
    "label": "2028-02",
    "band_lo_pct": 1.5,
    "band_hi_pct": 7.005,
    "truck_tolerance_pct": 3,
    "overbreak_tol_pct": 5,
    "profile_label": " LV ",
    "note": "n",
}

WRITES = [
    post(
        "a new unit",
        UNITS,
        {"name": "New unit"},
        check=says(code="MU-001"),
        leaves=one("INSERT", UNIT),
    ),
    post(
        "a unit with all of it",
        UNITS,
        FULL_UNIT,
        check=says(name="Ärzgang", density_t_m3=2.7183),
    ),
    post("a unit that is there", UNITS, {"name": " SOHLE «1» "}, 409, leaves={}),
    post("a unit twice", UNITS, {"name": "Twice"}, again=409),
    post("a unit without a name", UNITS, {}, 422, by="python"),
    post(
        "a unit of no kind",
        UNITS,
        {"name": "x", "unit_type": "shaft"},
        422,
        by="python",
    ),
    post(
        "a unit, someone else's",
        f"{API}/{{foreign}}/units",
        {"name": "x"},
        404,
        leaves={},
    ),
    post("a unit, a viewer", UNITS, {"name": "x"}, 403, who="viewer", leaves={}),
    post(
        "a unit, German",
        UNITS,
        {"name": "Sohle «0»"},
        409,
        headers={"Accept-Language": "de"},
        leaves={},
    ),
    post(
        "a new period",
        PERIODS,
        {"label": "2027-02"},
        check=says(period_end="2027-02-28"),
    ),
    post(
        "a period of a leap year",
        PERIODS,
        FULL_PERIOD,
        check=says(period_end="2028-02-29", profile_label="LV"),
    ),
    post("a period that is there", PERIODS, {"label": "2026-01"}, 409, leaves={}),
    post("a period twice", PERIODS, {"label": "2027-03"}, again=409),
    post("a period of month 13", PERIODS, {"label": "2027-13"}, 422, by="python"),
    post(
        "a period with half a band",
        PERIODS,
        {"label": "2027-04", "band_lo_pct": 1},
        422,
        by="python",
    ),
    post(
        "a period, someone else's",
        f"{API}/{{foreign}}/periods",
        {"label": "2027-02"},
        404,
        leaves={},
    ),
    patch(
        "rename a unit",
        UNIT_PATH,
        {"name": " Renamed "},
        check=says(name="Renamed", entry_count=2),
    ),
    patch("change all of a unit", UNUSED, FULL_UNIT, check=says(design_ch_from_m=0.0)),
    patch(
        "clear the design of a unit",
        UNUSED,
        {"design_ch_from_m": None, "design_area_m2": None},
    ),
    patch(
        "change nothing",
        UNIT_PATH,
        {"name": "sohle «0»", "density_t_m3": 2.7},
        leaves={},
    ),
    patch("change an empty body", UNIT_PATH, {}, leaves={}),
    patch("a name of another unit", UNIT_PATH, {"name": "Sohle «1»"}, 409, leaves={}),
    patch("change a unit twice", UNIT_PATH, {"note": "n"}, again=200),
    patch("change a unit at once", UNIT_PATH, {"note": "n"}, together=3, statuses=(200,)),
    patch(
        "change an unknown unit",
        f"{ROOT}/units/{UNKNOWN}",
        {"note": "n"},
        404,
        leaves={},
    ),
    patch(
        "change a unit, an outsider",
        UNIT_PATH,
        {"note": "n"},
        404,
        who="stranger",
        leaves={},
    ),
    delete("delete an unused unit", UNUSED, leaves=one("DELETE", UNIT) | one("DELETE", MATERIAL)),
    delete("delete a unit in use", UNIT_PATH, 409, leaves={}),
    delete("delete an unknown unit", f"{ROOT}/units/{UNKNOWN}", 404, leaves={}),
    delete("delete a unit twice", UNUSED, again=404),
    delete("delete a unit at once", UNUSED, together=3, statuses=(204, 404)),
    delete("delete a unit, an outsider", UNUSED, 404, who="stranger", leaves={}),
    delete("delete a line", LINE),
    delete("delete a claimed line", CLAIMED, 409, leaves={}),
    delete("delete a line with a confirmed volume", CONFIRMED, 409, leaves={}),
    delete("delete a line twice", LINE, again=404),
    delete("delete an unknown line", f"{ROOT}/entries/{UNKNOWN}", 404, leaves={}),
    delete("delete a line, an outsider", LINE, 404, who="stranger", leaves={}),
    delete(
        "delete a material",
        ROOT + "/materials/{material_id}",
        leaves=one("DELETE", MATERIAL),
    ),
    delete("delete a material twice", ROOT + "/materials/{material_id}", again=404),
    delete(
        "delete a material, an outsider",
        ROOT + "/materials/{material_id}",
        404,
        who="stranger",
        leaves={},
    ),
    delete("delete an unknown material", f"{ROOT}/materials/{UNKNOWN}", 404, leaves={}),
    delete(
        "delete a pattern",
        ROOT + "/blast-patterns/{pattern_id}",
        leaves=one("DELETE", PATTERN) | {"DELETE oe_mine_blast_hole": 2},
    ),
    delete("delete a pattern twice", ROOT + "/blast-patterns/{pattern_id}", again=404),
    delete(
        "delete a pattern, a viewer",
        ROOT + "/blast-patterns/{pattern_id}",
        403,
        who="viewer",
        leaves={},
    ),
    delete("delete an unknown pattern", f"{ROOT}/blast-patterns/{UNKNOWN}", 404, leaves={}),
    post("a material", MATERIALS, {"ring": RING}, leaves=one("INSERT", MATERIAL)),
    post(
        "a material with all of it",
        MATERIALS,
        {"material": "waste", "name": " Taubes ", "density_t_m3": 1.85, "ring": RING},
        check=says(name="Taubes"),
    ),
    post(
        "a material without an area",
        MATERIALS,
        {"ring": [[0, 0], [1, 1], [2, 2]]},
        422,
        by="python",
    ),
    post(
        "a material of two points",
        MATERIALS,
        {"ring": [[0, 0], [1, 1]]},
        422,
        by="python",
    ),
    post("a material twice", MATERIALS, {"ring": RING}, again=201),
    post(
        "a material, an unknown unit",
        f"{ROOT}/units/{UNKNOWN}/materials",
        {"ring": RING},
        404,
        leaves={},
    ),
    post(
        "a material, an outsider",
        MATERIALS,
        {"ring": RING},
        404,
        who="stranger",
        leaves={},
    ),
    post(
        "a face",
        FACES,
        {"chainage_m": 12.3455, "picked_on": "2026-02-03", "note": "Ort"},
    ),
    post(
        "a face of a period",
        FACES,
        {"chainage_m": 20, "period_id": ID.format(10)},
        leaves=one("INSERT", FACE),
    ),
    post("a face twice", FACES, {"chainage_m": 20}, again=201),
    post("a face before the portal", FACES, {"chainage_m": -1}, 422, by="python"),
    post("a face, an outsider", FACES, {"chainage_m": 1}, 404, who="stranger", leaves={}),
    post(
        "a profile",
        PROFILES,
        {"chainage_m": 50, "actual_area_m2": 14.2},
        leaves=one("INSERT", PROFILE),
    ),
    post(
        "a profile with a design",
        PROFILES,
        {"chainage_m": 150, "actual_area_m2": 14.2, "design_area_m2": 13},
    ),
    post("a profile from its outline", PROFILES, {"chainage_m": 5, "ring": OUTLINE}),
    post("a profile without anything", PROFILES, {"chainage_m": 5}, 422, by="python"),
    post(
        "a profile twice",
        PROFILES,
        {"chainage_m": 50, "actual_area_m2": 14.2},
        again=201,
    ),
    post(
        "a profile, an outsider",
        PROFILES,
        {"chainage_m": 1, "actual_area_m2": 1},
        404,
        who="stranger",
        leaves={},
    ),
    post("import profiles", IMPORT, {"text": CSV}, 200, check=lambda body: len(body) == 2),
    post(
        "import profiles with commas",
        IMPORT,
        {"text": "ch,actual_area\n1,2.5\n2,3\n"},
        200,
    ),
    post(
        "import nothing",
        IMPORT,
        {"text": "chainage;area\n"},
        200,
        check=lambda body: body == [],
        leaves={},
    ),
    post("import quoted", IMPORT, {"text": 'chainage,area\n"1",2\n'}, 200, by="python"),
    post("import an empty text", IMPORT, {"text": ""}, 422, by="python"),
    post("import, an outsider", IMPORT, {"text": CSV}, 404, who="stranger", leaves={}),
]
CASES += WRITES

PERIOD_A, PERIOD_B = (
    f"{ROOT}/periods/{ID.format(10)}",
    f"{ROOT}/periods/{ID.format(11)}",
)
PERIOD_C = f"{ROOT}/periods/{ID.format(12)}"
ENTRIES = f"{PERIOD_C}/entries"
NEW_LINE = {"unit_id": ROCK, "plan_m3": 1234.5678}
CONFIRM = "/confirm-actual"
#: An editor may write a line and still not confirm its volume.
READERS = {"POST " + f"{ROOT}/entries/{{entry_id}}/confirm-actual": Reader(("manager", "superuser"))}
BODY.update(
    {
        "PATCH " + f"{ROOT}/periods/{{period_id}}": {"note": "new"},
        "POST " + f"{ROOT}/periods/{{period_id}}/entries": NEW_LINE,
        "PATCH " + f"{ROOT}/entries/{{entry_id}}": {"note": "new"},
    }
)

PERIOD_CASES = [
    Case(
        "a period with its lines",
        PERIOD_A,
        check=lambda body: len(body["entries"]) == 2,
    ),
    Case("a period in German", PERIOD_B + "?locale=de"),
    Case("a period without lines", PERIOD_C, check=says(entries=[])),
    Case(
        "a period, findings in no language of the interface",
        PERIOD_A + "?locale=de-DE",
        by="python",
    ),
    Case("a period that is not", f"{ROOT}/periods/{UNKNOWN}", expect=404),
    Case("a period, an outsider", PERIOD_A, expect=404, who="stranger"),
    patch(
        "the band and the checks",
        PERIOD_A,
        {
            "band_lo_pct": 90,
            "band_hi_pct": 110.005,
            "truck_tolerance_pct": 5,
            "overbreak_tol_pct": 2.5,
            "profile_label": " LV ",
            "note": "x",
        },
    ),
    patch("one end of the band", PERIOD_A, {"band_lo_pct": 1}, 422, leaves={}),
    patch("the lower end of a band that is there", PERIOD_C, {"band_lo_pct": 1}, leaves=one("UPDATE", PERIOD)),
    patch("the ends the wrong way", PERIOD_B, {"band_lo_pct": 10}, 422, leaves={}),
    patch("the band taken away", PERIOD_B, {"band_lo_pct": None, "band_hi_pct": None}),
    patch("nothing of a period", PERIOD_B, {}, leaves={}),
    patch("a period, a viewer", PERIOD_B, {"note": "x"}, 403, who="viewer", leaves={}),
    patch(
        "a period, somebody outside",
        PERIOD_B,
        {"note": "x"},
        404,
        who="stranger",
        leaves={},
    ),
    post("a line", ENTRIES, NEW_LINE, check=says(plan_m3=1234.568)),
    post(
        "a line by the name of its unit",
        ENTRIES,
        {"unit_name": " SOHLE «0» ", "plan_m3": 10, "density_t_m3": 2.5},
    ),
    post(
        "a line of a drive",
        ENTRIES,
        {"unit_id": DRIVE_C, "plan_m3": 0, "plan_advance_m": 12},
    ),
    post("a line twice", ENTRIES, NEW_LINE, again=409),
    post("a line at once twice", ENTRIES, NEW_LINE, together=2, statuses=[201, 409]),
    post(
        "a line of a unit that is not",
        ENTRIES,
        {"unit_id": UNKNOWN, "plan_m3": 1},
        404,
        leaves={},
    ),
    post(
        "a line with a new unit",
        ENTRIES,
        {"unit_name": "Neu", "plan_m3": 1},
        by="python",
    ),
    post("a line without a unit", ENTRIES, {"plan_m3": 1}, 422, by="python"),
    post("a line, a viewer", ENTRIES, NEW_LINE, 403, who="viewer", leaves={}),
    post("a line, an outsider", ENTRIES, NEW_LINE, 404, who="stranger", leaves={}),
    patch(
        "a line with its numbers",
        CONFIRMED + "?locale=de",
        {
            "plan_m3": 100.0005,
            "plan_t": None,
            "actual_advance_m": 3.5,
            "plan_advance_m": 4,
            "density_t_m3": 2.65,
            "note": "x",
        },
    ),
    patch("a line, nothing sent", CONFIRMED, {}, leaves={}),
    patch("a line on a claim", CLAIMED, {"note": "x"}, 409, leaves={}),
    patch("a line that is not", f"{ROOT}/entries/{UNKNOWN}", {"note": "x"}, 404, leaves={}),
    patch("a line, a viewer", LINE, {"note": "x"}, 403, who="viewer", leaves={}),
    patch("a line, an outsider", LINE, {"note": "x"}, 404, who="stranger", leaves={}),
    post("confirm what is confirmed", CONFIRMED + CONFIRM, {}, 200, who="manager", leaves={}),
    post("confirm a draft", LINE + CONFIRM, {}, 200, who="manager", by="python"),
    post("confirm nothing computed", CLAIMED + CONFIRM, {}, 422, who="manager", leaves={}),
    post("confirm, an editor", CONFIRMED + CONFIRM, {}, 403, by="python", leaves={}),
    post("confirm, a viewer", CONFIRMED + CONFIRM, {}, 403, who="viewer", by="python"),
    post("confirm, an outsider", CONFIRMED + CONFIRM, {}, 404, who="stranger", leaves={}),
    delete("a period on a claim", PERIOD_B, 409, leaves={}),
    delete("a period, a viewer", PERIOD_C, 403, who="viewer", leaves={}),
    delete("a period, an outsider", PERIOD_C, 404, who="stranger", leaves={}),
    delete("a period", PERIOD_C, again=404),
]
CASES += PERIOD_CASES
PATTERNS = ROOT + "/blast-patterns/{pattern_id}"
CASES += [
    Case("patterns", f"{API}/{{shared}}/blast-patterns"),
    Case("patterns, an outsider", f"{API}/{{shared}}/blast-patterns", who="stranger", expect=404),
    Case("a pattern with its holes", PATTERNS),
    Case("a pattern in German", PATTERNS + "?locale=de"),
    Case("a pattern in a regional language", PATTERNS + "?locale=es-MX", by="python"),
    Case("no pattern", f"{ROOT}/blast-patterns/{UNKNOWN}", expect=404, by="python"),
    Case("stake list", PATTERNS + "/stake-list.csv"),
    Case("materials", MATERIALS),
    Case("materials, an outsider", MATERIALS, who="stranger", expect=404),
    Case("a drive", f"{UNUSED}/drive"),
    Case("a drive of a period", f"{UNUSED}/drive?period_id={ID.format(10)}"),
    Case("a bench has no drive findings", f"{UNIT_PATH}/drive", check=lambda body: body["findings"] == []),
]

# ── Mine plan ────────────────────────────────────────────────────────────────

_PLAN = f"{API}/{{shared}}/plan"
CASES += [
    Case("plan, the latest period", _PLAN, check=lambda body: len(body["periods"]) == 3),
    Case("plan of one period", _PLAN + f"?period_id={ID.format(10)}", check=lambda body: body["reconciliation"]),
    Case("plan of a period that is not there", _PLAN + f"?period_id={ID.format(99)}", expect=404, by="python"),
    Case("plan, someone else's", f"{API}/{{foreign}}/plan", expect=404),
]
EMPTY.append(Case("plan without periods", _PLAN, check=lambda body: body["period_id"] is None))

ASKED = f"{ROOT}/blast-patterns/{SHOWN_PATTERN}"
PROJECT_PATTERNS = ROOT + "/projects/{shared}/blast-patterns"
OF_UNIT = f"{ROOT}/units/{ID.format(2)}/materials"
CASES += [
    Case("materials of a unit", OF_UNIT, check=lambda body: body["items"][0]["area_m2"] == 75.0),
    Case("materials, a unit without", f"{ROOT}/units/{ID.format(1)}/materials"),
    Case("materials of no unit", f"{ROOT}/units/{UNKNOWN}/materials", expect=404),
    Case("materials, an outsider", OF_UNIT, who="stranger", expect=404),
    Case("patterns", PROJECT_PATTERNS),
    Case("patterns, an outsider", PROJECT_PATTERNS, who="stranger", expect=404),
    Case("a pattern", ASKED, check=lambda body: len(body["findings"]) == 2),
    Case("a pattern, in German", ASKED + "?locale=de"),
    Case("no pattern", f"{ROOT}/blast-patterns/{UNKNOWN}", expect=404, by="python"),
    Case("a pattern, an outsider", ASKED, who="stranger", expect=404),
]
