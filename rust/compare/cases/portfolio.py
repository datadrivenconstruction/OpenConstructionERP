"""The tree of a portfolio and the links between its schedules."""

from datetime import UTC, datetime
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

TABLES = ["oe_portfolio_cross_link", "oe_portfolio_membership", "oe_portfolio_node"]
TREE = "/api/v1/portfolio/tree/"
LINKS = "/api/v1/portfolio/cross-links/"
ID = "7d060000-0000-4000-8000-0000000000{:02}"
ROOT, SOUTH, NORTH, OLD, BARE = (ID.format(i) for i in range(1, 6))
FIRST, SECOND, FOREIGN, LONE = (ID.format(i) for i in range(11, 15))
UNKNOWN = ID.format(99)
TO_SECOND, FROM_FOREIGN, TO_NOWHERE = (ID.format(i) for i in range(21, 24))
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

    mine = world.people["manager"]
    await node(ROOT, "Bestand", code="A", sort_order=2, owner_id=mine)
    await node(SOUTH, "Süd", ROOT, node_type="project_group", sort_order=1, owner_id=mine)
    await node(NORTH, "Nord", ROOT, sort_order=1, owner_id=mine)
    await node(OLD, "Archiv", sort_order=1)
    await node(BARE, "Bare", OLD)
    for row, project in ((SOUTH, "shared"), (SOUTH, "mine"), (NORTH, "foreign"), (OLD, "archived"), (ROOT, "own")):
        await world.add("oe_portfolio_membership", node_id=row, project_id=world.projects[project])

    ids = (FIRST, SECOND, FOREIGN, LONE)
    await world.db.execute("DELETE FROM oe_schedule_schedule WHERE id = ANY($1)", list(ids))
    ends = {row: (row, await schedule(row, "foreign" if row == FOREIGN else "shared")) for row in ids}
    await link(ends[FIRST], ends[SECOND], id=TO_SECOND, dep_type="SS", lag_days=-2)
    await link(ends[FOREIGN], ends[FIRST], id=FROM_FOREIGN)
    await link(ends[FIRST], (UNKNOWN, UNKNOWN), id=TO_NOWHERE)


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

# ── Writes ──

NODES = "/api/v1/portfolio/nodes/"
NODE = NODES + "{node_id}/"
PLACE = NODE + "projects/"
LINK = LINKS + "{link_id}/"
NODE_AT = NODES + "{}/"
LINK_AT = LINKS + "{}/"

BASE |= {
    "PATCH " + NODE: NODE_AT.format(SOUTH),
    "DELETE " + NODE: NODE_AT.format(SOUTH),
    "POST " + PLACE: NODE_AT.format(NORTH) + "projects/",
    "DELETE " + LINK: LINK_AT.format(TO_SECOND),
}
BODY = {
    "POST " + NODES: {"name": "Neu"},
    "PATCH " + NODE: {"name": "Umbenannt"},
    "POST " + PLACE: {"project_id": "{own}"},
}


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


NEW = {"INSERT oe_portfolio_node": 1}
SET = {"UPDATE oe_portfolio_node": 1}
AT_NORTH = NODE_AT.format(NORTH) + "projects/"
PLACED = "oe_portfolio_membership"
FULL = {
    "name": "  West ",
    "node_type": "subprogramme",
    "code": " W ",
    "parent_id": ROOT,
    "sort_order": 3,
    "metadata": {"ä": [1.5, None, True]},
}

WRITES = [
    write("POST", "node: every field", NODES, 201, NEW, FULL),
    write("POST", "node: the plainest", NODES, 201, NEW, {"name": "Neu"}),
    write("POST", "node: under no node", NODES, 404, {}, {"name": "Neu", "parent_id": UNKNOWN}),
    write("POST", "node: an unknown field", NODES, 422, {}, {"name": "Neu", "odd": 1}, by="python"),
    write("POST", "node: by a viewer", NODES, 403, {}, {"name": "Neu"}, who="viewer"),
    write("PATCH", "node: renamed", NODE_AT.format(SOUTH), 200, SET, {"name": "Südwest", "code": "SW"}),
    write("PATCH", "node: moved to the root", NODE_AT.format(SOUTH), 200, SET, {"parent_id": None}),
    write("PATCH", "node: what it holds already", NODE_AT.format(SOUTH), 200, {}, {"name": "Süd", "parent_id": ROOT}),
    write("PATCH", "node: under itself", NODE_AT.format(SOUTH), 422, {}, {"parent_id": SOUTH}),
    write("PATCH", "node: under its child", NODE_AT.format(ROOT), 422, {}, {"parent_id": SOUTH}),
    write("PATCH", "node: under no node", NODE_AT.format(SOUTH), 404, {}, {"parent_id": UNKNOWN}),
    write("PATCH", "node: of nobody", NODE_AT.format(OLD), 404, {}, {"name": "x"}),
    write("PATCH", "node: by an administrator", NODE_AT.format(OLD), 200, SET, {"sort_order": 7}, who="admin"),
    write("PATCH", "node: unknown", NODE_AT.format(UNKNOWN), 404, {}, {"name": "x"}),
    write(
        "DELETE",
        "node: with its projects",
        NODE_AT.format(SOUTH),
        204,
        {"DELETE oe_portfolio_node": 1, f"DELETE {PLACED}": 2},
    ),
    write(
        "DELETE",
        "node: a child moves up",
        NODE_AT.format(OLD),
        204,
        {"DELETE oe_portfolio_node": 1, f"DELETE {PLACED}": 1, "UPDATE oe_portfolio_node": 1},
        who="admin",
    ),
    write("DELETE", "node: of somebody else", NODE_AT.format(ROOT), 404, {}, who="stranger"),
    write("POST", "place: moved", AT_NORTH, 204, {f"UPDATE {PLACED}": 1}, {"project_id": "{own}"}),
    write("POST", "place: there already", AT_NORTH, 204, {}, {"project_id": "{foreign}"}, who="admin"),
    write("POST", "place: new", AT_NORTH, 204, {f"INSERT {PLACED}": 1}, {"project_id": "{company}"}, who="clerk"),
    write("POST", "place: a foreign project", AT_NORTH, 404, {}, {"project_id": "{foreign}"}),
    write("POST", "place: at no node", NODE_AT.format(UNKNOWN) + "projects/", 404, {}, {"project_id": "{own}"}),
    write("DELETE", "link: removed", LINK_AT.format(TO_SECOND), 204, {"DELETE oe_portfolio_cross_link": 1}),
    write("DELETE", "link: from a foreign schedule", LINK_AT.format(FROM_FOREIGN), 404, {}),
    write("DELETE", "link: stranger", LINK_AT.format(TO_SECOND), 404, {}, who="stranger"),
    write("DELETE", "link: unknown", LINK_AT.format(UNKNOWN), 404, {}),
]
CASES += WRITES


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "node: every field", "metadata"),
]
