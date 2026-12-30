"""Delivery route: the generated rows and cases, the rows at distinct times."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from generated.project_route import CASES as WRITTEN
from generated.project_route import ROWS
from kit import Case, World, put

TABLES = ["oe_project_route_assessment"]


async def seed(world: World) -> None:
    for i, row in enumerate(ROWS["oe_project_route_assessment"]):
        row["created_at"] = {"moment": f"2026-01-28T00:{i:02}:00+00:00"}
    await put(world, ROWS)
    # One assessment of each project, which may be confirmed.
    for i, name in enumerate(("shared", "own", "company", "foreign", "archived")):
        world.objects[f"assessment_id_{name}"] = await world.add(
            "oe_project_route_assessment",
            project_id=world.projects[name],
            work_type="maintenance",
            criteria='{"scale": "minor"}',
            determined_route="exempt",
            rationale="Wartung",
            confidence=0.85,
            status="draft",
            metadata='{"b": 1, "a": "ü"}',
            created_at=datetime(2025, 12, 1, i, tzinfo=UTC),
        )
    world.objects["unsettled"] = await world.add(
        "oe_project_route_assessment",
        project_id=world.projects["shared"],
        work_type="other",
        criteria="{}",
        determined_route="undetermined",
        rationale="",
        confidence=0.3,
        status="draft",
        metadata="{}",
        created_at=datetime(2025, 12, 2, tzinfo=UTC),
    )


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

# Rust words the refusal of a project itself, which the generator does not know.
CASES = [replace(case, by="rust") if "a row of a foreign project" in case.name else case for case in WRITTEN]

PICKERS = "/api/v1/project-route/"
CASES = [
    *CASES,
    *(
        Case(f"{name}, {language}", PICKERS + name, headers={"Accept-Language": language})
        for name in ("meta", "route-options", "work-types")
        for language in ("en", "de", "es-ES", "ru", "ja")
    ),
    Case("meta asked in German", PICKERS + "meta?locale=de", check=lambda b: b["work_types"][0]["label"] == "Neubau"),
    Case("meta, a role without the permission", PICKERS + "meta", who="nobody", expect=403),
    Case("route options, no sign-in", PICKERS + "route-options", who=None, expect=401),
    Case("work types, no sign-in", PICKERS + "work-types", who=None, expect=401),
]

ONE = "/api/v1/project-route/assessments/"
MINE = ONE + "{assessment_id_shared}"
RECORDS = {f"POST {ONE}{{assessment_id}}/confirm": True, f"DELETE {ONE}{{assessment_id}}": True}
GERMAN = {"Accept-Language": "de"}


def confirm(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    how = {"leaves": {"UPDATE oe_project_route_assessment": 1} if expect == 200 else {}, **how}
    return Case(f"a route is confirmed, {name}", path + "/confirm", method="POST", expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    leaves = {"DELETE oe_project_route_assessment": 1} if expect == 204 else {}
    how = {"who": "manager", "leaves": leaves, **how}
    return Case(f"an assessment is removed, {name}", path, method="DELETE", expect=expect, **how)


CASES += [
    confirm("draft", MINE, check=lambda body: body["status"] == "confirmed" and body["classified_by"]),
    confirm("twice", MINE, again=200, leaves={"UPDATE oe_project_route_assessment": 2}),
    confirm("at once", MINE, together=3),
    confirm("undetermined", ONE + "{unsettled}", 400),
    confirm("undetermined, German", ONE + "{unsettled}", 400, headers=GERMAN),
    confirm("unknown", ONE + "{nothing}", 404),
    confirm("unknown, German", ONE + "{nothing}", 404, headers=GERMAN),
    confirm("foreign project", ONE + "{assessment_id_foreign}", 404, who="stranger"),
    confirm("by a viewer", MINE, 403, who="viewer"),
    delete("twice", MINE, again=404),
    delete("at once", MINE, together=3, statuses=(204, 404)),
    delete("unknown", ONE + "{nothing}", 404),
    delete("unknown, German", ONE + "{nothing}", 404, headers=GERMAN),
    delete("foreign project", ONE + "{assessment_id_foreign}", 404, who="stranger"),
    delete("by an editor", MINE, 403, who="ann"),
]
