"""Stored validation reports, newest first."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

REPORT = "oe_validation_report"
TABLES = [REPORT]
ROOT = "/api/v1/validation/reports/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800d-0000000000{:02}"
FULL, BARE, FOREIGN = (ID.format(i) for i in range(3))
UNKNOWN = ID.format(99)
SHARED = ROOT + "?project_id={shared}"


async def seed(world: World) -> None:
    async def report(at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "target_type": "boq",
            "target_id": UNKNOWN,
            "rule_set": "boq_quality",
            "status": "passed",
            "total_rules": at,
            "passed_count": at,
            "warning_count": 0,
            "error_count": 0,
            "results": "[]",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        await world.add(REPORT, **row)

    await report(
        1,
        id=FULL,
        target_type="document",
        rule_set="din276+gaeb",
        status="errors",
        score="0.75",
        error_count=1,
        warning_count=2,
        results=json.dumps(
            [{"rule_id": "a", "message": "Menge fehlt – Süd", "element_ref": None, "details": {"n": 1.5}}]
        ),
        metadata=json.dumps({"duration_ms": 12, "by": ["x"]}),
        created_by=world.people["ben"],
    )
    await report(2, id=BARE)
    await report(3, "foreign", id=FOREIGN)
    for at in range(10, 16):
        await report(at)


def size(wanted: int):  # noqa: ANN201
    """Other modules file reports on the same project, about targets of their own."""
    return lambda body: sum(report["target_id"] == UNKNOWN for report in body) == wanted


EMPTY = []

CASES = [
    Case(
        "reports, newest first",
        SHARED,
        check=lambda body: size(8)(body) and [r for r in body if r["target_id"] == UNKNOWN][0]["total_rules"] == 15,
    ),
    Case("reports of a kind", SHARED + "&target_type=document", check=size(1)),
    Case("reports of an empty kind", SHARED + "&target_type=", check=size(8)),
    Case("reports, a few", SHARED + "&limit=3", check=lambda body: len(body) == 3),
    Case("reports, the most", SHARED + "&limit=200", check=size(8)),
    Case("reports, an offset that means nothing", SHARED + "&offset=x", check=size(8)),
    *(
        Case(f"reports with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=201", "limit=x")
    ),
    Case("reports, German", SHARED, headers={"Accept-Language": "de"}),
    Case("reports of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("reports, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a report", ROOT + FULL),
    Case("a report with little in it", ROOT + BARE),
    Case("a report, no sign-in", ROOT + FULL, who=None, expect=401),
    Case("a report, a role without the permission", ROOT + FULL, who="nobody", expect=403),
    Case("a report of a foreign project", ROOT + FOREIGN, who="stranger", expect=404),
    Case("a report, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a report, an id that is none", ROOT + "nothing", expect=400, by="python"),
]


async def arrive(world: World) -> None:
    """A row that only the delete removes."""
    world.objects["gone"] = await world.fill("oe_validation_report", project_id=world.projects["shared"])


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_validation_report WHERE id = $1", world.objects["gone"])


CASES += [
    Case(
        "delete",
        "/api/v1/validation/reports/{gone}",
        method="DELETE",
        expect=204,
        leaves={"DELETE oe_validation_report": 1},
    ),
    Case("delete twice", "/api/v1/validation/reports/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/validation/reports/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        by="python",
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/validation/reports/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]
