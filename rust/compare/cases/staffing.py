"""Staffing: the staffing models a project can pin, the one it has pinned and the handovers between fills."""

from datetime import UTC, date, datetime, timedelta

import catalogues
from kit import Case, World

TABLES = [
    "oe_staffing_handover",
    "oe_staffing_fill",
    "oe_staffing_position",
    "oe_staffing_plan",
    *catalogues.TABLES,
]
CATALOGUES = "/api/v1/staffing/catalogues"
ROOT = "/api/v1/staffing/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
PATH = f"{ROOT}/{{shared}}/handovers"


async def seed(world: World) -> None:
    await catalogues.seed(world, "staffing_model", "ca7a0006-0000-4000-8000-00000000000{}")
    for project, rows in (
        ("shared", ((14, "Übergabe Rohbau", "planned"), (0, "", "done"))),
        ("foreign", ((3, "x", "planned"),)),
        *((project, ()) for project in ("own", "company", "archived", "mine")),
    ):
        of = {"project_id": world.projects[project]}
        plan = await world.add(
            "oe_staffing_plan",
            catalogue_id="neutral",
            catalogue_source="shipped",
            catalogue_version=1,
            status="draft",
            requires_accommodation=False,
            approval_source="",
            bound_snapshot="{}",
            version=1,
            **of,
        )
        position = await world.add(
            "oe_staffing_position",
            plan_id=plan,
            role_code="site_manager",
            organisation="owner",
            phase="build",
            custom_label="",
            title="",
            fte=1,
            headcount=1,
            key_role=False,
            handover_role=True,
            status="open",
            notes="",
            sort_order=0,
            **of,
        )
        fill = await world.add(
            "oe_staffing_fill", position_id=position, from_date=date(2026, 1, 1), fte_share=1, status="proposed", **of
        )
        for at, (days, scope, status) in enumerate(rows):
            await world.add(
                "oe_staffing_handover",
                from_fill_id=fill,
                to_position_id=position,
                overlap_days=days,
                scope=scope,
                status=status,
                created_at=START + timedelta(minutes=at),
                **of,
            )


#: No other case file has a governance model in this project.
MODEL = "oe_governance_model"
MINE = f"{ROOT}/{{mine}}/catalogue"


async def arrive(world: World) -> None:
    await world.fill(
        MODEL,
        project_id=world.projects["mine"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {MODEL} WHERE project_id = $1", world.projects["mine"])


def resolvable(some: bool) -> object:
    return lambda body: any(option["resolvable"] for option in body["required_before_options"]) == some


CASES = [
    Case("catalogue with a governance model", MINE, check=resolvable(True)),
    Case("catalogue without a governance model", f"{ROOT}/{{shared}}/catalogue", check=resolvable(False)),
    Case("catalogue of a foreign project", f"{ROOT}/{{foreign}}/catalogue", who="lead", expect=404),
    Case("catalogue, no governance version", MINE, before=catalogues.pin(MODEL, version=99), check=resolvable(False)),
    Case("catalogue, an unknown model", MINE, before=catalogues.pin(MODEL, code="nothing"), check=resolvable(False)),
    Case("catalogue, a model of a pack", MINE, before=catalogues.pin(MODEL, source="pack"), by="python"),
    Case("catalogue, the governance model again", MINE, before=catalogues.pin(MODEL), check=resolvable(True)),
    Case("handovers", PATH, check=lambda body: body["total"] == 2 and body["items"][0]["overlap_days"] == 14),
    Case("handovers of an own project", f"{ROOT}/{{own}}/handovers", who="lead"),
    Case("handovers of a foreign project", f"{ROOT}/{{foreign}}/handovers", who="lead", expect=404),
    *catalogues.listed(CATALOGUES, 4),
    *catalogues.pinned("oe_staffing_plan", f"{ROOT}/{{}}/catalogue", 404),
]
EMPTY = [
    Case("no handovers", PATH, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0}),
    Case("only what the code brings", CATALOGUES, check=lambda body: body["total"] == 4),
]
