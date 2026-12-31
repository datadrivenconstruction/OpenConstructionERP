"""Methodology: the choices of a project, the active one, its dimensions and funding sources."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from kit import (
    Case,
    World,
    as_sent,
)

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


# The writes. Their records are made when the comparison reaches this module and taken away when it
# leaves, so that no list of another case counts them.

APART = "3e700000-0000-4000-8000-000000000800"
MINE_METHOD, BUILT, FOREIGN_METHOD, TEMPLATE_CLONE, DIM, DIM_OTHER, SOURCE, SOURCE_OTHER = (
    f"3e700000-0000-4000-8000-{number:012d}" for number in range(801 + 9, 809 + 9)
)
OF_APART = "?project_id={apart}"
ONE_METHOD = ROOT + "{methodology_id}"
ONE_DIMENSION = DIMENSIONS + "/{dimension_id}"
ONE_SOURCE = SOURCES + "/{funding_source_id}"
FORWARDS_MISSING = True


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects.pop("shared")
    world.objects["apart"] = APART
    foreign = world.projects["foreign"]
    for ident, slug, project, builtin in (
        (MINE_METHOD, "w-own", APART, False),
        (BUILT, "w-built", APART, True),
        (FOREIGN_METHOD, "w-foreign", foreign, False),
        (TEMPLATE_CLONE, "w-spare", APART, False),
    ):
        await world.add(
            "oe_methodology",
            id=ident,
            slug=slug,
            scope="project",
            project_id=project,
            name=slug,
            is_builtin=builtin,
            is_editable=True,
        )
    for ident, project in ((DIM, APART), (DIM_OTHER, foreign)):
        await world.add(
            "oe_analytic_dimension", id=ident, project_id=project, key="W", label="W", kind="flat", metadata="{}"
        )
        await world.add(
            "oe_analytic_dimension_value", dimension_id=ident, code="W", label="W", sort_order=0, metadata="{}"
        )
    for ident, project in ((SOURCE, APART), (SOURCE_OTHER, foreign)):
        await world.add(
            "oe_funding_source",
            id=ident,
            project_id=project,
            code="W0",
            name="W source",
            sort_order=1,
            metadata=json.dumps({"a": 1, "b": "x"}),
        )
    await world.db.execute(
        "UPDATE oe_projects_project SET metadata = $1 WHERE id = $2",
        json.dumps({"keep": "ü", "methodology_slug": "w-own", "after": [1, 2]}),
        APART,
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_methodology WHERE slug LIKE 'w-%'")
    await world.db.execute("DELETE FROM oe_analytic_dimension WHERE key = 'W'")
    await world.db.execute("DELETE FROM oe_funding_source WHERE code LIKE 'W%'")
    world.objects.pop("apart", None)
    await world.clear_apart(APART)


def at(path: str, **ids: str) -> str:
    for name, ident in ids.items():
        path = path.replace("{" + name + "}", ident)
    return path + OF_APART


METHOD_AT = at(ONE_METHOD, methodology_id=MINE_METHOD)
DIM_AT = at(ONE_DIMENSION, dimension_id=DIM)
SOURCE_AT = at(ONE_SOURCE, funding_source_id=SOURCE)
BASE = {
    f"DELETE {ONE_METHOD}": METHOD_AT,
    f"PUT {ACTIVE}": ACTIVE + OF_APART + "&slug=w-spare",
    f"DELETE {ONE_DIMENSION}": DIM_AT,
    f"PATCH {ONE_SOURCE}": SOURCE_AT,
    f"DELETE {ONE_SOURCE}": SOURCE_AT,
}
BODY = {
    f"POST {SOURCES}": {"project_id": "{project_id}", "code": "W1", "name": "W made"},
    f"PATCH {ONE_SOURCE}": {"name": "W moved"},
}


def send(name: str, method: str, path: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "ann")
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, **how)


def activate(name: str, chosen: str, expect: int = 200, of: str = OF_APART, **how: Any) -> Case:
    return send(name, "PUT", f"{ACTIVE}{of}&slug={chosen}", expect, **how)


def new_source(title: str, expect: int = 201, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    body = {"project_id": "{apart}", "code": "W2", "name": "W two"} | values
    return send(title, "POST", SOURCES, expect, body=body, **how)


def change(name: str, body: dict, expect: int = 200, **how: Any) -> Case:
    return send(name, "PATCH", SOURCE_AT, expect, body=body, **how)


WRITES = [
    send("remove the active methodology", "DELETE", METHOD_AT, 204, who="manager"),
    send("remove another methodology", "DELETE", at(ONE_METHOD, methodology_id=TEMPLATE_CLONE), 204, who="manager"),
    send("remove a built-in", "DELETE", at(ONE_METHOD, methodology_id=BUILT), 403, who="manager"),
    send(
        "remove a built-in, German",
        "DELETE",
        at(ONE_METHOD, methodology_id=BUILT),
        403,
        who="manager",
        headers={"Accept-Language": "de"},
    ),
    send(
        "remove an unknown methodology", "DELETE", at(ONE_METHOD, methodology_id=APART), 404, who="manager", by="python"
    ),
    send(
        "remove a methodology of another project",
        "DELETE",
        at(ONE_METHOD, methodology_id=FOREIGN_METHOD),
        404,
        who="manager",
        by="python",
    ),
    send("remove a methodology without the right", "DELETE", METHOD_AT, 403),
    send("remove a methodology twice", "DELETE", METHOD_AT, 204, who="manager", again=404),
    send(
        "remove a methodology four times at once",
        "DELETE",
        METHOD_AT,
        0,
        who="manager",
        together=4,
        statuses=(204, 404),
    ),
    activate("choose another", "w-spare"),
    activate("choose the chosen one", "w-own", leaves={}),
    activate("choose a template that is not installed", "international", by="python"),
    activate("choose one of another project", "w-foreign", 404, by="python"),
    activate("choose one that is not there", "w-none", 404, by="python"),
    activate("choose on somebody else's project", "w-spare", 404, of="?project_id={foreign}", who="stranger"),
    activate("choose without the right", "w-spare", 403, who="viewer"),
    activate("choose twice", "w-spare", again=200),
    activate("choose four at once", "w-spare", together=4),
    send("choose nothing", "PUT", ACTIVE + OF_APART, 422, by="python"),
    send("remove a dimension", "DELETE", DIM_AT, 204),
    send("remove a dimension twice", "DELETE", DIM_AT, 204, again=404),
    send("remove a dimension four times at once", "DELETE", DIM_AT, 0, together=4, statuses=(204, 404)),
    send("remove an unknown dimension", "DELETE", at(ONE_DIMENSION, dimension_id=APART), 404, by="python"),
    send(
        "remove a dimension of another project", "DELETE", at(ONE_DIMENSION, dimension_id=DIM_OTHER), 404, by="python"
    ),
    send("remove a dimension without the right", "DELETE", DIM_AT, 403, who="viewer"),
    new_source(
        "add a source",
        metadata={"n": 2, "ü": None},
        name="  W two ",
        sort_order=-3,
        check=lambda b: b["name"] == "W two",
    ),
    new_source("add a source with defaults", check=lambda b: b["sort_order"] == 0 and b["metadata_"] == {}),
    new_source("add a source without a code", 422, code="  ", by="python"),
    new_source("add a source to somebody else's project", 404, project_id="{foreign}", who="stranger"),
    new_source("add a source without the right", 403, who="viewer"),
    new_source("add a source twice", again=201),
    new_source("add four sources at once", together=4),
    change(
        "change every field of a source",
        {"code": " W9 ", "name": "W new", "sort_order": 7, "metadata": {"b": "y", "c": None}},
        check=lambda b: b["metadata_"] == {"a": 1, "b": "y", "c": None},
    ),
    change("change a source to the same", {"code": "W0", "sort_order": 1, "metadata": {"a": 1}}, leaves={}),
    change("change nothing of a source", {}, leaves={}),
    change("a null metadata changes nothing", {"metadata": None}, leaves={}),
    change("a null name", {"name": None}, 0, by="python"),
    change("change a source twice", {"name": "W x"}, again=200),
    change("change a source four at once", {"name": "W x"}, together=4),
    send("change an unknown source", "PATCH", at(ONE_SOURCE, funding_source_id=APART), 404, body={}, by="python"),
    send(
        "change a source of another project",
        "PATCH",
        at(ONE_SOURCE, funding_source_id=SOURCE_OTHER),
        404,
        body={},
        by="python",
    ),
    send("change a source without the right", "PATCH", SOURCE_AT, 403, who="viewer", body={}),
    send("remove a source", "DELETE", SOURCE_AT, 204),
    send("remove a source twice", "DELETE", SOURCE_AT, 204, again=404),
    send("remove a source four times at once", "DELETE", SOURCE_AT, 0, together=4, statuses=(204, 404)),
    send("remove an unknown source", "DELETE", at(ONE_SOURCE, funding_source_id=APART), 404, by="python"),
    send(
        "remove a source of another project", "DELETE", at(ONE_SOURCE, funding_source_id=SOURCE_OTHER), 404, by="python"
    ),
    send("remove a source without the right", "DELETE", SOURCE_AT, 403, who="viewer"),
]

CASES += WRITES


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "add a source", "metadata"),
]
