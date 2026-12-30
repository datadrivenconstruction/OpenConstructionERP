"""Central purchasing: the cost lines of a project that a share can point at, and cost code catalogues."""

from typing import Any

from kit import Case, World

ROOT = "/api/v1/central-purchasing/cost-lines"
LINES = ROOT + "?project_id={shared}"

TABLES = [
    "oe_costmodel_cost_line",
    "oe_central_purchasing_bundle",
    "oe_central_purchasing_project",
    "oe_central_purchasing_line",
    "oe_central_purchasing_share",
]
AWARDED = "ce9a0000-0000-4000-8000-000000000005"
LINE = "ce9a0000-0000-4000-8000-000000000006"

CATALOGUES = "/api/v1/central-purchasing/catalogues"
ID = "ce9a0000-0000-4000-8000-{:012}"
BUNDLE, PEERS, OTHERS, BARE = ID.format(1), ID.format(2), ID.format(3), ID.format(4)
COMPANIES = (("cp-de", "DE", True), ("cp-us", "US", True), ("cp-ca", "CA", True), ("cp-gb", "GB", False))
ENTITY, MEMBER = "oe_legal_entities_entity", "oe_central_purchasing_project"


async def seed(world: World) -> None:
    for i in range(12):
        await world.add(
            "oe_costmodel_cost_line",
            project_id=world.projects["shared"],
            code=f"CL-{11 - i:03d}",
            # One longer than the 200 characters that are answered, in letters of two bytes.
            description="Ü" * 250 if i == 3 else "" if i == 4 else f"Line {i}",
        )
    await world.add("oe_costmodel_cost_line", project_id=world.projects["foreign"], code="X", description="x")


async def arrive(world: World) -> None:
    """Companies of three markets, one of them closed, and bundles of the caller and of others."""
    for at, (code, country, active) in enumerate(COMPANIES):
        await world.fill(
            ENTITY, id=ID.format(20 + at), code=code, name=code, country_code=country, functional_currency="EUR",
            is_active=active, is_default=False,
        )  # fmt: skip
    for key, who, project in ((BUNDLE, "manager", "foreign"), (PEERS, "lead", "shared"), (OTHERS, "lead", "foreign")):
        await world.fill(
            "oe_central_purchasing_bundle", id=key, code=f"CP-{key[-1]}", title="steel", status="draft",
            created_by=world.people[who],
        )  # fmt: skip
        await world.fill(MEMBER, bundle_id=key, project_id=world.projects[project])
    await world.fill(
        "oe_central_purchasing_bundle", id=BARE, code="CP-4", title="no project", status="draft",
        created_by=world.people["lead"],
    )  # fmt: skip
    await world.fill(
        "oe_central_purchasing_bundle", id=AWARDED, code="CP-5", title="given out", status="awarded",
        created_by=world.people["manager"],
    )  # fmt: skip
    # A line, so that a bundle takes what hangs on it along.
    await world.fill(
        "oe_central_purchasing_line", id=LINE, bundle_id=BUNDLE, description="rebar", unit="t", order_index=0
    )


async def leave(world: World) -> None:
    for key in (BUNDLE, PEERS, OTHERS, BARE, AWARDED):
        await world.db.execute(f"DELETE FROM {MEMBER} WHERE bundle_id = $1", key)
        await world.db.execute("DELETE FROM oe_central_purchasing_bundle WHERE id = $1", key)
    for at in range(len(COMPANIES)):
        await world.db.execute(f"DELETE FROM {ENTITY} WHERE id = $1", ID.format(20 + at))


def standards(body: list[dict[str, object]]) -> bool:
    return {"din276", "masterformat"} <= {entry["standard"] for entry in body}


ONE = "/api/v1/central-purchasing/"


def delete(name: str, bundle: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, ONE + bundle, method="DELETE", expect=expect, **{"who": "manager", **how})


GONE = {"DELETE oe_central_purchasing_bundle": 1, "DELETE oe_central_purchasing_project": 1}

WRITES = [
    delete("a bundle with a line", BUNDLE, leaves={**GONE, "DELETE oe_central_purchasing_line": 1}),
    delete("a bundle of own projects", PEERS, leaves=GONE),
    delete("an awarded bundle", AWARDED, 409),
    delete("an awarded bundle, in German", AWARDED, 409, headers={"Accept-Language": "de"}),
    delete("somebody else's bundle", OTHERS, 404, by="python"),
    delete("a bundle without project", BARE, 404, by="python"),
    delete("an admin deletes any bundle", OTHERS, who="admin", leaves=GONE),
    delete("no such bundle", ID.format(9), 404, by="python"),
    delete("a bundle id that is none", "first", 422, by="python"),
    delete("delete without permission", BUNDLE, 403, who="viewer"),
    delete("delete without a token", BUNDLE, 401, who=None),
    delete("a bundle deleted twice", PEERS, again=404, leaves=GONE),
    delete("a bundle deleted four times at once", PEERS, 0, together=4, statuses=(204, 404), leaves=GONE),
]

EMPTY = [Case("cost lines, none", LINES, who="manager", check=lambda b: b["total"] == 0)]

CASES = [
    Case("cost lines", LINES, who="manager", check=lambda b: b["total"] == 12),
    Case("cost lines, a page", LINES + "&limit=3&offset=4", who="manager", check=lambda b: len(b["items"]) == 3),
    Case("cost lines, past the end", LINES + "&offset=99", who="manager", check=lambda b: b["items"] == []),
    Case("cost lines, limit too high", LINES + "&limit=501", who="manager", expect=422, by="python"),
    Case("cost lines, no permission", LINES, who="viewer", expect=403),
    Case("cost lines, unknown project", ROOT + "?project_id={none}", who="manager", expect=404),
    Case("catalogues", CATALOGUES, who="manager", check=standards),
    Case("catalogues of an own bundle", f"{CATALOGUES}?bundle_id={BUNDLE}", who="manager", check=standards),
    Case("catalogues of a bundle in own projects", f"{CATALOGUES}?bundle_id={PEERS}", who="manager"),
    Case(
        "catalogues, somebody else's bundle", f"{CATALOGUES}?bundle_id={OTHERS}", who="manager", expect=404, by="python"
    ),
    Case(
        "catalogues, a bundle without project", f"{CATALOGUES}?bundle_id={BARE}", who="manager", expect=404, by="python"
    ),
    Case("catalogues, the same for an admin", f"{CATALOGUES}?bundle_id={OTHERS}", who="admin", check=standards),
    Case(
        "catalogues, no such bundle", f"{CATALOGUES}?bundle_id={ID.format(9)}", who="manager", expect=404, by="python"
    ),
    Case("catalogues, a bad bundle id", f"{CATALOGUES}?bundle_id=7", who="manager", expect=422, by="python"),
    Case("catalogues, no permission", CATALOGUES, who="viewer", expect=403),
    Case("catalogues, no token", CATALOGUES, who=None, expect=401),
]
CASES += WRITES
