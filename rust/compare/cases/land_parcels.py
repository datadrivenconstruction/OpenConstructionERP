"""Land parcels: parties, rights and the tolerances of a project."""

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
        (("Weiß", "shared"), ("Anna", "shared"), ("anna", "shared"), ("Žofie", "shared"), ("Other", "foreign"))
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
        await world.add(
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
    for place, area, gap in (("shared", "2.500", "0.100"), ("company", "100.000", "0.000")):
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
        await world.add(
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
    Case("parties of a foreign project", of("parties", project="foreign"), who="stranger", expect=404),
    Case("parties, a role that is none", of("parties"), who="nobody", expect=403),
    Case("parties, no sign-in", of("parties"), who=None, expect=401),
    Case("rights", of("rights"), check=listed(4, 4)),
    Case("rights, a page", of("rights", "?limit=1&offset=2"), check=listed(1, 4)),
    Case("rights, a bad offset", of("rights", "?offset=-1"), expect=422, by="python"),
    Case("rights of a foreign project", of("rights", project="foreign"), who="stranger", expect=404),
    Case("rights, a role that is none", of("rights"), who="nobody", expect=403),
    Case("settings", of("settings")),
    Case("settings, round numbers", of("settings", project="company"), who="lead"),
    Case("settings, never saved", of("settings", project="own"), who="lead"),
    Case("settings of a foreign project", of("settings", project="foreign"), who="stranger", expect=404),
    Case("settings, a role that is none", of("settings"), who="nobody", expect=403),
]
CASES += [
    Case("zones", of("work-zones"), check=listed(5, 5)),
    Case("zones, a page", of("work-zones", "?limit=2&offset=1"), check=listed(2, 5)),
    Case("zones behind the last", of("work-zones", "?offset=20"), check=listed(0, 5)),
    Case("zones, too many", of("work-zones", "?limit=5001"), expect=422, by="python"),
    Case("zones of a project without any", of("work-zones", project="own"), who="lead", check=listed(0, 0)),
    Case("zones of a foreign project", of("work-zones", project="foreign"), who="stranger", expect=404),
    Case("zones, no sign-in", of("work-zones"), who=None, expect=401),
]
EMPTY = [Case(f"no {path}", of(path), check=listed(0, 0)) for path in ("parties", "rights")]
