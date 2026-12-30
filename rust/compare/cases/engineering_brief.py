"""Engineering brief: the concept items, the space programme, the gates and the issues of the specification."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, World

TABLES = [
    "oe_engbrief_issue",
    "oe_engbrief_concept",
    "oe_engbrief_programme",
    "oe_engbrief_brief",
    "oe_requirements_item",
    "oe_requirements_set",
    *catalogues.TABLES,
]
OWN = "ca7a0002-0000-4000-8000-00000000000{}"
ROOT = "/api/v1/engineering-brief/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)


async def brief(world: World, project: str, requirement_set: str | None = None, **pin: Any) -> str:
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
        requirement_set_id=requirement_set,
    )


# The sets belong to the requirements module, so their project is one its cases do not list.
async def requirements(world: World) -> tuple[str, list[str]]:
    of_set = await world.add(
        "oe_requirements_set",
        project_id=world.projects["archived"],
        name="Brief set",
        description="",
        source_type="manual",
        source_filename="",
        status="draft",
        created_by="",
    )
    ids = []
    for at, entity in enumerate(("Außenwand", "Door", "Roof")):
        ids.append(
            await world.add(
                "oe_requirements_item",
                requirement_set_id=of_set,
                entity=entity,
                attribute="U-value",
                constraint_type="equals",
                category="general",
                source_ref="",
                status="open",
                notes="",
                created_by="",
                constraint_value="0.24",
                unit="W/m2K" if at else "",
                priority="should" if at else "must",
                created_at=START + timedelta(minutes=at),
            )
        )
    return of_set, ids


async def seed(world: World) -> None:
    await catalogues.seed(world, "engineering_brief_model", OWN)
    of_set, ids = await requirements(world)
    # The general project cases read the requirements of every project.
    await brief(world, "own", catalogue_id="de")
    for project in ("company", "archived", "mine"):
        await brief(world, project)
    for project in ("shared", "foreign"):
        brief_id = await brief(world, project, of_set if project == "shared" else None)
        of = {"project_id": world.projects[project], "brief_id": brief_id}
        concept = {"topic_code": "structure", "description": "", "decision": "", "status": "open", **of}
        for code, order, extra in (
            ("CON-002", 0, {"title": "Tragwerk", "requirement_ids": json.dumps([ids[0], ids[2], str(of["brief_id"])])}),
            (
                "CON-001",
                1,
                {"title": "Façade", "decision": "timber", "status": "agreed", "requirement_ids": json.dumps(ids)},
            ),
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
REQUIREMENTS = f"{ROOT}/{{shared}}/requirements"
CASES += [
    Case("requirements", REQUIREMENTS, check=lambda body: body["total"] == 3 and body["items"][0]["answered_by"]),
    Case("requirements of a brief without a set", f"{ROOT}/{{foreign}}/requirements", who="clerk"),
    Case("requirements of a brief that has nothing", f"{ROOT}/{{own}}/requirements", who="lead"),
]
PINNED, SPECIFICATION = ROOT + "/{}/catalogue", ROOT + "/{}/specification"
LABELLED = ["strategy_to_brief", "brief_to_concept"]
CASES += [
    *catalogues.listed("/api/v1/engineering-brief/catalogues", 2),
    Case("pinned catalogue", PINNED.format("{shared}"), check=lambda body: body["priorities"][0] == "must"),
    Case("pinned catalogue of a country", PINNED.format("{own}"), who="lead", check=lambda body: body["id"] == "de"),
    *catalogues.pinned("oe_engbrief_brief", PINNED, 404),
]
EMPTY = [
    Case(f"no {name}", f"{ROOT}/{{shared}}/{name}", check=lambda body: body["total"] == 0 and body["limit"] == 0)
    for name in ("concept", "programme")
]
EMPTY += [
    Case("no gates", ROOT + "/{shared}/gates", check=lambda body: body["total"] == 0),
    Case("no brief to specify", SPECIFICATION.format("{shared}"), expect=404),
    Case(
        "no brief to specify, German", SPECIFICATION.format("{shared}"), expect=404, headers={"Accept-Language": "de"}
    ),
]

#: A project apart, for the requirements and the gates, which are rows of other modules.
APART = "9d000000-0000-4000-8000-000000000001"
SET = "9d000000-0000-4000-8000-000000000002"
ITEM = "9d000000-0000-4000-8000-0000000001{:02}"


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.projects["apart"] = APART
    world.objects["written"] = world.objects.pop("shared")
    await world.fill("oe_requirements_set", id=SET, project_id=APART, name="Pflichtenheft")
    for number, (entity, more) in enumerate(
        (
            ('Außenwand "Süd"\n', {"rationale": "«Ü» \U0001f3d7 \x7f", "unit": "W/(m²·K)", "constraint_value": "0.24"}),
            ("Tür", {"originator": "Bauherr", "phase": "design"}),
        )
    ):
        row = {"attribute": "U", "constraint_type": "equals", "category": "general", "priority": "must"}
        await world.fill(
            "oe_requirements_item",
            id=ITEM.format(9 - number),
            requirement_set_id=SET,
            entity=entity,
            status="open",
            **{**row, **more},
        )
    pinned = await brief(world, "apart")
    del world.projects["apart"]
    sql = "UPDATE oe_engbrief_brief SET requirement_set_id = $2 WHERE id = $1"
    await world.db.execute(sql, pinned, SET)
    for number in (1, 2):
        await world.fill(
            "oe_engbrief_issue",
            project_id=APART,
            brief_id=pinned,
            version_no=number,
            title=f"Ausgabe {number} «Ü»",
            issued_at=START.replace(day=number, microsecond=120 * (number - 1)),
            issued_by=world.people["ann"] if number == 1 else None,
            document_id=SET if number == 2 else None,
            requirements_hash="0" * 64,
            requirement_count=number,
        )
    await world.fill(
        "oe_governance_model",
        project_id=APART,
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )
    for order, code, values in (
        (2, "brief_to_concept", {"target_date": "2026-05-01T08:00"}),
        (1, "strategy_to_brief", {"status": "passed", "schedule_activity_id": SET}),
        (3, "own_gate", {}),
        (0, "old_gate", {"historic": True}),
    ):
        await world.fill(
            "oe_governance_gate",
            project_id=APART,
            catalogue_id="neutral",
            code=code,
            sort_order=order,
            **{"status": "open", **values},
        )


async def leave(world: World) -> None:
    tables = ("oe_engbrief_issue", "oe_engbrief_brief", "oe_governance_gate", "oe_governance_model")
    await world.db.execute("DELETE FROM oe_requirements_item WHERE requirement_set_id = $1", SET)
    await world.clear_apart(APART, *tables, "oe_requirements_set")


def pinned_to(**pin: Any):
    async def change(world: World) -> None:
        for name, value in pin.items():
            await world.db.execute(f"UPDATE oe_governance_model SET {name} = $2 WHERE project_id = $1", APART, value)

    return change


async def issued_as_it_is(world: World) -> None:
    """The newest issue gets the hash that Python counts for the requirements of now."""
    from types import SimpleNamespace

    from app.modules.engineering_brief.service import _requirement_dict, requirements_hash

    rows = await world.db.fetch("SELECT * FROM oe_requirements_item WHERE requirement_set_id = $1", SET)
    now = requirements_hash([_requirement_dict(SimpleNamespace(**dict(row))) for row in rows])
    sql = "UPDATE oe_engbrief_issue SET requirements_hash = $2 WHERE project_id = $1 AND version_no = 2"
    await world.db.execute(sql, APART, now)


async def requirement_changed(world: World) -> None:
    await world.db.execute("UPDATE oe_requirements_item SET status = 'verified' WHERE id = $1", ITEM.format(9))


async def none_left(world: World) -> None:
    await world.db.execute("UPDATE oe_engbrief_brief SET requirement_set_id = NULL WHERE project_id = $1", APART)


GATES, TOLD = ROOT + "/{written}/gates", SPECIFICATION.format("{written}")
CASES += [
    Case("gates", GATES, check=lambda b: [g["code"] for g in b["items"]] == [*LABELLED, "own_gate"]),
    Case("gates, German", GATES, headers={"Accept-Language": "de"}),
    Case("gates, stranger", GATES, who="stranger", expect=404),
    Case("gates of a project without", ROOT + "/{mine}/gates", check=lambda b: b["items"] == []),
    Case("gates of a model that is gone", GATES, before=pinned_to(catalogue_version=99)),
    Case("gates of a model of a company", GATES, expect=0, by="python", before=pinned_to(catalogue_source="tenant")),
    Case("specification, stale", TOLD, check=lambda b: b["stale"] is True and b["detail"] == "stale_since_v2"),
    Case(
        "specification, current",
        TOLD,
        before=issued_as_it_is,
        check=lambda b: b["current"] is True and b["detail"] == "v2" and b["requirement_count"] == 2,
    ),
    Case("specification, changed since", TOLD, before=requirement_changed, check=lambda b: b["stale"] is True),
    Case("specification without requirements", TOLD, before=none_left, check=lambda b: b["requirement_count"] == 0),
    Case("specification, viewer", TOLD, who="viewer"),
    Case("specification, stranger", TOLD, who="stranger", expect=404),
    Case("nothing specified", SPECIFICATION.format("{mine}"), check=lambda b: b["detail"] == "not_issued"),
]
