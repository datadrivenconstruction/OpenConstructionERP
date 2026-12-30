"""The stored resource summaries of a project."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_resource_summary_snapshot"]
LIST = "/api/v1/resource-summary/projects/{shared}/snapshots"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    async def snapshot(at: int, total: str, project: str = "shared", **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 1200)
        row = {"project_id": world.projects[project], "generated_at": moment, "total_cost": total, **values}
        await world.add("oe_resource_summary_snapshot", **row)

    for at, total in enumerate(("0", "12.345", "12.355", "-0.005", "1234567890.1", "7.00")):
        await snapshot(at, total, currency="EUR", line_count=at)
    await snapshot(9, "1", "foreign")
    for at in range(60):
        await snapshot(at, "5", "mine")


EMPTY = [Case("nothing stored", LIST, check=lambda body: body == [])]
CASES = [
    Case(
        "newest first",
        LIST,
        check=lambda body: (
            [row["line_count"] for row in body] == [5, 4, 3, 2, 1, 0] and body[1]["total_cost"] == "1234567890.10"
        ),
    ),
    Case("no more than fifty", LIST.replace("shared", "mine"), check=lambda body: len(body) == 50),
]
