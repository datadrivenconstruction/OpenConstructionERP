"""The stamp templates of file approvals."""

from typing import Any

from kit import Case, World

TABLES = ["oe_file_stamp_template"]
LIST = "/api/v1/file-approvals/stamp-templates/"


async def seed(world: World) -> None:
    async def template(name: str, project: str | None = None, **values: Any) -> None:
        row = {"name": name, "text": name.upper(), "svg_template": f"<svg>{name}</svg>", "is_active": True}
        owner = world.projects[project] if project else None
        await world.add("oe_file_stamp_template", project_id=owner, **{**row, **values})

    await template("released", color="#00aa00")
    await template("Geprüft")
    await template("old", is_active=False)
    await template("anders", "shared", text="Согласовано")
    await template("foreign", "foreign")


def names(*wanted: str):  # noqa: ANN201
    return lambda body: sorted(row["name"] for row in body) == sorted(wanted)


EMPTY = [Case("no templates", LIST, check=lambda body: body == [])]
CASES = [
    Case("for every project", LIST, check=names("released", "Geprüft")),
    Case("with those of a project", LIST + "?project_id={shared}", check=lambda body: body[2]["name"] == "anders"),
    Case("of the default company", LIST + "?project_id={foreign}", who="clerk", check=lambda body: len(body) == 3),
    Case("of a foreign project", LIST + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("of a project id that is none", LIST + "?project_id=x", expect=422, by="python"),
]
