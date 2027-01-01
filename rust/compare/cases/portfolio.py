"""The tree of a portfolio and the links between its schedules."""

from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from kit import (
    Case,
    Reader,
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
#: The activities that new links join, by the name the bodies give them.
ENDS = {"first": FIRST, "second": SECOND, "foreign": FOREIGN}
TO_SECOND, FROM_FOREIGN, TO_NOWHERE = (ID.format(i) for i in range(21, 24))
CHAIN, CIRCLE = ID.format(6), ID.format(7)
EARLY, LATE, UNDATED, ROUND, TRIP = (ID.format(i) for i in range(21, 26))
CPM = "/api/v1/portfolio/nodes/{node_id}/cpm/"
OF_FIRST = f"{LINKS}?schedule_id={FIRST}"
BASE = {LINKS: OF_FIRST, CPM: CPM.replace("{node_id}", CHAIN)}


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
    chained = (EARLY, LATE, UNDATED, ROUND, TRIP)
    await world.db.execute("DELETE FROM oe_schedule_schedule WHERE id = ANY($1)", [*ids, *chained])
    ends = {row: (row, await schedule(row, "foreign" if row == FOREIGN else "shared")) for row in ids}
    world.objects.update({f"activity_{name}": ends[row][1] for name, row in ENDS.items()})
    await link(ends[FIRST], ends[SECOND], id=TO_SECOND, dep_type="SS", lag_days=-2)
    await link(ends[FOREIGN], ends[FIRST], id=FROM_FOREIGN)
    await link(ends[FIRST], (UNKNOWN, UNKNOWN), id=TO_NOWHERE)
    await link(ends[FIRST], ends[SECOND], dep_type="SS", lag_days=-2)
    await link(ends[FOREIGN], ends[FIRST])
    await link(ends[FIRST], (UNKNOWN, UNKNOWN))
    await chains(world, ends[FOREIGN])


async def chains(world: World, foreign: tuple[str, str]) -> None:
    """Two nodes with projects of their own: schedules that follow each other, and some that cannot."""
    for node, name, order in ((CHAIN, "Kette", 3), (CIRCLE, "Kreis", 4)):
        project = str(uuid5(NAMESPACE_URL, f"portfolio_case_{name}"))
        await world.db.execute(
            "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
            "'name', $2::text))).* FROM oe_projects_project p WHERE p.id = $3 "
            "ON CONFLICT DO NOTHING",
            project, f"portfolio {name}", world.projects["mine"],
        )  # fmt: skip
        await world.add("oe_portfolio_node", id=node, name=name, sort_order=order)
        await world.add("oe_portfolio_membership", node_id=node, project_id=project)
        dated = {EARLY: "2026-05-01", LATE: "2026-05-08T07:00:00", UNDATED: None}
        for row, start in (dated if node == CHAIN else {ROUND: "2026-05-01", TRIP: "2026-05-01"}).items():
            await world.add(
                "oe_schedule_schedule", id=row, project_id=project, name=f"Plan {row[-2:]}", start_date=start,
                description="", status="draft",
            )  # fmt: skip

    async def activity(schedule: str, name: str, days: int) -> tuple[str, str]:
        texts = {"description": "", "wbs_code": "", "start_date": "2026-05-01", "end_date": "2026-05-02"}
        figures = {"duration_days": days, "progress_pct": "0", "status": "not_started", "sort_order": 0}
        looks = {"activity_type": "task", "color": "#0071e3", "name": name}
        return schedule, await world.add("oe_schedule_activity", schedule_id=schedule, **texts, **figures, **looks)

    async def follows(before: tuple[str, str], after: tuple[str, str], kind: str, lag: int = 0) -> None:
        if before[0] == after[0]:
            ends = {"schedule_id": before[0], "predecessor_id": before[1], "successor_id": after[1]}
            await world.add("oe_schedule_relationship", relationship_type=kind, lag_days=lag, **ends)
            return
        await world.add(
            "oe_portfolio_cross_link", predecessor_schedule_id=before[0], predecessor_activity_id=before[1],
            successor_schedule_id=after[0], successor_activity_id=after[1], dep_type=kind, lag_days=lag,
        )  # fmt: skip

    dig, pour, cure = [await activity(EARLY, name, days) for name, days in (("Aushub", 5), ("Beton", 3), ("Ruhe", 2))]
    walls, roof = [await activity(LATE, name, days) for name, days in (("Wände", 2), ("Dach", 4))]
    hand, milestone = await activity(UNDATED, "Übergabe", 1), await activity(UNDATED, "Meilenstein", -3)
    await follows(dig, pour, "FS", 1)
    await follows(dig, cure, "SS", 2)
    await follows(pour, roof, "FS", -1)
    await follows(walls, roof, "FF", 1)
    await follows(roof, hand, "SF", 6)
    await follows(cure, milestone, "FF")
    await follows(walls, foreign, "FS")
    await follows(dig, (UNDATED, UNKNOWN), "FS", 50)
    one, other = await activity(ROUND, "Hin", 1), await activity(TRIP, "Zurück", 1)
    await follows(one, other, "FS")
    await follows(other, one, "SS")


def at(node: str) -> str:
    return CPM.replace("{node_id}", node)


def chain(body: Any) -> bool:
    counted = (body["schedule_count"], body["activity_count"], body["cross_links_applied"], body["cross_links_omitted"])
    return counted == (3, 7, 4, 1) and len(body["critical_path"]) > 1


EMPTY = [Case("no portfolio", TREE, check=lambda body: body == [])]
CASES = [
    Case(
        "the nodes with projects of one's own",
        TREE,
        check=lambda body: (
            [row["name"] for row in body] == ["Bestand", "Kette", "Kreis"]
            and [row["name"] for row in body[0]["children"]] == ["Süd"]
            and len(body[0]["children"][0]["project_ids"]) == 2
        ),
    ),
    Case("of a member of a company", TREE, who="clerk", check=lambda body: body[0]["children"][0]["name"] == "Nord"),
    Case("of somebody without projects", TREE, who="stranger", check=lambda body: body == []),
    Case(
        "of an administrator",
        TREE,
        who="admin",
        check=lambda body: [r["name"] for r in body] == ["Archiv", "Bestand", "Kette", "Kreis"],
    ),
    Case(
        "links of a schedule",
        OF_FIRST,
        check=lambda body: len(body) == 6 and sum(row["successor_schedule_name"] is None for row in body) == 2,
    ),
    Case("a schedule without links", f"{LINKS}?schedule_id={LONE}", check=lambda body: body == []),
    Case("a foreign schedule", f"{LINKS}?schedule_id={FOREIGN}", who="stranger", expect=404, by="python"),
    Case("an unknown schedule", f"{LINKS}?schedule_id={UNKNOWN}", expect=404, by="python"),
    Case("critical path of three schedules", at(CHAIN), check=chain),
    Case("critical path, administrator", at(CHAIN), who="admin", check=chain),
    Case("critical path, nobody's projects", at(CHAIN), who="stranger", check=lambda b: b["schedule_count"] == 0),
    Case("critical path of a node without projects", at(BARE), check=lambda body: body["activities"] == []),
    Case("critical path of an archived project", at(OLD), who="admin", check=lambda b: b["schedule_count"] == 0),
    Case("schedules that wait for each other", at(CIRCLE), expect=409, by="python"),
    Case("critical path of an unknown node", at(UNKNOWN), expect=404, by="python"),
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
# The nodes belong to the manager, and only an administrator may open the project that is placed.
READERS = {
    f"{method} {path}": Reader(("manager",), 404, by="rust") for method, path in (("PATCH", NODE), ("DELETE", NODE))
}
READERS["POST " + PLACE] = Reader(("lead",), 404, by="rust")
JOINED = {
    "predecessor_schedule_id": FIRST,
    "predecessor_activity_id": "{activity_first}",
    "successor_schedule_id": SECOND,
    "successor_activity_id": "{activity_second}",
}
ABROAD = {"successor_schedule_id": FOREIGN, "successor_activity_id": "{activity_foreign}"}
BODY = {
    "POST " + LINKS: JOINED,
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
LINKED = {"INSERT oe_portfolio_cross_link": 1}
OTHERS_FIRST = {"predecessor_activity_id": "{activity_second}"}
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
    write("POST", "place: moved", AT_NORTH, 204, {f"UPDATE {PLACED}": 1}, {"project_id": "{own}"}, who="lead"),
    write("POST", "place: there already", AT_NORTH, 204, {}, {"project_id": "{foreign}"}, who="admin"),
    write("POST", "place: new", AT_NORTH, 204, {f"INSERT {PLACED}": 1}, {"project_id": "{company}"}, who="lead"),
    write("POST", "place: a foreign project", AT_NORTH, 404, {}, {"project_id": "{foreign}"}),
    write("POST", "place: at no node", NODE_AT.format(UNKNOWN) + "projects/", 404, {}, {"project_id": "{own}"}),
    write(
        "POST",
        "link: the plainest",
        LINKS,
        201,
        LINKED,
        JOINED,
        check=lambda body: (body["dep_type"], body["lag_days"], body["successor_activity_name"]) == ("FS", 0, None),
    ),
    write("POST", "link: with a lead", LINKS, 201, LINKED, {**JOINED, "dep_type": "SF", "lag_days": -3}),
    write("POST", "link: the same again", LINKS, 201, {"INSERT oe_portfolio_cross_link": 2}, JOINED, again=201),
    write("POST", "link: to a foreign schedule", LINKS, 404, {}, {**JOINED, **ABROAD}),
    write("POST", "link: to a foreign schedule, admin", LINKS, 201, LINKED, {**JOINED, **ABROAD}, who="admin"),
    write("POST", "link: to no schedule", LINKS, 404, {}, {**JOINED, "successor_schedule_id": UNKNOWN}),
    write("POST", "link: from another's activity", LINKS, 422, {}, {**JOINED, **OTHERS_FIRST}),
    write("POST", "link: to no activity", LINKS, 422, {}, {**JOINED, "successor_activity_id": UNKNOWN}),
    write("POST", "link: no such kind", LINKS, 422, {}, {**JOINED, "dep_type": "XX"}, by="python"),
    write("POST", "link: an unknown field", LINKS, 422, {}, {**JOINED, "odd": 1}, by="python"),
    write("POST", "link: half a day", LINKS, 422, {}, {**JOINED, "lag_days": 0.5}, by="python"),
    write("POST", "link: by a viewer", LINKS, 403, {}, JOINED, who="viewer"),
    write("POST", "link: by a stranger", LINKS, 404, {}, JOINED, who="stranger"),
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
