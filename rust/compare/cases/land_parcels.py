"""Land parcels: parties, rights, the tolerances of a project and removals."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, Reader, World

ROOT = "/api/v1/land-parcels/projects/"
PARCEL, PARTY = "oe_land_parcel", "oe_land_party"
RIGHT, SETTINGS = "oe_land_right", "oe_land_parcel_settings"
ZONE, POINT = "oe_land_work_zone", "oe_land_parcel_point"
EDIT = "oe_survey_edit"
BILL, LINE = "oe_boq_boq", "oe_boq_position"
TABLES = [POINT, RIGHT, PARTY, PARCEL, SETTINGS, ZONE, EDIT, LINE]
MADE = "7c5e0000-0000-4000-800c-0000000000{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
PARTIES = [MADE.format(at) for at in range(5)]


async def seed(world: World) -> None:
    for at, (name, place) in enumerate(
        (
            ("Weiß", "shared"),
            ("Anna", "shared"),
            ("anna", "shared"),
            ("Žofie", "shared"),
            ("Other", "foreign"),
        )
    ):
        await world.add(
            PARTY,
            id=PARTIES[at],
            project_id=world.projects[place],
            name=name,
            kind="person",
            reference="R-1" if at else "",
            note="ü" if at % 2 else "",
        )
    for at, place in enumerate(("shared", "foreign")):
        await world.add(
            PARCEL,
            id=MADE.format(20 + at),
            project_id=world.projects[place],
            parcel_ref=f"12/{at}",
            name="",
            ring_closed=True,
            status="needed",
            currency="",
            note="",
        )
    # A right without a party, one of a party and one of a party of another project.
    for at, party in enumerate((0, None, 4, 1)):
        world.objects[f"lp_right{at}"] = await world.add(
            RIGHT,
            project_id=world.projects["shared"],
            parcel_id=MADE.format(20),
            party_id=None if party is None else PARTIES[party],
            kind="ownership",
            share="1/2" if at == 0 else "",
            description="Wegerecht" if at % 2 else "",
            registry_ref="",
            valid_from=date(2026, 1, 2) if at % 2 else None,
            valid_to=None,
            created_at=START + timedelta(minutes=at),
        )
    for place, area, gap in (
        ("shared", "2.500", "0.100"),
        ("company", "100.000", "0.000"),
    ):
        await world.add(
            SETTINGS,
            project_id=world.projects[place],
            area_tolerance_pct=Decimal(area),
            gap_tolerance_m=Decimal(gap),
        )
    await zones(world)
    await plots(world)


#: Closed, open, closed only within the tolerance, empty, one point.
RINGS = (
    [[0, 0], [10, 0], [10, 10], [0, 0]],
    [[0, 0], [10.5, 0], [10, 10.25]],
    [[0, 0], [1, 0], [1, 1], [0.0009, -0.0009]],
    [],
    [[5.5, 6.5]],
)


async def zones(world: World) -> None:
    for at, ring in enumerate(RINGS):
        world.objects[f"lp_zone{at}"] = await world.add(
            ZONE,
            project_id=world.projects["shared"],
            name=f"Zone {at} ü",
            ring=json.dumps(ring),
            epsg=None if at % 2 else 25832,
            source_filename="" if at % 2 else "lot.geojson",
            created_at=datetime(2026, 5, 6, 7, 8, at, tzinfo=UTC),
        )


def square(x: float, y: float = 0.0, size: float = 10.0) -> list[tuple[float, float]]:
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]


#: Number, reference, status, legal area, ring: one that overlaps the first, one a sliver away, one
#: that crosses itself, one replaced by a split, and one that meets the tolerance of its country.
PLOTS = (
    (22, "77:01:0001001:12", "negotiating", "90.0000", square(5)),
    (23, "77:01:0001001:13", "acquired", "99.5000", square(15.05)),
    (24, "Weg 4", "expropriation", None, [(30, 0), (40, 10), (40, 0), (30, 10)]),
    (25, "12/0-old", "needed", "400.0000", square(0, 0, 20)),
    (26, "77:01:0001001:14", "needed", "600.0000", square(100, 100, 24.5)),
)


async def corners(world: World, parcel: int, ring: list[tuple[float, float]]) -> None:
    for at, (e, n) in enumerate(ring):
        await world.add(
            POINT,
            parcel_id=MADE.format(parcel),
            seq=at + 1,
            label="" if at == 3 else f"P{parcel}-{at + 1}",
            e=Decimal(str(e)),
            n=Decimal(str(n)),
            mark=("monument", "pin", "", "unmarked")[at],
            accuracy_m=None if at == 1 else Decimal("0.2500"),
            corner_status="found" if at == 0 else "",
            accuracy_class="ru_rosreestr_p0393_settlement" if at in (0, 1) else "",
        )


async def plots(world: World) -> None:
    await corners(world, 20, square(0))
    for number, reference, status, legal, ring in PLOTS:
        await world.add(
            PARCEL,
            id=MADE.format(number),
            project_id=world.projects["shared"],
            parcel_ref=reference,
            name=f"Flurstück {number}",
            status=status,
            legal_area=None if legal is None else Decimal(legal),
            computed_area=None
            if number == 24
            else Decimal("600.2500" if number == 26 else "100.0000"),
            ring_closed=True,
            epsg=25832,
            acquisition_cost=Decimal("1500.50") if number in (22, 23) else None,
            currency="EUR",
            acquired_on=date(2026, 3, 4) if status == "acquired" else None,
            note="",
            source="geojson" if number == 22 else "manual",
            source_filename="lot.geojson" if number == 22 else "",
            boq_position_id=MADE.format(90) if number == 23 else None,
            sent_at=START if number == 23 else None,
            parent_ids=json.dumps([MADE.format(25)]) if number == 22 else None,
            superseded=number == 25,
        )
        await corners(world, number, ring)


#: The company works in Russia and Kazakhstan while these cases run, which brings a number format,
#: a tolerance formula and a corner class.
PROFILE = {"market_profile": {"primary": {"country": "RU"}, "extra_markets": ["KZ"]}}
STORED: dict[str, str | None] = {}
USERS, CRS = "oe_users_user", "oe_survey_project_crs"
#: The projects the general cases write into, and one without a reference system.
CRS_PROJECTS = ("shared", "own", "company", "foreign", "archived")
NO_CRS = "7c5e0000-0000-4000-800c-0000000000ff"


async def bills(world: World) -> None:
    """Two bills of the shared project, one of them locked, and one of another project."""
    for name, place, locked in (
        ("bill", "shared", False),
        ("locked", "shared", True),
        ("far", "foreign", False),
    ):
        world.objects[f"lp_{name}"] = await world.add(
            BILL,
            project_id=world.projects[place],
            name=f"Land {name}",
            description="",
            status="draft",
            is_locked=locked,
            metadata="{}",
        )
    for at, (quantity, source, metadata) in enumerate(
        (
            ("4", "manual", '{"note": "Ü"}'),
            ("0", "land_parcels", "{}"),
            ("", "manual", "{}"),
        )
    ):
        world.objects[f"lp_line{at}"] = await world.add(
            LINE,
            boq_id=world.objects["lp_bill"],
            ordinal=f"01.{at}",
            description=f"Land {at}",
            unit="m2",
            quantity=quantity,
            unit_rate="0",
            total="0",
            source=source,
            validation_status="pending",
            sort_order=3 + at,
            classification="{}",
            metadata=metadata,
        )


async def arrive(world: World) -> None:
    await bills(world)
    for project in CRS_PROJECTS:
        await world.fill(CRS, project_id=world.projects[project], horizontal_epsg=25832)
    row = await world.db.fetchrow(
        "SELECT * FROM oe_projects_project WHERE id = $1", world.projects["shared"]
    )
    await world.add(
        "oe_projects_project",
        **dict(row or {}) | {"id": NO_CRS, "name": "no reference system"},
    )
    admin = world.people["admin"]
    STORED[admin] = await world.db.fetchval(
        f"SELECT metadata::text FROM {USERS} WHERE id = $1", admin
    )
    await world.db.execute(
        f"UPDATE {USERS} SET metadata = $2::text::json WHERE id = $1",
        admin,
        json.dumps(PROFILE),
    )


async def leave(world: World) -> None:
    made = [world.objects[f"lp_{name}"] for name in ("bill", "locked", "far")]
    await world.db.execute(f"DELETE FROM {LINE} WHERE boq_id = ANY($1)", made)
    await world.db.execute(f"DELETE FROM {BILL} WHERE id = ANY($1)", made)
    ids = [world.projects[project] for project in CRS_PROJECTS]
    await world.db.execute(f"DELETE FROM {CRS} WHERE project_id = ANY($1)", ids)
    await world.db.execute("DELETE FROM oe_projects_project WHERE id = $1", NO_CRS)
    for admin, metadata in STORED.items():
        await world.db.execute(
            f"UPDATE {USERS} SET metadata = $2::text::json WHERE id = $1",
            admin,
            metadata or "{}",
        )


def listed(count: int, total: int):
    return lambda body: len(body["items"]) == count and body["total"] == total


def of(path: str, extra: str = "", project: str = "shared") -> str:
    return f"{ROOT}{{{project}}}/{path}{extra}"


CASES = [
    Case("parties", of("parties"), check=listed(4, 4)),
    Case("parties, a page", of("parties", "?limit=2&offset=1"), check=listed(2, 4)),
    Case("parties behind the last", of("parties", "?offset=9"), check=listed(0, 4)),
    Case("parties, too many", of("parties", "?limit=5001"), expect=422, by="python"),
    Case(
        "parties of a foreign project",
        of("parties", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("parties, a role that is none", of("parties"), who="nobody", expect=403),
    Case("parties, no sign-in", of("parties"), who=None, expect=401),
    Case("rights", of("rights"), check=listed(4, 4)),
    Case("rights, a page", of("rights", "?limit=1&offset=2"), check=listed(1, 4)),
    Case("rights, a bad offset", of("rights", "?offset=-1"), expect=422, by="python"),
    Case(
        "rights of a foreign project",
        of("rights", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("rights, a role that is none", of("rights"), who="nobody", expect=403),
    Case("settings", of("settings")),
    Case("settings, round numbers", of("settings", project="company"), who="lead"),
    Case("settings, never saved", of("settings", project="own"), who="lead"),
    Case(
        "settings of a foreign project",
        of("settings", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("settings, a role that is none", of("settings"), who="nobody", expect=403),
]
CASES += [
    Case("zones", of("work-zones"), check=listed(5, 5)),
    Case("zones, a page", of("work-zones", "?limit=2&offset=1"), check=listed(2, 5)),
    Case("zones behind the last", of("work-zones", "?offset=20"), check=listed(0, 5)),
    Case("zones, too many", of("work-zones", "?limit=5001"), expect=422, by="python"),
    Case(
        "zones of a project without any",
        of("work-zones", project="own"),
        who="lead",
        check=listed(0, 0),
    ),
    Case(
        "zones of a foreign project",
        of("work-zones", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("zones, no sign-in", of("work-zones"), who=None, expect=401),
]
EMPTY = [
    Case(f"no {path}", of(path), check=listed(0, 0)) for path in ("parties", "rights")
]

AUDIT, ACTIVITY = "oe_core_audit_log", "oe_activity_log"
SETTINGS_OF = of("settings")
NEW_PARTY = {"name": " Gemeinde ", "kind": "public", "reference": "R-9"}
TOLERANCE = {"area_tolerance_pct": "2.0004", "gap_tolerance_m": 0.25}


def logged(change: str | None = None, **more: int) -> dict[str, int]:
    found = {f"INSERT {AUDIT}": 1, f"INSERT {ACTIVITY}": 1}
    if change:
        found[change] = 1
    return found


def write(
    method: str, name: str, path: str, body: object = None, expect: int = 200, **how
) -> Case:
    how = {"who": "ann", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(
    method: str, name: str, path: str, body: object, expect: int, **how
) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


def party(at: int) -> str:
    return f"/api/v1/land-parcels/parties/{PARTIES[at]}"


RIGHT_PATH = "/api/v1/land-parcels/rights/{lp_right0}"
NOBODY = "00000000-0000-4000-8000-000000000000"
ADDED = logged(f"INSERT {PARTY}")

CASES += [
    write("POST", "new party", of("parties"), NEW_PARTY, 201, leaves=ADDED),
    write(
        "POST", "new bare party", of("parties"), {"name": "Ölmühle"}, 201, leaves=ADDED
    ),
    write(
        "POST",
        "new party twice",
        of("parties"),
        NEW_PARTY,
        201,
        again=201,
        leaves={f"INSERT {PARTY}": 2, f"INSERT {AUDIT}": 2, f"INSERT {ACTIVITY}": 2},
    ),
    write(
        "POST",
        "new parties at once",
        of("parties"),
        NEW_PARTY,
        201,
        together=3,
        leaves={f"INSERT {PARTY}": 3, f"INSERT {AUDIT}": 3, f"INSERT {ACTIVITY}": 3},
    ),
    refused("POST", "new party without a name", of("parties"), {"kind": "person"}, 422),
    refused(
        "POST",
        "new party of no kind",
        of("parties"),
        {"name": "x", "kind": "trust"},
        422,
    ),
    refused("POST", "new party as viewer", of("parties"), NEW_PARTY, 403, who="viewer"),
    refused(
        "POST",
        "new party from outside",
        of("parties", project="foreign"),
        NEW_PARTY,
        404,
        who="stranger",
        by="rust",
    ),
    write(
        "PATCH",
        "change a party",
        party(1),
        {"name": "Berta", "note": "ß"},
        leaves=logged(f"UPDATE {PARTY}"),
    ),
    write(
        "PATCH", "a party left as it is", party(0), {"name": "Weiß"}, leaves=logged()
    ),
    refused("PATCH", "change a party without a name", party(1), {"note": "x"}, 422),
    refused(
        "PATCH", "change a party as viewer", party(1), {"name": "x"}, 403, who="viewer"
    ),
    refused("PATCH", "change a party of another project", party(4), {"name": "x"}, 404),
    refused(
        "PATCH",
        "change a party from outside",
        party(1),
        {"name": "x"},
        404,
        who="stranger",
    ),
    refused(
        "PATCH",
        "change no party",
        "/api/v1/land-parcels/parties/" + NOBODY,
        {"name": "x"},
        404,
    ),
    write(
        "DELETE",
        "delete a party with a right",
        party(0),
        expect=204,
        again=404,
        leaves=logged(f"DELETE {PARTY}") | {f"UPDATE {RIGHT}": 1},
    ),
    write(
        "DELETE",
        "delete a party without a right",
        party(2),
        expect=204,
        leaves=logged(f"DELETE {PARTY}"),
    ),
    refused("DELETE", "delete a party as viewer", party(2), None, 403, who="viewer"),
    refused("DELETE", "delete a party of another project", party(4), None, 404),
    write(
        "DELETE",
        "delete a right",
        RIGHT_PATH,
        expect=204,
        again=404,
        leaves=logged(f"DELETE {RIGHT}"),
    ),
    refused("DELETE", "delete a right as viewer", RIGHT_PATH, None, 403, who="viewer"),
    refused(
        "DELETE", "delete a right from outside", RIGHT_PATH, None, 404, who="stranger"
    ),
    refused(
        "DELETE", "delete no right", "/api/v1/land-parcels/rights/" + NOBODY, None, 404
    ),
    write(
        "PUT",
        "change the tolerances",
        SETTINGS_OF,
        TOLERANCE,
        leaves=logged(f"UPDATE {SETTINGS}"),
    ),
    write(
        "PUT",
        "the same tolerances",
        SETTINGS_OF,
        {"area_tolerance_pct": 2.5, "gap_tolerance_m": "0.1000"},
        leaves=logged(),
    ),
    write(
        "PUT",
        "first tolerances",
        of("settings", project="own"),
        {"area_tolerance_pct": 0, "gap_tolerance_m": 10},
        who="lead",
        leaves=logged(f"INSERT {SETTINGS}"),
    ),
    write(
        "PUT",
        "tolerances at once",
        SETTINGS_OF,
        TOLERANCE,
        alone=(200, 200, 200),
        leaves={f"UPDATE {SETTINGS}": 1, f"INSERT {AUDIT}": 3, f"INSERT {ACTIVITY}": 3},
    ),
    refused(
        "PUT",
        "too wide a gap",
        SETTINGS_OF,
        {"area_tolerance_pct": 1, "gap_tolerance_m": 11},
        422,
    ),
    refused("PUT", "half the tolerances", SETTINGS_OF, {"area_tolerance_pct": 1}, 422),
    refused("PUT", "tolerances as viewer", SETTINGS_OF, TOLERANCE, 403, who="viewer"),
    refused(
        "PUT",
        "tolerances from outside",
        of("settings", project="foreign"),
        TOLERANCE,
        404,
        who="stranger",
        by="rust",
    ),
]

PARCEL_PATH = "/api/v1/land-parcels/parcels/" + MADE.format(20)
THEIRS = "/api/v1/land-parcels/parcels/" + MADE.format(21)
ZONE_PATH = "/api/v1/land-parcels/work-zones/{lp_zone0}"
ADD = PARCEL_PATH + "/rights"
LEASE = {
    "party_id": PARTIES[1],
    "kind": "lease",
    "share": "1/3",
    "description": "Pacht ü",
    "registry_ref": "GB-7",
    "valid_from": "2026-02-01",
    "valid_to": "2026-02-01",
}
RIGHT_ADDED = logged(f"INSERT {RIGHT}")

CASES += [
    write("POST", "new right", ADD, LEASE, 201, leaves=RIGHT_ADDED),
    write("POST", "new bare right", ADD, {}, 201, leaves=RIGHT_ADDED),
    refused(
        "POST",
        "new right of a party of another project",
        ADD,
        {"party_id": PARTIES[4]},
        422,
    ),
    refused("POST", "new right of no party", ADD, {"party_id": NOBODY}, 404),
    refused(
        "POST",
        "new right that ends early",
        ADD,
        {"valid_from": "2026-02-02", "valid_to": "2026-02-01"},
        422,
    ),
    refused("POST", "new right of no kind", ADD, {"kind": "loan"}, 422),
    refused("POST", "new right, share too long", ADD, {"share": "x" * 21}, 422),
    refused("POST", "new right, no date", ADD, {"valid_from": "2026-02-30"}, 422),
    refused("POST", "new right as viewer", ADD, LEASE, 403, who="viewer"),
    refused("POST", "new right from outside", ADD, LEASE, 404, who="stranger"),
    refused(
        "POST",
        "new right on no parcel",
        f"/api/v1/land-parcels/parcels/{NOBODY}/rights",
        {},
        404,
    ),
    write(
        "DELETE",
        "delete a parcel with its rights",
        PARCEL_PATH,
        expect=204,
        again=404,
        leaves=logged(f"DELETE {PARCEL}")
        | {f"DELETE {RIGHT}": 4, f"DELETE {POINT}": 4},
    ),
    refused(
        "DELETE", "delete a parcel as viewer", PARCEL_PATH, None, 403, who="viewer"
    ),
    refused("DELETE", "delete a parcel of another project", THEIRS, None, 404),
    refused(
        "DELETE", "delete a parcel from outside", PARCEL_PATH, None, 404, who="stranger"
    ),
    refused(
        "DELETE",
        "delete no parcel",
        "/api/v1/land-parcels/parcels/" + NOBODY,
        None,
        404,
    ),
    write(
        "DELETE",
        "delete a zone",
        ZONE_PATH,
        expect=204,
        again=404,
        leaves=logged(f"DELETE {ZONE}"),
    ),
    refused("DELETE", "delete a zone as viewer", ZONE_PATH, None, 403, who="viewer"),
    refused(
        "DELETE", "delete a zone from outside", ZONE_PATH, None, 404, who="stranger"
    ),
    refused(
        "DELETE",
        "delete no zone",
        "/api/v1/land-parcels/work-zones/" + NOBODY,
        None,
        404,
    ),
]


PARCELS = "/api/v1/land-parcels/parcels/"


def plot(number: int, extra: str = "") -> str:
    return PARCELS + MADE.format(number) + extra


def found(*rules: str):
    return lambda body: {f["rule_id"] for f in body["findings"]} >= set(rules)


EVERY = ("PAR-001", "PAR-002", "PAR-003", "PAR-004", "PAR-005", "PAR-006")
VALIDATE = of("validate")

CASES += [
    Case("the profile", of("profile"), check=lambda body: body["country"] == "RU"),
    Case(
        "the profile of a project without parcels",
        of("profile", project="own"),
        who="lead",
    ),
    Case(
        "the profile of a foreign project",
        of("profile", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("the profile, a role that is none", of("profile"), who="nobody", expect=403),
    Case("the profile, no sign-in", of("profile"), who=None, expect=401),
    Case("parcels", of("parcels"), check=listed(5, 5)),
    Case(
        "parcels and the replaced ones",
        of("parcels", "?include_superseded=true"),
        check=listed(6, 6),
    ),
    Case("parcels, a page", of("parcels", "?limit=2&offset=1"), check=listed(2, 5)),
    Case("parcels behind the last", of("parcels", "?offset=30"), check=listed(0, 5)),
    Case(
        "parcels, findings in German", of("parcels", "?locale=de"), check=listed(5, 5)
    ),
    Case("parcels, too many", of("parcels", "?limit=5001"), expect=422, by="python"),
    Case(
        "parcels of a project without any",
        of("parcels", project="own"),
        who="lead",
        check=listed(0, 0),
    ),
    Case(
        "parcels of a foreign project",
        of("parcels", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("parcels, a role that is none", of("parcels"), who="nobody", expect=403),
    Case(
        "the summary",
        of("summary"),
        check=lambda body: body["parcels"] == 6 and body["blocking_works"] > 0,
    ),
    Case(
        "the summary of a project without parcels",
        of("summary", project="own"),
        who="lead",
    ),
    Case(
        "the summary of a foreign project",
        of("summary", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("the summary, a role that is none", of("summary"), who="nobody", expect=403),
    write("POST", "the checks", VALIDATE, None, check=found(*EVERY, "SRV-101")),
    write(
        "POST",
        "the checks in German",
        VALIDATE + "?locale=de",
        None,
        check=found(*EVERY),
    ),
    write("POST", "the checks as viewer", VALIDATE, None, who="viewer"),
    write(
        "POST",
        "the checks of no parcels",
        of("validate", project="own"),
        None,
        who="lead",
    ),
    refused(
        "POST",
        "the checks from outside",
        of("validate", project="foreign"),
        None,
        404,
        who="stranger",
        by="rust",
    ),
    refused(
        "POST", "the checks, a role that is none", VALIDATE, None, 403, who="nobody"
    ),
    Case(
        "a parcel with findings", plot(22), check=found("PAR-001", "PAR-003", "PAR-004")
    ),
    Case("a parcel in German", plot(22, "?locale=de"), check=found("PAR-004")),
    Case("an acquired parcel", plot(23), check=found("PAR-005")),
    Case("a ring that crosses itself", plot(24), check=found("PAR-002", "PAR-006")),
    Case(
        "a replaced parcel",
        plot(25),
        check=lambda body: body["superseded"] and not body["findings"],
    ),
    Case(
        "a parcel with rights",
        plot(20),
        check=lambda body: body["rights_count"] == 4 and len(body["points"]) == 4,
    ),
    Case("a parcel within its tolerance", plot(26)),
    Case(
        "a parcel of another project", plot(21), who="stranger", expect=404, by="python"
    ),
    Case("no parcel", PARCELS + NOBODY, expect=404, by="python"),
    Case("a parcel, a role that is none", plot(20), who="nobody", expect=403),
    Case("a parcel, no sign-in", plot(20), who=None, expect=401),
]
EMPTY += [
    Case("no parcels", of("parcels"), check=listed(0, 0)),
    Case("no summary", of("summary")),
]


NEW_PLOTS = of("parcels")


def drawn(x: float, y: float, **point: object) -> list[dict]:
    return [{"e": e, "n": n} | point for e, n in square(x, y)]


NEW_PLOT = {
    "parcel_ref": " 77:01:0001001:40 ",
    "name": "Flurstück neu",
    "legal_area": "99.5",
    "status": "acquired",
    "acquisition_cost": "1500.5",
    "acquired_on": "2026-04-05",
    "note": "ü",
    "points": drawn(
        200.00005,
        300,
        mark="pin",
        accuracy_m=0.25,
        accuracy_class="ru_rosreestr_p0393_settlement",
    )
    + [{"e": 200.00005, "n": 300}],
}
MADE_PLOT = logged(f"INSERT {PARCEL}") | {f"INSERT {POINT}": 4, f"UPDATE {PARCEL}": 1}
BARE_PLOT = {
    "parcel_ref": "line",
    "points": [{"e": 0, "n": 0, "label": " A "}, {"e": 5, "n": 0}],
}
OVERLAPPING = {"parcel_ref": "x", "points": drawn(2, 2)}
RENAMED = {"name": " Neu ", "legal_area": 120, "acquisition_cost": "7.5"}
CLEARED = {"clear": ["legal_area", "acquired_on"]}
REDRAW = {"points": drawn(1, 1, corner_status="set")}
CHANGED = logged(f"UPDATE {PARCEL}")
REDRAWN = logged(f"UPDATE {PARCEL}") | {f"DELETE {POINT}": 4, f"INSERT {POINT}": 4}


def line(points: int) -> dict[str, int]:
    return logged(f"INSERT {PARCEL}") | {
        f"INSERT {POINT}": points,
        f"UPDATE {PARCEL}": 1,
    }


CASES += [
    write("POST", "new parcel", NEW_PLOTS, NEW_PLOT, 201, leaves=MADE_PLOT),
    write(
        "POST", "new parcel without a ring", NEW_PLOTS, BARE_PLOT, 201, leaves=line(2)
    ),
    write(
        "POST", "new parcel that overlaps", NEW_PLOTS, OVERLAPPING, 201, leaves=line(4)
    ),
    refused("POST", "new parcel without a reference", NEW_PLOTS, {"name": "x"}, 422),
    refused(
        "POST",
        "new parcel of a negative area",
        NEW_PLOTS,
        {"parcel_ref": "x", "legal_area": -1},
        422,
    ),
    refused(
        "POST",
        "new parcel, a point without north",
        NEW_PLOTS,
        {"parcel_ref": "x", "points": [{"e": 1}]},
        422,
    ),
    refused("POST", "new parcel as viewer", NEW_PLOTS, NEW_PLOT, 403, who="viewer"),
    refused(
        "POST",
        "new parcel from outside",
        of("parcels", project="foreign"),
        NEW_PLOT,
        404,
        who="stranger",
        by="rust",
    ),
    refused(
        "POST",
        "new parcel without a CRS",
        f"{ROOT}{NO_CRS}/parcels",
        NEW_PLOT,
        409,
        who="admin",
    ),
    write("PATCH", "change a parcel", plot(22), RENAMED, leaves=CHANGED),
    write(
        "PATCH",
        "a parcel becomes acquired",
        plot(22),
        {"status": "acquired", "note": None},
        leaves=CHANGED,
    ),
    write("PATCH", "clear the fields of a parcel", plot(23), CLEARED, leaves=CHANGED),
    write(
        "PATCH",
        "a parcel left as it is",
        plot(23),
        {"parcel_ref": "77:01:0001001:13"},
        leaves=logged(),
    ),
    refused("PATCH", "change a parcel to no status", plot(22), {"status": "sold"}, 422),
    refused(
        "PATCH", "change a parcel as viewer", plot(22), {"name": "x"}, 403, who="viewer"
    ),
    refused(
        "PATCH",
        "change a parcel of another project",
        plot(21),
        {"name": "x"},
        404,
        who="stranger",
    ),
    refused("PATCH", "change no parcel", PARCELS + NOBODY, {"name": "x"}, 404),
    write("PUT", "new corners", plot(20, "/points"), REDRAW, leaves=REDRAWN),
    write(
        "PUT",
        "no corners",
        plot(20, "/points"),
        {"points": []},
        leaves=logged() | {f"DELETE {POINT}": 4},
    ),
    refused("PUT", "corners without a list", plot(20, "/points"), {}, 422),
    refused(
        "PUT",
        "corners as viewer",
        plot(20, "/points"),
        {"points": []},
        403,
        who="viewer",
    ),
    refused(
        "PUT",
        "corners of another project",
        plot(21, "/points"),
        {"points": []},
        404,
        who="stranger",
    ),
]


def zone(at: int, extra: str = "") -> str:
    return f"/api/v1/land-parcels/work-zones/{{lp_zone{at}}}{extra}"


NEW_ZONES = of("work-zones")
HAUL = {
    "name": " Baustraße ",
    "ring": [[-5, 2], [17, 2], [17, 4.00005], [-5, 4], [-5, 2]],
}
FLAT = {"name": "z", "ring": [[0, 0], [1, 0], [0, 0]]}
ZONE_LOGGED = {f"INSERT {AUDIT}": 2, f"INSERT {ACTIVITY}": 2, f"INSERT {EDIT}": 1}
MADE_ZONE = {f"INSERT {ZONE}": 1} | ZONE_LOGGED
MOVED_ZONE = {f"UPDATE {ZONE}": 1} | ZONE_LOGGED

CASES += [
    Case("a zone over parcels", zone(0)),
    Case("a zone that is open", zone(1, "?locale=de")),
    Case("a zone without corners", zone(3)),
    Case("a zone of one corner", zone(4)),
    Case("a zone of another project", zone(0), who="stranger", expect=404, by="python"),
    Case(
        "no zone", "/api/v1/land-parcels/work-zones/" + NOBODY, expect=404, by="python"
    ),
    write("POST", "new zone", NEW_ZONES, HAUL, 201, leaves=MADE_ZONE),
    refused("POST", "new zone of two corners", NEW_ZONES, FLAT, 422),
    refused("POST", "new zone without a name", NEW_ZONES, {"ring": HAUL["ring"]}, 422),
    refused("POST", "new zone as viewer", NEW_ZONES, HAUL, 403, who="viewer"),
    refused(
        "POST",
        "new zone from outside",
        of("work-zones", project="foreign"),
        HAUL,
        404,
        who="stranger",
        by="rust",
    ),
    refused(
        "POST",
        "new zone without a CRS",
        f"{ROOT}{NO_CRS}/work-zones",
        HAUL,
        409,
        who="admin",
    ),
    write("PUT", "move a zone", zone(0), HAUL, leaves=MOVED_ZONE),
    write(
        "PUT",
        "move a zone from its revision",
        zone(0, "?base_rev=0"),
        HAUL,
        leaves=MOVED_ZONE,
    ),
    refused(
        "PUT", "move a zone from a stale revision", zone(0, "?base_rev=3"), HAUL, 409
    ),
    refused("PUT", "move a zone to two corners", zone(0), FLAT, 422),
    refused("PUT", "move a zone as viewer", zone(0), HAUL, 403, who="viewer"),
    refused(
        "PUT", "move a zone of another project", zone(0), HAUL, 404, who="stranger"
    ),
    Case("plan grid", of("plan-grid")),
    Case(
        "plan grid of another project",
        of("plan-grid", project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("boundary points", of("boundary-points")),
    Case(
        "boundary points of another project",
        of("boundary-points", project="foreign"),
        who="stranger",
        expect=404,
    ),
]
EMPTY += [
    Case("no plan", of("plan-grid")),
    Case("no boundary points", of("boundary-points"), check=listed(0, 0)),
]

CORNER = logged(f"UPDATE {POINT}")
MEASURED = {"corner_status": "set", "accuracy_m": 0.12345, "mark": "monument"}
CLASSED = {"accuracy_class": "ru_rosreestr_p0393_settlement", "clear_accuracy": True}
HOUSE = {
    "footprint": [[2, 2], [8, 2], [8, 8], [2, 8]],
    "setback_m": 3,
    "name": "Haus ü",
}
OVER = {"footprint": [[-1, 2], [8, 2], [8, 8], [-1, 8], [-1, 2]], "setback_m": 1.5}
AWAY = {"footprint": [[40, 40], [48, 40], [48, 48]], "setback_m": 3}

CASES += [
    Case("corners", plot(20, "/corners")),
    Case("corners in German", plot(22, "/corners?locale=de")),
    Case(
        "corners of a bare parcel", PARCELS + MADE.format(21) + "/corners", who="admin"
    ),
    Case(
        "corners of another project",
        plot(21, "/corners"),
        who="stranger",
        expect=404,
        by="python",
    ),
    write("PATCH", "measure a corner", plot(20, "/corners/2"), MEASURED, leaves=CORNER),
    write("PATCH", "class a corner", plot(20, "/corners/3"), CLASSED, leaves=CORNER),
    write(
        "PATCH", "a corner left as it is", plot(20, "/corners/1"), {}, leaves=logged()
    ),
    refused(
        "PATCH",
        "a corner of no class",
        plot(20, "/corners/1"),
        {"accuracy_class": "nope"},
        422,
    ),
    refused(
        "PATCH",
        "a corner status unknown",
        plot(20, "/corners/1"),
        {"corner_status": "lost"},
        422,
    ),
    refused("PATCH", "no corner", plot(20, "/corners/9"), {"mark": "pin"}, 404),
    refused(
        "PATCH",
        "a corner as viewer",
        plot(20, "/corners/1"),
        {"mark": "pin"},
        403,
        who="viewer",
    ),
    refused(
        "PATCH",
        "a corner of another project",
        plot(21, "/corners/1"),
        {},
        404,
        who="stranger",
    ),
    write("POST", "a house with room", plot(20, "/setback"), HOUSE, leaves={}),
    write(
        "POST", "a house over the edge", plot(20, "/setback?locale=de"), OVER, leaves={}
    ),
    write("POST", "a house beside the parcel", plot(20, "/setback"), AWAY, leaves={}),
    refused(
        "POST",
        "a setback of nothing",
        plot(20, "/setback"),
        HOUSE | {"setback_m": 0},
        422,
    ),
    refused(
        "POST", "a setback without corners", plot(20, "/setback"), {"setback_m": 1}, 422
    ),
    refused(
        "POST",
        "a setback of another project",
        plot(21, "/setback"),
        HOUSE,
        404,
        who="stranger",
    ),
]

SENT_NEW = logged(f"INSERT {LINE}") | {f"UPDATE {PARCEL}": 1}
SENT_ONTO = logged(f"UPDATE {LINE}") | {f"UPDATE {PARCEL}": 1}
SEND = plot(23, "/send-to-boq")
TO_BILL = {"boq_id": "{lp_bill}"}


def into(line: int) -> dict:
    return TO_BILL | {"position_id": f"{{lp_line{line}}}"}


CASES += [
    write(
        "POST",
        "send the cost as a new line",
        SEND,
        TO_BILL,
        leaves=SENT_NEW,
        who="admin",
    ),
    write(
        "POST",
        "send with a text",
        plot(22, "/send-to-boq"),
        TO_BILL | {"description": "Grunderwerb Ü"},
        leaves=SENT_NEW,
        who="admin",
    ),
    write("POST", "send onto a line", SEND, into(0), leaves=SENT_ONTO, who="admin"),
    write(
        "POST",
        "send onto a line without quantity",
        SEND,
        into(1),
        leaves=SENT_ONTO,
        who="admin",
    ),
    write(
        "POST",
        "send onto a line with an empty quantity",
        SEND,
        into(2),
        leaves=SENT_ONTO,
        who="admin",
    ),
    refused(
        "POST",
        "send a parcel without a cost",
        plot(20, "/send-to-boq"),
        TO_BILL,
        422,
        who="admin",
    ),
    refused(
        "POST",
        "send into a locked bill",
        SEND,
        {"boq_id": "{lp_locked}"},
        409,
        who="admin",
    ),
    refused(
        "POST",
        "send into a bill of another project",
        SEND,
        {"boq_id": "{lp_far}"},
        422,
        who="admin",
    ),
    refused(
        "POST", "send into no bill", SEND, {"boq_id": MADE.format(99)}, 422, who="admin"
    ),
    refused(
        "POST",
        "send onto no line",
        SEND,
        TO_BILL | {"position_id": MADE.format(99)},
        422,
        who="admin",
    ),
    refused("POST", "send without a bill", SEND, {}, 422, who="admin"),
    refused(
        "POST",
        "send no parcel",
        PARCELS + NOBODY + "/send-to-boq",
        TO_BILL,
        404,
        who="admin",
    ),
    refused("POST", "send without the right to confirm", SEND, TO_BILL, 403),
    refused("POST", "send as viewer", SEND, TO_BILL, 403, who="viewer"),
    refused("POST", "send from outside", SEND, TO_BILL, 404, who="stranger"),
]
READERS = {
    "POST " + PARCELS + "{parcel_id}/send-to-boq": Reader(("manager", "superuser"))
}
