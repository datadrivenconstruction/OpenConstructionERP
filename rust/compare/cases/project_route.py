"""Delivery route: the generated rows and cases, the rows at distinct times."""

from dataclasses import replace

from generated.project_route import CASES as WRITTEN
from generated.project_route import ROWS
from kit import Case, World, put

TABLES = ["oe_project_route_assessment"]


async def seed(world: World) -> None:
    for i, row in enumerate(ROWS["oe_project_route_assessment"]):
        row["created_at"] = {"moment": f"2026-01-28T00:{i:02}:00+00:00"}
    await put(world, ROWS)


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
