"""Progress: what was recorded, and the plan by project and by zone."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/progress/"
ENTRY, PLAN = "oe_progress_entry", "oe_progress_plan"
TABLES = [ENTRY, PLAN]
MADE = "7c5e0000-0000-4000-800a-0000000000{:02d}"
ZONE = "7c5e0000-0000-4000-800a-0000000001{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, 1200, tzinfo=UTC)
ENTRIES = [MADE.format(at) for at in range(8)]


async def seed(world: World) -> None:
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
EMPTY = [Case(f"no {path}", of(path), check=size(0)) for path in ("entries/", "plan/")]
BASE = {"/api/v1/progress/entries/{entry_id}": ENTRY_AT.format(ENTRIES[0])}
QUERY = {"/api/v1/progress/zones/entries": ZONES}
