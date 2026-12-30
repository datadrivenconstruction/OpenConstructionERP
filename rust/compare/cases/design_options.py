"""Sets of design options and their figures."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_design_options_option", "oe_design_options_set"]
ROOT = "/api/v1/design-options/sets/"
LIST = ROOT + "?project_id={shared}"
FULL, BARE, FOREIGN, FIRST = (f"7d040000-0000-4000-8000-00000000000{i}" for i in range(1, 5))
UNKNOWN = "7d040000-0000-4000-8000-000000000009"
BASE = {ROOT + "{set_id}": ROOT + FULL}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


async def seed(world: World) -> None:
    async def option_set(at: int, row: str, project: str = "shared", **values: Any) -> None:
        plain = {"name": f"set {at}", "created_at": START + timedelta(minutes=at)}
        await world.add("oe_design_options_set", id=row, project_id=world.projects[project], **{**plain, **values})

    async def option(order: int, **values: Any) -> None:
        row = {"set_id": FULL, "project_id": world.projects["shared"], "name": f"option {order}", "sort_order": order}
        await world.add("oe_design_options_option", **{**row, **values})

    await option_set(
        1,
        FULL,
        name="Tragwerk Süd",
        baseline_option_id=FIRST,
        comparison_currency="EUR",
        decision_criteria=json.dumps({"cost": 0.5, "carbon": 1}),
        created_by=world.people["ann"],
    )
    await option_set(2, BARE)
    await option_set(3, FOREIGN, "foreign")
    await option(2, breakdown=json.dumps([{"code": "330", "total": "12.50"}]), validation_score="0.9", currency="EUR")
    await option(
        1,
        id=FIRST,
        name="Holz",
        boq_id=UNKNOWN,
        boq_source="existing",
        status="ready",
        direct_cost="100.00",
        grand_total="119.00",
        gfa="12",
        gfa_unit="m2",
        element_count=7,
        position_count=3,
        validation_status="passed",
    )


EMPTY = [Case("no sets", LIST, check=lambda body: body == [])]
CASES = [
    Case(
        "newest first",
        LIST,
        check=lambda body: [(row["name"], len(row["options"])) for row in body] == [("set 2", 0), ("Tragwerk Süd", 2)],
    ),
    Case("no project", ROOT, expect=422, by="python"),
    Case("one set", ROOT + FULL, check=lambda body: [row["name"] for row in body["options"]] == ["Holz", "option 2"]),
    Case("a set without options", ROOT + BARE, check=lambda body: body["options"] == []),
    Case("a set of a foreign project", ROOT + FOREIGN, who="stranger", expect=404, by="python"),
    Case("an unknown set", ROOT + UNKNOWN, expect=404, by="python"),
]
