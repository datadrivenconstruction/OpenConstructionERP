"""Land parcels: parties, rights, the tolerances of a project and removals."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World

ROOT = "/api/v1/land-parcels/projects/"
PARCEL, PARTY = "oe_land_parcel", "oe_land_party"
RIGHT, SETTINGS = "oe_land_right", "oe_land_parcel_settings"
ZONE = "oe_land_work_zone"
TABLES = [RIGHT, PARTY, PARCEL, SETTINGS, ZONE]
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


#: Closed, open, closed only within the tolerance, empty, one point.
RINGS = (
    [[0, 0], [10, 0], [10, 10], [0, 0]],
    [[0, 0], [10.5, 0], [10, 10.25]],
    [[0, 0], [1, 0], [1, 1], [0.00009, -0.00009]],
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
        leaves=logged(f"DELETE {PARCEL}") | {f"DELETE {RIGHT}": 4},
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
