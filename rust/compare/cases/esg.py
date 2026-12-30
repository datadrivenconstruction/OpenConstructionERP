"""Readings of a project, newest period first."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

ENTRY = "oe_esg_entry"
TABLES = [ENTRY]
ROOT = "/api/v1/esg/entries"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800b-0000000000{:02}"
FULL, BARE, FOREIGN = (ID.format(i) for i in range(3))
UNKNOWN = ID.format(99)
SHARED = ROOT + "/?project_id={shared}"


async def seed(world: World) -> None:
    async def entry(at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "metric_key": f"metric_{at % 3}",
            "period": f"2026-{at % 12 + 1:02}",
            "value": Decimal(at),
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        await world.add(ENTRY, **row)

    await entry(
        1,
        id=FULL,
        metric_key="co2_t",
        period="2026-12",
        value=Decimal("1234567.0500"),
        target=Decimal("0"),
        note="Ölverbrauch – Süd",
        created_by=world.people["ben"],
        metadata=json.dumps({"b": 1.5, "a": [None, "x"]}),
    )
    await entry(2, id=BARE, period="2025-01", value=Decimal("-0.0001"))
    await entry(3, "foreign", id=FOREIGN)
    # Catalogue metrics for the summary: on, off and at target, a zero target, none, and more periods than shown.
    for n, (key, value, target) in enumerate(
        [("incidents", "2", "3"), ("waste_recycled_pct", "62.5", "70"), ("water_m3", "10", "0")]
    ):
        await entry(20 + n, metric_key=key, period="2026-03", value=Decimal(value), target=Decimal(target))
    await entry(23, metric_key="apprentices", period="2026-03", value=Decimal("4"), target=None)
    for month in range(1, 10):
        await entry(30 + month, metric_key="energy_diesel_l", period=f"2025-{month:02}", target=Decimal("7"))
    await entry(40, "foreign", metric_key="near_misses", period="2027-01")
    for at in range(10, 16):
        await entry(at)


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


EMPTY = []

CASES = [
    Case(
        "readings, newest period first", SHARED, check=lambda body: any(row["value"] == "1234567.0500" for row in body)
    ),
    Case("readings without a slash", ROOT + "?project_id={shared}", check=size(21)),
    Case("readings of a metric", SHARED + "&metric=co2_t", check=size(1)),
    Case("readings of an empty metric", SHARED + "&metric=", check=size(0)),
    Case("readings, a page", SHARED + "&limit=3&offset=2", check=size(3)),
    Case("readings, the largest page", SHARED + "&limit=500", check=size(21)),
    Case("readings, a page after the end", SHARED + "&offset=1000000", check=size(0)),
    *(
        Case(f"readings with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=501", "offset=-1", "limit=x")
    ),
    Case("readings, German", SHARED, headers={"Accept-Language": "de"}),
    Case("readings of a foreign project", ROOT + "/?project_id={foreign}", who="stranger", expect=404),
    Case("readings, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a reading", ROOT + "/" + FULL),
    Case("a reading with little in it", ROOT + "/" + BARE),
    Case("a reading, no sign-in", ROOT + "/" + FULL, who=None, expect=401),
    Case("a reading, a role without the permission", ROOT + "/" + FULL, who="nobody", expect=403),
    Case("a reading of a foreign project", ROOT + "/" + FOREIGN, who="stranger", expect=404),
    Case("a reading, unknown", ROOT + "/" + UNKNOWN, expect=404, by="python"),
    Case(
        "a reading, unknown, German", ROOT + "/" + UNKNOWN, expect=404, by="python", headers={"Accept-Language": "de"}
    ),
    Case("a reading, an id that is none", ROOT + "/nothing", expect=400, by="python"),
]

METRICS = "/api/v1/esg/metrics"
SUMMARY = "/api/v1/esg/summary/?project_id={shared}"
CASES += [
    Case("the metric catalogue", METRICS + "/", check=size(14)),
    Case("the metric catalogue without a slash", METRICS, check=size(14)),
    Case("the metric catalogue, German", METRICS + "/", headers={"Accept-Language": "de"}),
    Case("the metric catalogue, a role without the permission", METRICS + "/", who="nobody", expect=403),
    Case("the summary", SUMMARY, check=lambda body: body["latest_period"] == "2026-03"),
    Case("the summary without a slash", "/api/v1/esg/summary?project_id={shared}"),
    Case("the summary, a short trend", SUMMARY + "&trend_periods=1"),
    Case("the summary, the longest trend", SUMMARY + "&trend_periods=24"),
    *(
        Case(f"the summary with trend_periods={bad}", f"{SUMMARY}&trend_periods={bad}", expect=422, by="python")
        for bad in ("0", "25", "x")
    ),
    Case("the summary of a foreign project", "/api/v1/esg/summary/?project_id={foreign}", who="stranger", expect=404),
    Case("the summary, a role without the permission", SUMMARY, who="nobody", expect=403),
]
