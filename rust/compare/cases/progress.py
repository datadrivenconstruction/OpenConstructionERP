"""Progress: what was recorded, and the plan by project and by zone."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/progress/"
ENTRY, PLAN = "oe_progress_entry", "oe_progress_plan"
BOQ, POSITION = "oe_boq_boq", "oe_boq_position"
TABLES = [ENTRY, PLAN, POSITION, BOQ]
MADE = "7c5e0000-0000-4000-800a-0000000000{:02d}"
ZONE = "7c5e0000-0000-4000-800a-0000000001{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, 1200, tzinfo=UTC)
ENTRIES = [MADE.format(at) for at in range(8)]
PLACE = "7c5e0000-0000-4000-800a-0000000002{:02d}"


async def seed(world: World) -> None:
    for at, where in ((1, "company"), (2, "foreign")):
        await world.add(
            "oe_locations_location", id=PLACE.format(at), project_id=world.projects[where], kind="zone",
            code=f"Z{at}", name=f"Zone {at}", description="",
        )  # fmt: skip
    for at, where, figure in ((1, "company", "12.500"), (2, "company", "33.333")):
        await world.add(
            PLAN, project_id=world.projects[where], location_id=PLACE.format(1), period_label=f"2027-W0{at}",
            planned_pct=Decimal(figure),
        )  # fmt: skip
    for at in range(8):
        await world.add(
            ENTRY,
            id=ENTRIES[at],
            seq=900000 + at,
            project_id=world.projects["shared" if at < 6 else "foreign"],
            period_label=f"2026-W{10 + at % 3}",
            percent_complete=Decimal(("0", "12.5", "100", "33.333", "0.001", "99.999", "50", "1")[at]),
            notes=None if at % 2 else "Decke über EG",
            recorded_by=None if at % 3 else world.people["ann"],
            recorded_at=START - timedelta(hours=at % 4),
            geo_lat=Decimal("49.2071300") if at % 2 else None,
            geo_lon=Decimal("-0.3600000") if at % 2 else None,
            photos=json.dumps(["a/ü.jpg", "b.jpg"] if at % 2 else []),
            metadata=json.dumps({"b": [1, None], "ä": "ß"} if at == 3 else {}),
            location_id=ZONE.format(at % 2) if at in (1, 2, 3, 7) else None,
            activity_id=ZONE.format(9) if at == 2 else None,
            work_package="WP-1" if at == 2 else None,
            quantity_done=(None, Decimal("0"), Decimal("1234.5"), Decimal("-7.0001"))[at % 4],
            created_at=START + timedelta(minutes=at),
        )
    for at in range(7):
        await world.add(
            PLAN,
            project_id=world.projects["shared" if at < 6 else "foreign"],
            period_label=f"2026-W{20 - at}",
            planned_pct=Decimal(("0", "10", "25.5", "100", "0.125", "66.667", "5")[at]),
            notes="plan" if at % 2 else None,
            location_id=None if at < 3 else ZONE.format(at % 2),
            created_at=START + timedelta(minutes=at),
        )
    await measured(world)


#: A bill of its own, in the archived project: a parent with two levels below, a parent without
#: quantities, and quantities that are zero or unreadable.
BILL = "7c5e0000-0000-4000-800a-000000000200"
ITEM = "7c5e0000-0000-4000-800a-0000000002{:02d}"
TREE = [
    (1, None, "01", "0"),
    (2, 1, "01.001", "10"),
    (3, 1, "01.002", "0"),
    (4, 3, "01.002.1", "1234.567"),
    (5, 3, "01.002.2", " 0.5 "),
    (6, None, "02", "7"),
    (7, 6, "02.001", "0"),
    (8, 6, "02.002", "abc"),
    (9, None, "03", "100.00"),
    (10, None, "00", "0"),
]
#: position, period, percent; the later of two readings of one period wins.
READINGS = [
    (2, "2026-W01", "10"),
    (2, "2026-W01", "20"),
    (4, "2026-W02", "33.333"),
    (5, "2026-W01", "100"),
    (7, "2026-W02", "50"),
    (8, "2026-W03", "25.5"),
    (9, "2026-W03", "0.001"),
    (10, "2026-W03", "75"),
    (1, "2026-W04", "99"),
]


def own_positions(body: dict) -> int:
    return sum(item["boq_position_id"].startswith(ITEM.split("{")[0]) for item in body["items"])


async def measured(world: World) -> None:
    project = world.projects["archived"]
    await world.add(BOQ, id=BILL, project_id=project, name="Progress", description="", status="draft", metadata="{}")
    for at, parent, ordinal, amount in TREE:
        await world.add(
            POSITION,
            id=ITEM.format(at),
            boq_id=BILL,
            parent_id=None if parent is None else ITEM.format(parent),
            ordinal=ordinal,
            description=f"Position {ordinal} über",
            unit="m2",
            quantity=amount,
            unit_rate="0",
            total="0",
            classification="{}",
            source="manual",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=at,
        )
    for at, (position, period, percent) in enumerate(READINGS):
        await world.add(
            ENTRY,
            seq=910000 + at,
            project_id=project,
            boq_position_id=ITEM.format(position),
            period_label=period,
            percent_complete=Decimal(percent),
            recorded_at=START + timedelta(hours=at),
            photos="[]",
            metadata="{}",
            created_at=START + timedelta(minutes=at),
        )
    for at, (period, percent) in enumerate((("2026-W02", "15"), ("2026-W06", "90.5"), ("2026-W00", "0"))):
        await world.add(
            PLAN,
            project_id=project,
            period_label=period,
            planned_pct=Decimal(percent),
            created_at=START + timedelta(minutes=at),
        )


def periods(count: int):
    return lambda body: len(body["periods"]) == count


def figures(name: str, path: str, extra: str = "", **how) -> Case:
    return Case(name, of(path, extra, "archived"), who="lead", **how)


def size(count: int):
    return lambda body: len(body) == count


def items(count: int, total: int):
    return lambda body: len(body["items"]) == count and body["total"] == total


def of(path: str, extra: str = "", project: str = "shared") -> str:
    return f"{ROOT}{path}?project_id={{{project}}}{extra}"


ENTRY_AT = ROOT + "entries/{}"
ZONES = f"&location_id={ZONE.format(1)}"
CASES = [
    Case("entries", of("entries/"), check=size(6)),
    Case("entries, a period", of("entries/", "&period_label=2026-W11"), check=size(2)),
    Case("entries, a period that is none", of("entries/", "&period_label=x"), check=size(0)),
    Case("entries of a position", of("entries/", f"&boq_position_id={UNKNOWN}"), check=size(0)),
    Case("entries, a page", of("entries/", "&limit=2&offset=1"), check=size(2)),
    Case("entries behind the last", of("entries/", "&offset=100"), check=size(0)),
    Case("entries, too many", of("entries/", "&limit=501"), expect=422, by="python"),
    Case("entries, a bad offset", of("entries/", "&offset=-1"), expect=422, by="python"),
    Case("entries, a position that is no id", of("entries/", "&boq_position_id=x"), expect=422, by="python"),
    Case("entries of a foreign project", of("entries/", project="foreign"), who="stranger", expect=404),
    Case("entries, no sign-in", of("entries/"), who=None, expect=401),
    *(Case(f"entry {at}", ENTRY_AT.format(ENTRIES[at])) for at in (0, 1, 2, 3, 4)),
    Case("entry of a foreign project", ENTRY_AT.format(ENTRIES[6]), who="stranger", expect=404),
    Case("entry, no token", ENTRY_AT.format(ENTRIES[0]), who=None, expect=401),
    Case("unknown entry", ENTRY_AT.format(UNKNOWN), expect=404, by="python"),
    Case("plan", of("plan/"), check=size(3)),
    Case("plan of a foreign project", of("plan/", project="foreign"), who="stranger", expect=404),
    Case("zone plan", of("zones/plan"), check=items(3, 3)),
    Case("zone plan, a page", of("zones/plan", "&limit=1&offset=1"), check=items(1, 3)),
    Case("zone plan behind the last", of("zones/plan", "&offset=50"), check=items(0, 3)),
    Case("zone plan, too many", of("zones/plan", "&limit=501"), expect=422, by="python"),
    Case("zone plan of a foreign project", of("zones/plan", project="foreign"), who="stranger", expect=404),
    Case("zone plan, a role that is none", of("zones/plan"), who="nobody", expect=403),
    Case("zone entries", of("zones/entries", ZONES), check=items(2, 2)),
    Case("zone entries, a page", of("zones/entries", ZONES + "&limit=1"), check=items(1, 2)),
    Case("zone entries of nothing", of("zones/entries", f"&location_id={UNKNOWN}"), check=items(0, 0)),
    Case("zone entries without a zone", of("zones/entries"), expect=422, by="python"),
    Case("zone entries of a foreign project", of("zones/entries", ZONES, "foreign"), who="stranger", expect=404),
    Case("zone entries, a role that is none", of("zones/entries", ZONES), who="nobody", expect=403),
]
SUMMARY = "position/{}/summary"
CASES += [
    Case("cumulative, project level", of("cumulative/"), check=periods(3)),
    figures("cumulative, weighted by the bill", "cumulative/", check=periods(4)),
    figures("cumulative of a position", "cumulative/", f"&boq_position_id={ITEM.format(2)}", check=periods(1)),
    figures("cumulative of nothing", "cumulative/", f"&boq_position_id={UNKNOWN}", check=periods(0)),
    Case("cumulative, a bad position", of("cumulative/", "&boq_position_id=x"), expect=422, by="python"),
    Case("cumulative of a foreign project", of("cumulative/", project="foreign"), who="stranger", expect=404),
    Case("cumulative, no sign-in", of("cumulative/"), who=None, expect=401),
    *(figures(f"summary of item {at}", SUMMARY.format(ITEM.format(at))) for at in (1, 2, 3, 6, 9, 10)),
    figures("summary of nothing", SUMMARY.format(UNKNOWN)),
    Case("summary without a project", ROOT + SUMMARY.format(ITEM.format(1)), expect=422, by="python"),
    Case(
        "summary of a foreign project",
        of(SUMMARY.format(ITEM.format(1)), project="foreign"),
        who="stranger",
        expect=404,
    ),
    Case("curve", of("s-curve/")),
    figures("curve with a plan", "s-curve/", check=lambda body: len(body["points"]) == 6),
    Case("curve of a foreign project", of("s-curve/", project="foreign"), who="stranger", expect=404),
    figures("variance", "quantity-variance/", check=lambda body: body["rollup"]["position_count"] == 8),
    Case("variance without a bill", of("quantity-variance/"), check=lambda body: body["positions"] == []),
    Case("variance, a role that is none", of("quantity-variance/"), who="nobody", expect=403),
    Case("variance of a foreign project", of("quantity-variance/", project="foreign"), who="stranger", expect=404),
    # Other modules add bills to the same project in a joint run, so only the own positions are counted.
    figures("positions", "positions/", check=lambda body: own_positions(body) == 10),
    figures("positions, a page", "positions/", "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3),
    figures("positions behind the last", "positions/", "&offset=4000", check=lambda body: body["items"] == []),
    Case("positions, too many", of("positions/", "&limit=5001"), expect=422, by="python"),
    Case("positions, a role that is none", of("positions/"), who="nobody", expect=403),
    Case("positions of a foreign project", of("positions/", project="foreign"), who="stranger", expect=404),
]
EMPTY = [Case(f"no {path}", of(path), check=size(0)) for path in ("entries/", "plan/")]
BASE = {
    "/api/v1/progress/entries/{entry_id}": ENTRY_AT.format(ENTRIES[0]),
    "/api/v1/progress/position/{position_id}/summary": of(SUMMARY.format(ITEM.format(1))),
}
QUERY = {"/api/v1/progress/zones/entries": ZONES}

UPSERT = "/api/v1/progress/zones/plan"
#: The body below goes with it, and not that of the first case.
BASE["POST " + UPSERT] = UPSERT
ZONE_PLAN = {"project_id": "{company}", "location_id": PLACE.format(1), "period_label": " 2027-W09 ", "planned_pct": 40}

BODY = {"POST " + UPSERT: ZONE_PLAN | {"project_id": "{project_id}", "location_id": "{planned_zone}"}}
#: A zone of every other project the general cases plan in, only while this module is compared.
OWN_ZONES = {"shared": PLACE.format(10), "own": PLACE.format(11), "archived": PLACE.format(12)}


async def arrive(world: World) -> None:
    await leave(world)
    for project, zone in OWN_ZONES.items():
        await world.add(
            "oe_locations_location", id=zone, project_id=world.projects[project], kind="zone", code=zone[-3:],
            name="Zone", description="",
        )  # fmt: skip
    zones = OWN_ZONES | {"company": PLACE.format(1), "foreign": PLACE.format(2)}
    world.objects.update({f"planned_zone_{project}": zone for project, zone in zones.items()})


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_locations_location WHERE id = ANY($1)", list(OWN_ZONES.values()))


def plan(name: str, sent: dict, expect: int = 200, who: str | None = "lead", **how) -> Case:  # noqa: ANN003
    return Case(name, UPSERT, method="POST", body={**ZONE_PLAN, **sent}, expect=expect, who=who, **how)


CHANGED = {"UPDATE oe_progress_plan": 1}
CASES += [
    plan("plan a zone", {}, leaves={"INSERT oe_progress_plan": 1}),
    plan(
        "plan it again",
        {"period_label": "2027-W01", "planned_pct": 75.0005},
        leaves={"UPDATE oe_progress_plan": 2},
        again=200,
    ),
    plan("the same figure", {"period_label": "2027-W01", "planned_pct": 12.5}, leaves={}),
    plan("the same rounded figure", {"period_label": "2027-W02", "planned_pct": 33.333}, leaves=CHANGED),
    plan("above 100", {"planned_pct": 101}, 422, by="python"),
    plan("a zone of another project", {"location_id": PLACE.format(2)}, 422, by="python"),
    plan("plan a foreign project", {"project_id": "{foreign}"}, 404, who="stranger", leaves={}),
    plan("plan, editor", {}, 403, who="ann", leaves={}),
    plan("plan, no sign-in", {}, 401, who=None),
]
