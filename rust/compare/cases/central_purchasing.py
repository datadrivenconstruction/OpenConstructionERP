"""Central purchasing: the cost lines of a project that a share can point at."""

from kit import Case, World

ROOT = "/api/v1/central-purchasing/cost-lines"
LINES = ROOT + "?project_id={shared}"

TABLES = ["oe_costmodel_cost_line"]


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


EMPTY = [Case("cost lines, none", LINES, who="manager", check=lambda b: b["total"] == 0)]

CASES = [
    Case("cost lines", LINES, who="manager", check=lambda b: b["total"] == 12),
    Case("cost lines, a page", LINES + "&limit=3&offset=4", who="manager", check=lambda b: len(b["items"]) == 3),
    Case("cost lines, past the end", LINES + "&offset=99", who="manager", check=lambda b: b["items"] == []),
    Case("cost lines, limit too high", LINES + "&limit=501", who="manager", expect=422, by="python"),
    Case("cost lines, no permission", LINES, who="viewer", expect=403, by="python"),
    Case("cost lines, unknown project", ROOT + "?project_id={none}", who="manager", expect=404),
]
