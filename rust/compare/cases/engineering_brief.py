"""Engineering brief: the concept items and the space programme."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_engbrief_concept", "oe_engbrief_programme", "oe_engbrief_brief"]
ROOT = "/api/v1/engineering-brief/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)


async def brief(world: World, project: str) -> str:
    return await world.add(
        "oe_engbrief_brief",
        project_id=world.projects[project],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        status="draft",
        title="",
        summary="",
        approval_source="",
        bound_snapshot="{}",
        version=1,
    )


async def seed(world: World) -> None:
    for project in ("shared", "foreign"):
        of = {"project_id": world.projects[project], "brief_id": await brief(world, project)}
        concept = {"topic_code": "structure", "description": "", "decision": "", "status": "open", **of}
        for code, order, extra in (
            ("CON-002", 0, {"title": "Tragwerk", "requirement_ids": json.dumps([str(of["brief_id"])])}),
            ("CON-001", 1, {"title": "Façade", "decision": "timber", "status": "agreed", "requirement_ids": "[]"}),
            ("CON-000", 1, {"title": "", "requirement_ids": "[]"}),
        ):
            await world.add("oe_engbrief_concept", code=code, sort_order=order, **{**concept, **extra})
        for code, order, quantity, basis in (
            ("PRG-001", 0, "1250.5", "Raumprogramm"),
            ("PRG-002", 1, "0", ""),
            ("PRG-003", 1, "99999999999999.9999", ""),
        ):
            await world.add(
                "oe_engbrief_programme",
                code=code,
                kind_code="office",
                label="Büro " + code,
                unit="m2",
                quantity=Decimal(quantity),
                basis=basis,
                sort_order=order,
                created_at=START,
                **of,
            )


CASES = [
    Case(f"{name} of {project}", f"{ROOT}/{{{project}}}/{name}", who="lead" if project != "shared" else "ann")
    for name in ("concept", "programme")
    for project in ("shared", "own", "archived")
]
EMPTY = [
    Case(f"no {name}", f"{ROOT}/{{shared}}/{name}", check=lambda body: body["total"] == 0 and body["limit"] == 0)
    for name in ("concept", "programme")
]
