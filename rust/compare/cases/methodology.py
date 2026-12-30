"""Methodology: the choices of a project, the active one, its dimensions and funding sources."""

import json
from datetime import UTC, datetime, timedelta

import shipped
from kit import Case, World

ROOT = "/api/v1/methodology/"
ACTIVE, DIMENSIONS, SOURCES = ROOT + "active", ROOT + "dimensions", ROOT + "funding-sources"
ASKED = "?project_id={shared}"

TABLES = [
    "oe_analytic_dimension_value",
    "oe_analytic_dimension",
    "oe_funding_source",
    "oe_methodology",
]


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    ticks = iter(range(1, 1000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks))
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    for i, (scope, project) in enumerate(
        (("builtin", None), ("pack", None), ("project", "shared"), ("project", "mine"), ("builtin", None))
    ):
        await add(
            "oe_methodology",
            slug=f"m-{i}",
            scope=scope,
            project_id=world.projects[project] if project else None,
            country_code="DE" if i % 2 else None,
            industry=None if i % 2 else "building",
            name=f"{5 - i} Methode Ü",
            currency="" if i % 2 else "EUR",
            is_builtin=i == 0,
            is_editable=i != 0,
        )
    for i, slug in enumerate(("m-2", None, "m-2")):
        dimension = await add(
            "oe_analytic_dimension",
            project_id=world.projects["shared"],
            methodology_slug=slug,
            key=f"k{i}",
            label=f"Dimension {i}",
            kind="flat",
            is_required=i == 0,
            sort_order=2 - i,
            metadata=json.dumps({"n": i, "ü": None}),
        )
        parent = None
        for j in range(i):
            parent = await add(
                "oe_analytic_dimension_value",
                dimension_id=dimension,
                parent_id=parent,
                code=f"c{j}",
                label=f"Wert {j}",
                sort_order=5 - j,
                metadata="{}",
            )
    for i in range(3):
        await add(
            "oe_funding_source",
            project_id=world.projects["shared"],
            code=f"F{i}",
            name=f"Quelle {i}",
            sort_order=i % 2,
            metadata="{}",
        )
    # What the active methodology of a project is, in every shape it may be stored.
    for project, stored in (("shared", "m-2"), ("mine", ""), ("own", 7)):
        await world.db.execute(
            "UPDATE oe_projects_project SET metadata = $1 WHERE id = $2",
            json.dumps({"methodology_slug": stored}),
            world.projects[project],
        )


def slug(name: str):
    return lambda b: b["methodology_slug"] == name


EMPTY = [Case("choices, no rows", ROOT + ASKED), Case("dimensions, no rows", DIMENSIONS + ASKED)]

CASES = [
    Case("choices", ROOT + ASKED, check=lambda b: len(b) == 4),
    Case("choices, no project", ROOT, expect=422, by="python"),
    Case("active", ACTIVE + ASKED, check=slug("m-2")),
    Case("active, empty", ACTIVE + "?project_id={mine}", check=slug("international")),
    Case("active, not a text", ACTIVE + "?project_id={own}", who="lead", check=slug("international")),
    Case("active, nothing stored", ACTIVE + "?project_id={company}", who="lead", check=slug("international")),
    Case("dimensions", DIMENSIONS + ASKED, check=lambda b: [len(x["values"]) for x in b] == [2, 1, 0]),
    Case("dimensions of a methodology", DIMENSIONS + ASKED + "&methodology_slug=m-2", check=lambda b: len(b) == 2),
    Case("dimensions of none", DIMENSIONS + ASKED + "&methodology_slug=", check=lambda b: b == []),
    Case("funding sources", SOURCES + ASKED, check=lambda b: len(b) == 3),
]
CASES += shipped.cases("/api/v1/methodology/templates")
