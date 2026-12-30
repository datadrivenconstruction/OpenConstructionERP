"""Central purchasing: the cost lines of a project that a share can point at, and cost code catalogues."""

from kit import Case, World

ROOT = "/api/v1/central-purchasing/cost-lines"
LINES = ROOT + "?project_id={shared}"

TABLES = ["oe_costmodel_cost_line"]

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


async def leave(world: World) -> None:
    for key in (BUNDLE, PEERS, OTHERS, BARE):
        await world.db.execute(f"DELETE FROM {MEMBER} WHERE bundle_id = $1", key)
        await world.db.execute("DELETE FROM oe_central_purchasing_bundle WHERE id = $1", key)
    for at in range(len(COMPANIES)):
        await world.db.execute(f"DELETE FROM {ENTITY} WHERE id = $1", ID.format(20 + at))


def standards(body: list[dict[str, object]]) -> bool:
    return {"din276", "masterformat"} <= {entry["standard"] for entry in body}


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
    Case("catalogues, no token", CATALOGUES, who="nobody", expect=401, by="python"),
]
