"""Staffing: the staffing models a project can pin, the one it has pinned and the handovers between fills."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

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
            made = await world.add(
                "oe_staffing_handover",
                from_fill_id=fill,
                to_position_id=position,
                overlap_days=days,
                scope=scope,
                status=status,
                created_at=START + timedelta(minutes=at),
                **of,
            )
            if at == 0:
                world.objects[f"handover_{project}"] = made
    await seed_states(world)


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


def fixed(name: str) -> str:
    """The same id each time the rows are made, for the general cases keep the one they have read."""
    return str(uuid5(NAMESPACE_URL, f"compare/staffing/{name}"))


async def seed_states(world: World) -> None:
    """Records the writes ask for: no case reads them back in a list it counts."""
    # Every plan starts as a draft, as the standard cases of each project need it. A case about another
    # state sets it itself, and only in "mine", which no standard case writes to.
    for project in ("shared", "own", "company", "foreign", "archived", "mine"):
        of = {"project_id": world.projects[project]}
        plan = await world.db.fetchval("SELECT id FROM oe_staffing_plan WHERE project_id = $1", of["project_id"])
        if plan is None:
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
        for name in ("giver", "taker", "spare"):
            world.objects[f"{name}_{project}"] = await world.add(
                "oe_staffing_position",
                id=fixed(f"{name} {project}"),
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
                sort_order=1,
                **of,
            )
        for name, state in (("fill", "proposed"), ("confirmed", "confirmed")):
            world.objects[f"{name}_{project}"] = await world.add(
                "oe_staffing_fill",
                id=fixed(f"{name} {project}"),
                position_id=world.objects[f"giver_{project}"],
                from_date=date(2026, 1, 1),
                fte_share=1,
                status=state,
                **of,
            )
        if project in ("own", "company", "mine"):
            world.objects[f"handover_{project}"] = await world.add(
                "oe_staffing_handover",
                from_fill_id=world.objects[f"fill_{project}"],
                to_position_id=world.objects[f"taker_{project}"],
                overlap_days=5,
                scope="Ausbau",
                status="planned",
                **of,
            )


def planned(status: str) -> Any:
    """The state the plan of "mine" is in when the case is asked."""

    async def before(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_staffing_plan SET status = $1 WHERE project_id = $2", status, world.projects["mine"]
        )

    return before


IN_REVIEW = {"who": "ann", "before": planned("in_review")}
APPROVED = {"who": "ann", "before": planned("approved")}
BODY = {f"POST {ROOT}/{{project_id}}/handovers": {"from_fill_id": "{fill}", "to_position_id": "{taker}"}}

GERMAN = {"Accept-Language": "de"}
UNKNOWN = "00000000-0000-4000-8000-000000000000"
HANDOVER = "oe_staffing_handover"
NOTED = "INSERT oe_activity_log"


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("leaves", {})
    # "lead" is in no team of the shared project.
    how.setdefault("who", "manager" if "{shared}" in path else "lead")
    return Case(f"{method} {name}", path, method=method, expect=expect, body=body, **how)


def body(project: str, **over: object) -> dict[str, object]:
    return {"from_fill_id": f"{{fill_{project}}}", "to_position_id": f"{{taker_{project}}}", **over}


def creations() -> list[Case]:
    path = f"{ROOT}/{{shared}}/handovers"
    new = {"leaves": {f"INSERT {HANDOVER}": 1, NOTED: 1}}
    full = body(
        "shared",
        overlap_days=10,
        scope="  Übergabe  ",
    )
    return [
        write("POST", "handover", path, 201, full, **new),
        write("POST", "handover, the least", path, 201, body("shared"), **new),
        write("POST", "handover, twice", path, 201, full, again=201, leaves={f"INSERT {HANDOVER}": 2}),
        write("POST", "handover to the giver", path, 422, body("shared", to_position_id="{giver_shared}")),
        write(
            "POST",
            "handover to the giver, German",
            path,
            422,
            body("shared", to_position_id="{giver_shared}"),
            headers=GERMAN,
        ),
        write("POST", "handover, unknown fill", path, 404, body("shared", from_fill_id=UNKNOWN)),
        write("POST", "handover, fill of another project", path, 404, body("shared", from_fill_id="{fill_own}")),
        write("POST", "handover, unknown position", path, 404, body("shared", to_position_id=UNKNOWN)),
        write(
            "POST",
            "handover, position of another project",
            path,
            404,
            body("shared", to_position_id="{taker_foreign}"),
        ),
        write("POST", "handover, plan in review", f"{ROOT}/{{mine}}/handovers", 409, body("mine"), **IN_REVIEW),
        write(
            "POST",
            "handover, approved plan",
            f"{ROOT}/{{mine}}/handovers",
            201,
            body("mine"),
            **APPROVED,
            by="python",
            leaves=None,
        ),
        write("POST", "handover, no plan", f"{ROOT}/{{mine}}/handovers", 404, body("shared"), who="ann", before=planned("draft")),
        write("POST", "handover, too many days", path, 422, body("shared", overlap_days=3651), by="python"),
        write("POST", "handover, unknown field", path, 422, body("shared", status="done"), by="python"),
        write("POST", "handover, a foreign project", f"{ROOT}/{{foreign}}/handovers", 404, body("foreign")),
        write("POST", "handover, a viewer", path, 403, body("shared"), who="viewer"),
        write("POST", "handover, no sign-in", path, 401, body("shared"), who=None),
    ]


def changes() -> list[Case]:
    mine = f"{ROOT}/{{mine}}/handovers/{{handover_mine}}"
    open_path = f"{ROOT}/{{shared}}/handovers/{{handover_shared}}"
    once = {"leaves": {f"UPDATE {HANDOVER}": 1, NOTED: 1}}
    return [
        write("PATCH", "handover", open_path, 200, {"overlap_days": 9, "scope": " neu ", "status": "done"}, **once),
        write("PATCH", "handover, nothing", open_path, 200, {}, leaves={NOTED: 1}),
        write("PATCH", "handover, the same", open_path, 200, {"status": "planned"}, leaves={NOTED: 1}),
        write("PATCH", "handover, twice", open_path, 200, {"status": "done"}, again=200,
              leaves={f"UPDATE {HANDOVER}": 1, NOTED: 2}),  # fmt: skip
        write("PATCH", "handover, a null", open_path, 422, {"status": None, "overlap_days": None}),
        write("PATCH", "handover, a null, German", open_path, 422, {"scope": None}, headers=GERMAN),
        write("PATCH", "handover, unknown", f"{ROOT}/{{shared}}/handovers/{UNKNOWN}", 404, {"status": "done"}),
        write(
            "PATCH",
            "handover of another project",
            f"{ROOT}/{{shared}}/handovers/{{handover_own}}",
            404,
            {"status": "done"},
        ),
        write("PATCH", "handover, plan in review", mine, 409, {"status": "done"}, **IN_REVIEW),
        write("PATCH", "handover, approved plan", mine, 200, {"status": "done"}, **APPROVED, by="python", leaves=None),
        write("PATCH", "handover, bad status", open_path, 422, {"status": "lost"}, by="python"),
        write("PATCH", "handover, a viewer", open_path, 403, {}, who="viewer"),
    ]


def removals(what: str, segment: str, table: str, row: str, **taken: Any) -> list[Case]:
    path = f"{ROOT}/{{shared}}/{segment}/{{{row}_shared}}"
    gone = {"leaves": {f"DELETE {table}": 1, NOTED: 1}}
    return [
        write("DELETE", what, path, 204, **gone, **taken),
        write("DELETE", f"{what}, twice", path, 204, again=404, **gone),
        write("DELETE", f"{what}, unknown", f"{ROOT}/{{shared}}/{segment}/{UNKNOWN}", 404),
        write("DELETE", f"{what}, unknown, German", f"{ROOT}/{{shared}}/{segment}/{UNKNOWN}", 404, headers=GERMAN),
        write("DELETE", f"{what} of another project", f"{ROOT}/{{shared}}/{segment}/{{{row}_own}}", 404),
        write("DELETE", f"{what}, plan in review", f"{ROOT}/{{mine}}/{segment}/{{{row}_mine}}", 409, **IN_REVIEW),
        write("DELETE", f"{what}, a foreign project", f"{ROOT}/{{foreign}}/{segment}/{{{row}_foreign}}", 404),
        write("DELETE", f"{what}, a viewer", path, 403, who="viewer"),
    ]


WRITES = [
    *creations(),
    *changes(),
    write(
        "DELETE",
        "handover",
        f"{ROOT}/{{shared}}/handovers/{{handover_shared}}",
        204,
        leaves={f"DELETE {HANDOVER}": 1, NOTED: 1},
    ),
    write("DELETE", "handover, unknown", f"{ROOT}/{{shared}}/handovers/{UNKNOWN}", 404),
    write("DELETE", "handover of another project", f"{ROOT}/{{shared}}/handovers/{{handover_own}}", 404),
    write("DELETE", "handover, plan in review", f"{ROOT}/{{mine}}/handovers/{{handover_mine}}", 409, **IN_REVIEW),
    write(
        "DELETE",
        "handover, approved plan",
        f"{ROOT}/{{mine}}/handovers/{{handover_mine}}",
        204,
        **APPROVED,
        by="python",
        leaves=None,
    ),
    write("DELETE", "handover, a viewer", f"{ROOT}/{{shared}}/handovers/{{handover_shared}}", 403, who="viewer"),
    *removals("fill", "fills", "oe_staffing_fill", "fill"),
    write("DELETE", "confirmed fill", f"{ROOT}/{{shared}}/fills/{{confirmed_shared}}", 409),
    *removals("position", "positions", "oe_staffing_position", "spare"),
    write("DELETE", "position with fills", f"{ROOT}/{{shared}}/positions/{{giver_shared}}", 409),
    write(
        "DELETE",
        "position, approved plan",
        f"{ROOT}/{{mine}}/positions/{{spare_mine}}",
        204,
        **APPROVED,
        by="python",
        leaves=None,
    ),
]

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
    *WRITES,
    # Last, for it takes the plan of "mine" away.
    *catalogues.pinned("oe_staffing_plan", f"{ROOT}/{{}}/catalogue", 404),
]
EMPTY = [
    Case("no handovers", PATH, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0}),
    Case("only what the code brings", CATALOGUES, check=lambda body: body["total"] == 4),
]
