"""Engineering brief: the concept items and the space programme."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, World

TABLES = ["oe_engbrief_concept", "oe_engbrief_programme", "oe_engbrief_brief", *catalogues.TABLES]
OWN = "ca7a0002-0000-4000-8000-00000000000{}"
ROOT = "/api/v1/engineering-brief/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)


async def brief(world: World, project: str, **pin: Any) -> str:
    return await world.add(
        "oe_engbrief_brief",
        project_id=world.projects[project],
        **{"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, **pin},
        status="draft",
        title="",
        summary="",
        approval_source="",
        bound_snapshot="{}",
        version=1,
    )


async def seed(world: World) -> None:
    await catalogues.seed(world, "engineering_brief_model", OWN)
    await brief(world, "own", catalogue_id="de")
    await brief(world, "company", catalogue_version=9)
    await brief(world, "mine", catalogue_source="tenant", catalogue_id=OWN.format(1))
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
PINNED = ROOT + "/{}/catalogue"
CASES += [
    *catalogues.listed("/api/v1/engineering-brief/catalogues", 2),
    Case("pinned catalogue", PINNED.format("{shared}"), check=lambda body: body["priorities"][0] == "must"),
    Case("pinned catalogue of a country", PINNED.format("{own}"), who="lead", check=lambda body: body["id"] == "de"),
    Case("pinned catalogue that is gone", PINNED.format("{company}"), who="lead", expect=404),
    Case("pinned catalogue of a company", PINNED.format("{mine}"), expect=0, by="python"),
    Case("no brief", PINNED.format("{archived}"), who="lead", expect=404),
    Case("no brief, German", PINNED.format("{archived}"), who="lead", expect=404, headers={"Accept-Language": "de"}),
    Case("pinned catalogue of a foreign project", PINNED.format("{foreign}"), who="stranger", expect=404),
]
EMPTY = [
    Case(f"no {name}", f"{ROOT}/{{shared}}/{name}", check=lambda body: body["total"] == 0 and body["limit"] == 0)
    for name in ("concept", "programme")
]
