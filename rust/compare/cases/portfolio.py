"""The tree of a portfolio and the links between its schedules."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_portfolio_cross_link", "oe_portfolio_membership", "oe_portfolio_node"]
TREE = "/api/v1/portfolio/tree/"
LINKS = "/api/v1/portfolio/cross-links/"
ID = "7d060000-0000-4000-8000-0000000000{:02}"
ROOT, SOUTH, NORTH, OLD, BARE = (ID.format(i) for i in range(1, 6))
FIRST, SECOND, FOREIGN, LONE = (ID.format(i) for i in range(11, 15))
UNKNOWN = ID.format(99)
OF_FIRST = f"{LINKS}?schedule_id={FIRST}"
BASE = {LINKS: OF_FIRST}


async def seed(world: World) -> None:
    async def node(row: str, name: str, parent: str | None = None, **values: Any) -> None:
        await world.add("oe_portfolio_node", id=row, name=name, parent_id=parent, **values)

    async def schedule(row: str, project: str) -> str:
        plain = {"description": "", "status": "draft"}
        await world.add(
            "oe_schedule_schedule", id=row, project_id=world.projects[project], name=f"Plan {row[-2:]}", **plain
        )
        activity = {"description": "", "wbs_code": "", "start_date": "2026-05-01", "end_date": "2026-05-02"}
        figures = {"duration_days": 1, "progress_pct": "0", "status": "not_started", "sort_order": 0}
        looks = {"activity_type": "task", "color": "#0071e3", "name": f"Übergabe {row[-2:]}"}
        return await world.add("oe_schedule_activity", schedule_id=row, **activity, **figures, **looks)

    async def link(before: tuple[str, str], after: tuple[str, str], **values: Any) -> None:
        await world.add(
            "oe_portfolio_cross_link",
            predecessor_schedule_id=before[0],
            predecessor_activity_id=before[1],
            successor_schedule_id=after[0],
            successor_activity_id=after[1],
            created_at=datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC),
            **values,
        )

    await node(ROOT, "Bestand", code="A", sort_order=2)
    await node(SOUTH, "Süd", ROOT, node_type="project_group", sort_order=1)
    await node(NORTH, "Nord", ROOT, sort_order=1)
    await node(OLD, "Archiv", sort_order=1)
    await node(BARE, "Bare", OLD)
    for row, project in ((SOUTH, "shared"), (SOUTH, "mine"), (NORTH, "foreign"), (OLD, "archived"), (ROOT, "own")):
        await world.add("oe_portfolio_membership", node_id=row, project_id=world.projects[project])

    ids = (FIRST, SECOND, FOREIGN, LONE)
    await world.db.execute("DELETE FROM oe_schedule_schedule WHERE id = ANY($1)", list(ids))
    ends = {row: (row, await schedule(row, "foreign" if row == FOREIGN else "shared")) for row in ids}
    await link(ends[FIRST], ends[SECOND], dep_type="SS", lag_days=-2)
    await link(ends[FOREIGN], ends[FIRST])
    await link(ends[FIRST], (UNKNOWN, UNKNOWN))


EMPTY = [Case("no portfolio", TREE, check=lambda body: body == [])]
CASES = [
    Case(
        "the nodes with projects of one's own",
        TREE,
        check=lambda body: (
            [row["name"] for row in body] == ["Bestand"]
            and [row["name"] for row in body[0]["children"]] == ["Süd"]
            and len(body[0]["children"][0]["project_ids"]) == 2
        ),
    ),
    Case("of a member of a company", TREE, who="clerk", check=lambda body: body[0]["children"][0]["name"] == "Nord"),
    Case("of somebody without projects", TREE, who="stranger", check=lambda body: body == []),
    Case(
        "of an administrator", TREE, who="admin", check=lambda body: [r["name"] for r in body] == ["Archiv", "Bestand"]
    ),
    Case(
        "links of a schedule",
        OF_FIRST,
        check=lambda body: len(body) == 3 and body[2]["successor_schedule_name"] is None,
    ),
    Case("a schedule without links", f"{LINKS}?schedule_id={LONE}", check=lambda body: body == []),
    Case("a foreign schedule", f"{LINKS}?schedule_id={FOREIGN}", who="stranger", expect=404, by="python"),
    Case("an unknown schedule", f"{LINKS}?schedule_id={UNKNOWN}", expect=404, by="python"),
    Case("no schedule", LINKS, expect=422, by="python"),
]
