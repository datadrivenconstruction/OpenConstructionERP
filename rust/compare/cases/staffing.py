"""Staffing: the staffing models a project can pin, the one it has pinned, the handovers between fills, trips and leave."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import catalogues
from kit import Case, Reader, World

TABLES = [
    "oe_staffing_travel",
    "oe_staffing_leave",
    "oe_staffing_file",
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
            "oe_staffing_fill",
            position_id=position,
            from_date=date(2026, 1, 1),
            fte_share=1,
            status="proposed",
            **of,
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
    await world.fill(
        "oe_governance_area",
        id=AREA,
        project_id=world.projects["mine"],
        code="resources",
        owner_user_id=world.people["ann"],
        deputy_user_id=world.people["admin"],
    )
    for at, (to_phase, day) in enumerate((("construction", "2026-07-10"), ("tender", "2026-09-10"))):
        await world.fill(
            "oe_governance_gate",
            project_id=world.projects["mine"],
            catalogue_id="neutral",
            code=("award_to_construction", "detail_to_tender")[at],
            from_phase=("award", "detail")[at],
            to_phase=to_phase,
            sort_order=at,
            target_date=day,
        )
    await world.fill(
        "oe_teams_roster_member",
        id=ROSTERED,
        project_id=world.projects["shared"],
        user_id=world.people["manager"],
        display_name="Kranführer",
    )
    for project, project_id in world.projects.items():
        if f"member_{project}" in world.objects:
            await world.fill(
                "oe_teams_roster_member",
                id=world.objects[f"member_{project}"],
                project_id=project_id,
                display_name="Polier",
            )


async def leave(world: World) -> None:
    members = [row for name, row in world.objects.items() if name.startswith("member_")]
    for row in (ROSTERED, *members):
        await world.db.execute("DELETE FROM oe_teams_roster_member WHERE id = $1", row)
    for table in ("oe_governance_gate", "oe_governance_area", MODEL):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", world.projects["mine"])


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
        # The row itself is there only while these cases run, see `arrive`.
        world.objects[f"member_{project}"] = fixed(f"member {project}")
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
        await seed_people(world, project, plan)


#: Who leads somebody in every project. Ann leads too, but an editor does not hold the permission.
LEADERS = ("manager", "lead", "clerk", "admin", "superuser", "ann")


async def seed_people(world: World, project: str, plan: str) -> None:
    """Personnel files: one of a person with running assignments, and in "shared" and "mine" some others."""
    of = {"project_id": world.projects[project]}
    record = world.objects

    async def person(leaders: tuple[str, ...], state: str = "confirmed", **values: Any) -> str:
        # Only who the person is asks for the entry of the roster, which would show in the lists of other modules.
        member, status = (
            values.pop("member", None) or str(uuid4()),
            values.pop("status", "active"),
        )
        for at, leader in enumerate(leaders):
            position = await world.add(
                "oe_staffing_position",
                plan_id=plan,
                role_code="site_manager",
                organisation="owner",
                phase="execution",
                custom_label="",
                title="",
                fte=1,
                headcount=1,
                key_role=at == 0,
                required_before="construction_start" if at == 0 else None,
                handover_role=False,
                owner_user_id=world.people[leader],
                status="open",
                notes="",
                sort_order=9,
                **of,
            )
            await world.add(
                "oe_staffing_fill",
                position_id=position,
                roster_member_id=member,
                from_date=date(2026, 1, 1),
                fte_share=Decimal("0.1"),
                status=state,
                **of,
            )
        return await world.add(
            "oe_staffing_file",
            roster_member_id=member,
            employer_organisation="",
            employment_basis="employee",
            nationality_required=False,
            lawful_basis="contract",
            status=status,
            hold_rationale="",
            activity_counts="{}",
            **of,
        )

    async def trip(file: str, kind: str, depart: date, **values: Any) -> str:
        row = {
            "from_place": "Köln",
            "to_place": "Graz",
            "booking_ref": "",
            "currency": "",
            "status": "planned",
        }
        return await world.add(
            "oe_staffing_travel",
            personnel_file_id=file,
            kind=kind,
            depart_date=depart,
            **row | values,
            **of,
        )

    async def leave_of(file: str, kind: str, first: date, last: date, **values: Any) -> str:
        row = {"status": "requested"} | values
        return await world.add(
            "oe_staffing_leave",
            personnel_file_id=file,
            leave_type=kind,
            from_date=first,
            to_date=last,
            **row,
            **of,
        )

    file = await person(LEADERS)
    record[f"file_id_{project}"] = file
    record[f"travel_id_{project}"] = await trip(
        file,
        "mobilisation",
        date(2026, 3, 1),
        return_date=date(2026, 3, 9),
        cost=Decimal("120.5"),
        currency="EUR",
    )
    record[f"leave_id_{project}"] = await leave_of(file, "annual", date(2026, 7, 1), date(2026, 7, 14))
    if project not in ("shared", "mine"):
        return
    record[f"booked_{project}"] = await trip(file, "rotation", date(2026, 5, 1), status="booked")
    record[f"gone_{project}"] = await trip(file, "business", date(2026, 5, 2), status="cancelled")
    record[f"approved_{project}"] = await leave_of(
        file,
        "sick",
        date(2026, 8, 1),
        date(2026, 8, 2),
        status="approved",
        approved_by=world.people["manager"],
        approved_at=START,
    )
    record[f"taken_{project}"] = await leave_of(file, "other", date(2026, 1, 1), date(2026, 1, 1), status="taken")
    record[f"erased_{project}"] = await person(("manager",), "ended", status="anonymised")
    record[f"left_{project}"] = await person(("manager",), "ended")
    record[f"nobody_{project}"] = await person(("ben",))
    # Somebody runs this person now, so the manager of an assignment that has ended no longer does. The
    # proposed one relates nobody.
    record[f"proposed_{project}"] = await person(("manager",), "proposed")
    if project == "shared":
        record["self_shared"] = await person(("manager",), member=ROSTERED)


ROSTERED = "57aff000-0000-4000-8000-000000000001"
AREA = "57aff000-0000-4000-8000-000000000002"


def planned(status: str) -> Any:
    """The state the plan of "mine" is in when the case is asked."""

    async def before(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_staffing_plan SET status = $1 WHERE project_id = $2",
            status,
            world.projects["mine"],
        )

    return before


IN_REVIEW = {"who": "ann", "before": planned("in_review")}
APPROVED = {"who": "ann", "before": planned("approved")}
BODY = {
    f"POST {ROOT}/{{project_id}}/handovers": {
        "from_fill_id": "{fill}",
        "to_position_id": "{taker}",
    },
    f"PATCH {ROOT}/{{project_id}}/plan": {"requires_accommodation": True},
    f"POST {ROOT}/{{project_id}}/positions": {"role_code": "scheduler", "phase": "execution"},
    f"PATCH {ROOT}/{{project_id}}/positions/{{position_id}}": {"title": "Los 2"},
    f"POST {ROOT}/{{project_id}}/positions/{{position_id}}/status": {"status": "recruiting"},
    f"POST {ROOT}/{{project_id}}/positions/{{position_id}}/fills": {
        "roster_member_id": "{member}",
        "from_date": "2026-11-01",
    },
}

OF_FILE = f"{ROOT}/{{project_id}}/personnel-files/{{file_id}}"
BODY |= {
    f"POST {OF_FILE}/travel": {"kind": "business", "depart_date": "2026-06-01"},
    f"PATCH {OF_FILE}/travel/{{travel_id}}": {"to_place": "Wien"},
    f"POST {OF_FILE}/travel/{{travel_id}}/status": {"status": "booked"},
    f"POST {OF_FILE}/leave": {
        "leave_type": "sick",
        "from_date": "2026-10-01",
        "to_date": "2026-10-02",
    },
    f"PATCH {OF_FILE}/leave/{{leave_id}}": {"to_date": "2026-07-10"},
    f"POST {OF_FILE}/leave/{{leave_id}}/status": {"status": "approved"},
}
READERS = dict.fromkeys(
    (
        *(key for key in BODY if "personnel-files" in key),
        f"DELETE {OF_FILE}/travel/{{travel_id}}",
        f"DELETE {OF_FILE}/leave/{{leave_id}}",
    ),
    Reader(("manager", "lead", "clerk", "superuser"), by="rust"),
)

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
    return {
        "from_fill_id": f"{{fill_{project}}}",
        "to_position_id": f"{{taker_{project}}}",
        **over,
    }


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
        write(
            "POST",
            "handover, twice",
            path,
            201,
            full,
            again=201,
            leaves={f"INSERT {HANDOVER}": 2, NOTED: 2},
        ),
        write(
            "POST",
            "handover to the giver",
            path,
            422,
            body("shared", to_position_id="{giver_shared}"),
        ),
        write(
            "POST",
            "handover to the giver, German",
            path,
            422,
            body("shared", to_position_id="{giver_shared}"),
            headers=GERMAN,
        ),
        write(
            "POST",
            "handover, unknown fill",
            path,
            404,
            body("shared", from_fill_id=UNKNOWN),
        ),
        write(
            "POST",
            "handover, fill of another project",
            path,
            404,
            body("shared", from_fill_id="{fill_own}"),
        ),
        write(
            "POST",
            "handover, unknown position",
            path,
            404,
            body("shared", to_position_id=UNKNOWN),
        ),
        write(
            "POST",
            "handover, position of another project",
            path,
            404,
            body("shared", to_position_id="{taker_foreign}"),
        ),
        write(
            "POST",
            "handover, plan in review",
            f"{ROOT}/{{mine}}/handovers",
            409,
            body("mine"),
            **IN_REVIEW,
        ),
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
        write(
            "POST",
            "handover, no plan",
            f"{ROOT}/{{mine}}/handovers",
            404,
            body("shared"),
            who="ann",
            before=planned("draft"),
        ),
        write(
            "POST",
            "handover, too many days",
            path,
            422,
            body("shared", overlap_days=3651),
            by="python",
        ),
        write(
            "POST",
            "handover, unknown field",
            path,
            422,
            body("shared", status="done"),
            by="python",
        ),
        write(
            "POST",
            "handover, a foreign project",
            f"{ROOT}/{{foreign}}/handovers",
            404,
            body("foreign"),
        ),
        write("POST", "handover, a viewer", path, 403, body("shared"), who="viewer"),
        write("POST", "handover, no sign-in", path, 401, body("shared"), who=None),
    ]


def changes() -> list[Case]:
    mine = f"{ROOT}/{{mine}}/handovers/{{handover_mine}}"
    open_path = f"{ROOT}/{{shared}}/handovers/{{handover_shared}}"
    once = {"leaves": {f"UPDATE {HANDOVER}": 1, NOTED: 1}}
    return [
        write(
            "PATCH",
            "handover",
            open_path,
            200,
            {"overlap_days": 9, "scope": " neu ", "status": "done"},
            **once,
        ),
        write("PATCH", "handover, nothing", open_path, 200, {}, leaves={NOTED: 1}),
        write(
            "PATCH",
            "handover, the same",
            open_path,
            200,
            {"status": "planned"},
            leaves={NOTED: 1},
        ),
        write(
            "PATCH",
            "handover, twice",
            open_path,
            200,
            {"status": "done"},
            again=200,
            leaves={f"UPDATE {HANDOVER}": 1, NOTED: 2},
        ),  # fmt: skip
        write(
            "PATCH",
            "handover, a null",
            open_path,
            422,
            {"status": None, "overlap_days": None},
        ),
        write(
            "PATCH",
            "handover, a null, German",
            open_path,
            422,
            {"scope": None},
            headers=GERMAN,
        ),
        write(
            "PATCH",
            "handover, unknown",
            f"{ROOT}/{{shared}}/handovers/{UNKNOWN}",
            404,
            {"status": "done"},
        ),
        write(
            "PATCH",
            "handover of another project",
            f"{ROOT}/{{shared}}/handovers/{{handover_own}}",
            404,
            {"status": "done"},
        ),
        write(
            "PATCH",
            "handover, plan in review",
            mine,
            409,
            {"status": "done"},
            **IN_REVIEW,
        ),
        write(
            "PATCH",
            "handover, approved plan",
            mine,
            200,
            {"status": "done"},
            **APPROVED,
            by="python",
            leaves=None,
        ),
        write(
            "PATCH",
            "handover, bad status",
            open_path,
            422,
            {"status": "lost"},
            by="python",
        ),
        write("PATCH", "handover, a viewer", open_path, 403, {}, who="viewer"),
    ]


def removals(what: str, segment: str, table: str, row: str, **taken: Any) -> list[Case]:
    path = f"{ROOT}/{{shared}}/{segment}/{{{row}_shared}}"
    gone = {"leaves": {f"DELETE {table}": 1, NOTED: 1}}
    return [
        write("DELETE", what, path, 204, **gone, **taken),
        write("DELETE", f"{what}, twice", path, 204, again=404, **gone),
        write("DELETE", f"{what}, unknown", f"{ROOT}/{{shared}}/{segment}/{UNKNOWN}", 404),
        write(
            "DELETE",
            f"{what}, unknown, German",
            f"{ROOT}/{{shared}}/{segment}/{UNKNOWN}",
            404,
            headers=GERMAN,
        ),
        write(
            "DELETE",
            f"{what} of another project",
            f"{ROOT}/{{shared}}/{segment}/{{{row}_own}}",
            404,
        ),
        write(
            "DELETE",
            f"{what}, plan in review",
            f"{ROOT}/{{mine}}/{segment}/{{{row}_mine}}",
            409,
            **IN_REVIEW,
        ),
        write(
            "DELETE",
            f"{what}, a foreign project",
            f"{ROOT}/{{foreign}}/{segment}/{{{row}_foreign}}",
            404,
        ),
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
    write(
        "DELETE",
        "handover of another project",
        f"{ROOT}/{{shared}}/handovers/{{handover_own}}",
        404,
    ),
    write(
        "DELETE",
        "handover, plan in review",
        f"{ROOT}/{{mine}}/handovers/{{handover_mine}}",
        409,
        **IN_REVIEW,
    ),
    write(
        "DELETE",
        "handover, approved plan",
        f"{ROOT}/{{mine}}/handovers/{{handover_mine}}",
        204,
        **APPROVED,
        by="python",
        leaves=None,
    ),
    write(
        "DELETE",
        "handover, a viewer",
        f"{ROOT}/{{shared}}/handovers/{{handover_shared}}",
        403,
        who="viewer",
    ),
    *removals("fill", "fills", "oe_staffing_fill", "fill"),
    write("DELETE", "confirmed fill", f"{ROOT}/{{shared}}/fills/{{confirmed_shared}}", 409),
    *removals("position", "positions", "oe_staffing_position", "spare"),
    write(
        "DELETE",
        "position with fills",
        f"{ROOT}/{{shared}}/positions/{{giver_shared}}",
        409,
    ),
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

TRAVEL, LEAVE = "oe_staffing_travel", "oe_staffing_leave"
FILES = f"{ROOT}/{{shared}}/personnel-files"
OWN_FILE = f"{FILES}/{{file_id_shared}}"
IN_MINE = f"{ROOT}/{{mine}}/personnel-files"


def guarded(method: str, what: str, tail: str, body: object, of: str) -> list[Case]:
    """Who may not, and records that are not there. `tail` follows the file, `of` names the record in it."""

    def asked(name: str, file: str, expect: int, **how: Any) -> Case:
        return write(method, f"{what}, {name}", f"{FILES}/{file}/{tail}", expect, body, **how)

    own = "{file_id_shared}"
    cases = [
        asked("an editor", own, 403, who="ann"),
        asked("a viewer, German", own, 403, who="viewer", headers=GERMAN),
        asked("no sign-in", own, 401, who=None),
        asked("the own file", "{self_shared}", 403),
        asked("somebody else's person", "{nobody_shared}", 403),
        asked("a proposed assignment", "{proposed_shared}", 403),
        asked("unknown file", UNKNOWN, 404),
        asked("file of another project", "{file_id_own}", 404),
        write(
            method,
            f"{what}, a foreign project",
            f"{ROOT}/{{foreign}}/personnel-files/{{file_id_foreign}}/{tail}",
            404,
            body,
        ),
    ]
    if of:
        cases += [
            write(
                method,
                f"{what}, unknown",
                f"{OWN_FILE}/{tail.replace(of, UNKNOWN)}",
                404,
                body,
            ),
            write(
                method,
                f"{what}, unknown, German",
                f"{OWN_FILE}/{tail.replace(of, UNKNOWN)}",
                404,
                body,
                headers=GERMAN,
            ),
            asked("of another file", "{left_shared}", 404),
        ]
    return cases


def trips() -> list[Case]:
    new, one = f"{OWN_FILE}/travel", f"{OWN_FILE}/travel/{{travel_id_shared}}"
    least = {"kind": "business", "depart_date": "2026-06-01"}
    priced = {**least, "cost": "12.5", "currency": "EUR"}
    made, changed = (
        {"leaves": {f"INSERT {TRAVEL}": 1, NOTED: 1}},
        {"leaves": {f"UPDATE {TRAVEL}": 1, NOTED: 1}},
    )
    full = {
        "kind": "demobilisation",
        "from_place": " Graz ",
        "to_place": "Köln",
        "depart_date": "2026-06-01",
        "return_date": "2026-06-01",
        "booking_ref": "AB 1",
        "cost": 120,
        "currency": "CHF",
    }
    moved = {"leaves": {f"UPDATE {TRAVEL}": 1, NOTED: 2}}
    return [
        write("POST", "trip", new, 201, full, **made),
        write("POST", "trip, the least", new, 201, least, **made),
        write("POST", "trip with cents", new, 201, {**priced, "cost": "12.500"}, **made, check=lambda body: body["cost"] == "12.500"),
        write("POST", "trip, no cost", new, 201, {**least, "cost": "", "return_date": None}, **made),
        write("POST", "trip, twice", new, 201, priced, again=201, leaves={f"INSERT {TRAVEL}": 2, NOTED: 2}),
        write("POST", "trip of somebody who has left", f"{FILES}/{{left_shared}}/travel", 201, least, **made),
        write("POST", "trip of somebody erased", f"{FILES}/{{erased_shared}}/travel", 409, least),
        write("POST", "trip, parts of a cent", new, 422, {**priced, "cost": "1.005"}),
        write("POST", "trip, a cost below zero", new, 422, {**priced, "cost": "-1"}),
        write("POST", "trip, a cost too high", new, 422, {**priced, "cost": "1000000000000"}),
        write("POST", "trip, no currency", new, 422, {**least, "cost": "0"}),
        write("POST", "trip, no currency, German", new, 422, {**least, "cost": "0"}, headers=GERMAN),
        write("POST", "trip, no such currency", new, 422, {**priced, "currency": "E1"}),
        write("POST", "trip, back before it starts", new, 422, {**least, "return_date": "2026-05-31"}),
        write("POST", "trip for the deputy of the area", f"{IN_MINE}/{{nobody_mine}}/travel", 201, least, who="admin", **made),
        write("POST", "trip for an owner who holds no right", f"{IN_MINE}/{{left_mine}}/travel", 403, least, who="ann"),
        write("POST", "trip, a float", new, 422, {**priced, "cost": 1.5}, by="python"),
        write("POST", "trip, unknown kind", new, 422, {**least, "kind": "holiday"}, by="python"),
        write("POST", "trip, a status", new, 422, {**least, "status": "done"}, by="python"),
        *guarded("POST", "trip", "travel", least, ""),
        write("PATCH", "trip", one, 200, {"to_place": " Wien ", "cost": "99", "return_date": None}, **changed),
        write("PATCH", "trip, every field", one, 200, full, **changed),
        write("PATCH", "trip, nothing", one, 200, {}, check=lambda body: body["cost"] == "120.50", leaves={NOTED: 1}),
        write("PATCH", "trip, the same", one, 200, {"cost": "120.5", "kind": "mobilisation"}, check=lambda body: body["cost"] == "120.5", leaves={NOTED: 1}),
        write("PATCH", "trip, no cost", one, 200, {"cost": None, "currency": ""}, **changed),
        write("PATCH", "trip, nulls", one, 422, {"kind": None, "currency": None, "cost": None}),
        write("PATCH", "trip, no currency for the cost", one, 422, {"currency": ""}),
        write("PATCH", "trip, back before it starts", one, 422, {"depart_date": "2026-03-10"}),
        write("PATCH", "trip, a status", one, 422, {"status": "done"}, by="python"),
        *guarded("PATCH", "trip", "travel/{travel_id_shared}", {"to_place": "x"}, "{travel_id_shared}"),
        write("POST", "trip booked", f"{one}/status", 200, {"status": "booked"}, **moved),
        write("POST", "trip booked, twice", f"{one}/status", 200, {"status": "booked"}, again=409, **moved),
        write("POST", "trip done", f"{OWN_FILE}/travel/{{booked_shared}}/status", 200, {"status": "done"}, **moved),
        write("POST", "trip cancelled", f"{one}/status", 200, {"status": "cancelled"}, **moved),
        write("POST", "trip, no state", f"{one}/status", 200, {"status": ""}, leaves={NOTED: 1}),
        write("POST", "trip done too early", f"{one}/status", 409, {"status": "done"}),
        write("POST", "trip, unknown state", f"{one}/status", 409, {"status": "lost"}, headers=GERMAN),
        write("POST", "trip cancelled before", f"{OWN_FILE}/travel/{{gone_shared}}/status", 409, {"status": "booked"}),
        write("POST", "trip, a state too long", f"{one}/status", 422, {"status": "x" * 21}, by="python"),
        *guarded("POST", "trip booked", "travel/{travel_id_shared}/status", {"status": "booked"}, "{travel_id_shared}"),
        write("DELETE", "trip", one, 204, leaves={f"DELETE {TRAVEL}": 1, NOTED: 1}),
        write("DELETE", "trip, twice", one, 204, again=404, leaves={f"DELETE {TRAVEL}": 1, NOTED: 1}),
        *guarded("DELETE", "trip", "travel/{travel_id_shared}", None, "{travel_id_shared}"),
    ]  # fmt: skip


def absences() -> list[Case]:
    new, one = f"{OWN_FILE}/leave", f"{OWN_FILE}/leave/{{leave_id_shared}}"
    asked = {"leave_type": "annual", "from_date": "2026-10-01", "to_date": "2026-10-10"}
    made, changed = (
        {"leaves": {f"INSERT {LEAVE}": 1, NOTED: 1}},
        {"leaves": {f"UPDATE {LEAVE}": 1, NOTED: 1}},
    )
    moved = {"leaves": {f"UPDATE {LEAVE}": 1, NOTED: 2}}

    def over(first: str, last: str) -> dict[str, str]:
        return {**asked, "from_date": first, "to_date": last}

    def warned(of: str | None) -> Any:
        return lambda body: [row["detail"] for row in body["warnings"]] == ([of] if of else [])

    return [
        write("POST", "leave", new, 201, asked, **made, check=warned(None)),
        write("POST", "leave over the mobilisation", new, 201, over("2026-03-01", "2026-03-01"), **made, check=warned("mobilisation")),
        write("POST", "leave over a gate", f"{IN_MINE}/{{file_id_mine}}/leave", 201, over("2026-07-10", "2026-09-30"), who="admin", **made, check=warned("2026-07-10")),
        write("POST", "leave over another gate", f"{IN_MINE}/{{file_id_mine}}/leave", 201, over("2026-09-01", "2026-09-30"), who="admin", **made, check=warned(None)),
        write("POST", "leave over both", f"{IN_MINE}/{{file_id_mine}}/leave", 201, over("2026-02-01", "2026-09-30"), who="admin", **made, check=warned("mobilisation")),
        write("POST", "leave, twice", new, 201, asked, again=201, leaves={f"INSERT {LEAVE}": 2, NOTED: 2}),
        write("POST", "leave, unknown type", new, 422, {**asked, "leave_type": "moon"}),
        write("POST", "leave, unknown type, German", new, 422, {**asked, "leave_type": "moon"}, headers=GERMAN),
        write("POST", "leave, ends before it starts", new, 422, over("2026-10-02", "2026-10-01")),
        write("POST", "leave of somebody erased", f"{FILES}/{{erased_shared}}/leave", 409, asked),
        write("POST", "leave, a type in capitals", new, 422, {**asked, "leave_type": "Annual"}, by="python"),
        write("POST", "leave, a reason", new, 422, {**asked, "reason": "x"}, by="python"),
        *guarded("POST", "leave", "leave", asked, ""),
        write("PATCH", "leave", one, 200, {"leave_type": "unpaid", "from_date": "2026-07-02", "to_date": "2026-07-02"}, **changed),
        write("PATCH", "leave, nothing", one, 200, {}, leaves={NOTED: 1}),
        write("PATCH", "leave, the same", one, 200, {"leave_type": "annual", "to_date": "2026-07-14"}, leaves={NOTED: 1}),
        write("PATCH", "leave, nulls", one, 422, {"to_date": None, "from_date": None}),
        write("PATCH", "leave, unknown type", one, 422, {"leave_type": "moon"}),
        write("PATCH", "leave, ends before it starts", one, 422, {"to_date": "2026-06-30"}),
        write("PATCH", "leave that is approved", f"{OWN_FILE}/leave/{{approved_shared}}", 409, {"to_date": "2026-08-03"}),
        *guarded("PATCH", "leave", "leave/{leave_id_shared}", {"to_date": "2026-07-20"}, "{leave_id_shared}"),
        write("POST", "leave approved", f"{one}/status", 200, {"status": "approved"}, leaves={f"UPDATE {LEAVE}": 2, NOTED: 2}),
        write("POST", "leave cancelled", f"{one}/status", 200, {"status": "cancelled"}, **moved),
        write("POST", "approved leave taken", f"{OWN_FILE}/leave/{{approved_shared}}/status", 200, {"status": "taken"}, **moved, check=lambda body: body["approved_at"] == "2026-03-04T05:06:07+00:00"),
        write("POST", "leave taken too early", f"{one}/status", 409, {"status": "taken"}),
        write("POST", "leave, no state", f"{one}/status", 409, {"status": ""}),
        write("POST", "leave taken before", f"{OWN_FILE}/leave/{{taken_shared}}/status", 409, {"status": "approved"}, headers=GERMAN),
        write("POST", "leave, the same state", f"{one}/status", 409, {"status": "requested"}),
        *guarded("POST", "leave approved", "leave/{leave_id_shared}/status", {"status": "approved"}, "{leave_id_shared}"),
        write("DELETE", "leave", one, 204, leaves={f"DELETE {LEAVE}": 1, NOTED: 1}),
        write("DELETE", "leave, twice", one, 204, again=404, leaves={f"DELETE {LEAVE}": 1, NOTED: 1}),
        *guarded("DELETE", "leave", "leave/{leave_id_shared}", None, "{leave_id_shared}"),
    ]  # fmt: skip


def plans() -> list[Case]:
    shared, mine = f"{ROOT}/{{shared}}/plan", f"{ROOT}/{{mine}}/plan"
    changed = {"leaves": {"UPDATE oe_staffing_plan": 1, NOTED: 1}}
    draft = {"who": "ann", "before": planned("draft")}

    def flags(**expected: bool) -> Any:
        return lambda body: all(body["can"][name]["allowed"] is value for name, value in expected.items())

    return [
        Case("plan", shared, check=lambda body: body["status"] == "draft" and body["gates_in_use"] is False),
        Case("plan with gates", mine, check=lambda body: body["gates_in_use"] is True, **draft),
        Case("plan for a viewer", shared, who="viewer", check=flags(edit=False, manage=False)),
        Case("plan in review", mine, check=flags(edit=False, approve=False), **IN_REVIEW),
        Case("plan that is approved", mine, check=flags(edit=True), **APPROVED),
        Case("plan of an own project", f"{ROOT}/{{own}}/plan", who="lead"),
        Case("plan of a foreign project", f"{ROOT}/{{foreign}}/plan", who="lead", expect=404),
        Case("plan of an unknown project", f"{ROOT}/{UNKNOWN}/plan", expect=404),
        Case("plan, no sign-in", shared, who=None, expect=401),
        write("PATCH", "plan", shared, 200, {"requires_accommodation": True}, **changed),
        write("PATCH", "plan, both settings", shared, 200, {"requires_accommodation": True, "commissioning_date": "2027-03-01"}, **changed),
        write("PATCH", "plan, nothing", shared, 200, {}),
        write("PATCH", "plan, the same", shared, 200, {"requires_accommodation": False, "commissioning_date": None}),
        write("PATCH", "plan, twice", shared, 200, {"commissioning_date": "2027-03-01"}, again=200, **changed),
        write("PATCH", "plan, a setting cannot be empty", shared, 422, {"requires_accommodation": None}),
        write("PATCH", "plan, a setting cannot be empty, German", shared, 422, {"requires_accommodation": None}, headers=GERMAN),
        write("PATCH", "plan, no such day", shared, 422, {"commissioning_date": "2027-02-30"}, by="python"),
        write("PATCH", "plan, unknown field", shared, 422, {"status": "binding"}, by="python"),
        write("PATCH", "plan in review", mine, 409, {"requires_accommodation": True}, **IN_REVIEW),
        write("PATCH", "plan in review, nothing changes", mine, 200, {}, **IN_REVIEW),
        write("PATCH", "approved plan", mine, 200, {"requires_accommodation": True}, **APPROVED, by="python", leaves=None),
        write("PATCH", "plan of a foreign project", f"{ROOT}/{{foreign}}/plan", 404, {"requires_accommodation": True}),
        write("PATCH", "plan, a viewer", shared, 403, {"requires_accommodation": True}, who="viewer"),
    ]  # fmt: skip


def positions() -> list[Case]:
    shared, mine = f"{ROOT}/{{shared}}/positions", f"{ROOT}/{{mine}}/positions"
    giver, moved = f"{shared}/{{giver_shared}}", f"{shared}/{{giver_shared}}/status"
    made = {"leaves": {"INSERT oe_staffing_position": 1, NOTED: 1}}
    saved = {"leaves": {"UPDATE oe_staffing_position": 1, NOTED: 1}}
    filled = {"leaves": {"INSERT oe_staffing_fill": 1, NOTED: 1}}
    ended = {"leaves": {"UPDATE oe_staffing_fill": 2, NOTED: 2}}
    plain = {"role_code": "scheduler", "phase": "execution"}
    dated = {
        **plain,
        "fte": "0.5",
        "headcount": 2,
        "title": " Bauzeit ",
        "entry_date": "2026-09-01",
        "exit_date": "2027-03-31",
        "recruiting_channel": "agency",
        "sort_order": 3,
    }
    lead = {"role_code": "site_manager", "phase": "execution"}
    fits = {"phase": "execution", "organisation": "owner_site_supervision"}
    man = {"roster_member_id": ROSTERED, "from_date": "2026-11-01"}
    proposed, fills = f"{shared}/{{giver_shared}}/fills", f"{ROOT}/{{shared}}/fills"
    return [
        Case("positions", shared, check=lambda body: body["total"] == len(body["items"]) > 3),
        Case("positions for a viewer", shared, who="viewer"),
        Case("positions of an area lead", mine, who="ann"),
        Case("positions, plan in review", mine, **IN_REVIEW),
        Case("positions of an own project", f"{ROOT}/{{own}}/positions", who="lead"),
        Case("positions of a foreign project", f"{ROOT}/{{foreign}}/positions", who="lead", expect=404),
        Case("positions, no sign-in", shared, who=None, expect=401),
        Case("org chart", f"{ROOT}/{{shared}}/org-chart", check=lambda body: len(body["phases"]) > 0),
        Case("org chart for a viewer", f"{ROOT}/{{shared}}/org-chart", who="viewer"),
        Case("org chart of an area lead", f"{ROOT}/{{mine}}/org-chart", who="ann"),
        Case("org chart of an own project", f"{ROOT}/{{own}}/org-chart", who="lead"),
        Case("org chart of a foreign project", f"{ROOT}/{{foreign}}/org-chart", who="lead", expect=404),
        Case("org chart, no sign-in", f"{ROOT}/{{shared}}/org-chart", who=None, expect=401),
        write("POST", "position", shared, 201, plain, **made),
        write("POST", "position with dates", shared, 201, dated, **made),
        write("POST", "position, a gate role", shared, 201, lead, **made),
        write("POST", "position, an editor keeps the defaults", mine, 201, lead, who="ann", before=planned("draft"), **made),
        write("POST", "position, an editor changes a gate field", mine, 403, {**lead, "key_role": False}, who="ann", before=planned("draft")),
        write("POST", "position, custom without a label", shared, 422, {"role_code": "custom", "phase": "execution"}),
        write("POST", "position, unknown role", shared, 422, {**plain, "role_code": "astronaut"}),
        write("POST", "position, wrong phase", shared, 422, {**plain, "phase": "operation"}),
        write("POST", "position, unknown organisation", shared, 422, {**plain, "organisation": "nobody"}),
        write("POST", "position, too much time", shared, 422, {**plain, "fte": "1.5"}),
        write("POST", "position, too precise, German", shared, 422, {**plain, "fte": "0.125"}, headers=GERMAN),
        write("POST", "position, exit first", shared, 422, {**plain, "entry_date": "2026-09-01", "exit_date": "2026-08-01"}),
        write("POST", "position, no phase", shared, 422, {"role_code": "scheduler"}, by="python"),
        write("POST", "position, unknown field", shared, 422, {**plain, "status": "open"}, by="python"),
        write("POST", "position, plan in review", mine, 409, plain, **IN_REVIEW),
        write("POST", "position, a foreign project", f"{ROOT}/{{foreign}}/positions", 404, plain),
        write("POST", "position, a viewer", shared, 403, plain, who="viewer"),
        write("PATCH", "position", giver, 200, {**fits, "title": "Los 2", "fte": "0.8"}, **saved),
        write("PATCH", "position, a gate field", giver, 200, {**fits, "required_before": "construction_start"}, **saved),
        write("PATCH", "position, the seeded phase does not fit", giver, 422, {"title": "Los 2"}),
        write("PATCH", "position, derived status", giver, 422, {"status": "filled"}),
        write("PATCH", "position, unknown", f"{shared}/{UNKNOWN}", 404, {"title": "x"}),
        write("PATCH", "position of another project", f"{shared}/{{giver_own}}", 404, {"title": "x"}),
        write("PATCH", "position, plan in review", f"{mine}/{{giver_mine}}", 409, fits, **IN_REVIEW),
        write("PATCH", "position, a foreign project", f"{ROOT}/{{foreign}}/positions/{{giver_foreign}}", 404, {}),
        write("PATCH", "position, a viewer", giver, 403, {}, who="viewer"),
        write("POST", "position status", moved, 200, {"status": "recruiting"}, **saved),
        write("POST", "position status, twice", moved, 200, {"status": "on_hold"}, again=409, **saved),
        write("POST", "position status, no move", moved, 409, {"status": "open"}),
        write("POST", "position status, derived", moved, 422, {"status": "filled"}),
        write("POST", "position status, no such state", moved, 409, {"status": "gone"}),
        write("POST", "position status, nothing sent", moved, 422, {}, by="python"),
        write("POST", "position status, unknown", f"{shared}/{UNKNOWN}/status", 404, {"status": "recruiting"}),
        write("POST", "position status of another project", f"{shared}/{{giver_own}}/status", 404, {"status": "recruiting"}),
        write("POST", "position status, plan in review", f"{mine}/{{giver_mine}}/status", 409, {"status": "recruiting"}, **IN_REVIEW),
        write("POST", "position status, a viewer", moved, 403, {"status": "recruiting"}, who="viewer"),
        write("POST", "fill", proposed, 201, man, **filled),
        write("POST", "fill with an end", proposed, 201, {**man, "fte_share": "0.4", "to_date": "2027-01-31"}, **filled),
        write("POST", "fill, no share", proposed, 422, {**man, "fte_share": "0"}),
        write("POST", "fill, ends first", proposed, 422, {**man, "to_date": "2026-10-01"}),
        write("POST", "fill, nobody of the roster", proposed, 404, {**man, "roster_member_id": UNKNOWN}),
        write("POST", "fill, unknown position", f"{shared}/{UNKNOWN}/fills", 404, man),
        write("POST", "fill, position of another project", f"{shared}/{{giver_own}}/fills", 404, man),
        write("POST", "fill, no person", proposed, 422, {"from_date": "2026-11-01"}, by="python"),
        write("POST", "fill, plan in review", f"{mine}/{{giver_mine}}/fills", 409, man, **IN_REVIEW),
        write("POST", "fill, a viewer", proposed, 403, man, who="viewer"),
        write("POST", "fill ends", f"{fills}/{{confirmed_shared}}/end", 200, **ended),
        write("POST", "fill ends twice", f"{fills}/{{confirmed_shared}}/end", 200, again=409, **ended),
        write("POST", "fill ends, not confirmed", f"{fills}/{{fill_shared}}/end", 409),
        write("POST", "fill ends, unknown", f"{fills}/{UNKNOWN}/end", 404),
        write("POST", "fill of another project ends", f"{fills}/{{confirmed_own}}/end", 404),
        write("POST", "fill ends, plan in review", f"{ROOT}/{{mine}}/fills/{{confirmed_mine}}/end", 409, **IN_REVIEW),
        write("POST", "fill ends, a viewer", f"{fills}/{{confirmed_shared}}/end", 403, who="viewer"),
    ]  # fmt: skip


CASES = [
    # First: cases below leave another catalogue pinned.
    *plans(),
    *positions(),
    *trips(),
    *absences(),
    Case("catalogue with a governance model", MINE, check=resolvable(True)),
    Case(
        "catalogue without a governance model",
        f"{ROOT}/{{shared}}/catalogue",
        check=resolvable(False),
    ),
    Case(
        "catalogue of a foreign project",
        f"{ROOT}/{{foreign}}/catalogue",
        who="lead",
        expect=404,
    ),
    Case(
        "catalogue, no governance version",
        MINE,
        before=catalogues.pin(MODEL, version=99),
        check=resolvable(False),
    ),
    Case(
        "catalogue, an unknown model",
        MINE,
        before=catalogues.pin(MODEL, code="nothing"),
        check=resolvable(False),
    ),
    Case(
        "catalogue, a model of a pack",
        MINE,
        before=catalogues.pin(MODEL, source="pack"),
        by="python",
    ),
    Case(
        "catalogue, the governance model again",
        MINE,
        before=catalogues.pin(MODEL),
        check=resolvable(True),
    ),
    Case(
        "handovers",
        PATH,
        check=lambda body: body["total"] == 2 and body["items"][0]["overlap_days"] == 14,
    ),
    Case("handovers of an own project", f"{ROOT}/{{own}}/handovers", who="lead"),
    Case(
        "handovers of a foreign project",
        f"{ROOT}/{{foreign}}/handovers",
        who="lead",
        expect=404,
    ),
    *catalogues.listed(CATALOGUES, 4),
    *WRITES,
    # Last, for it takes the plan of "mine" away.
    *catalogues.pinned("oe_staffing_plan", f"{ROOT}/{{}}/catalogue", 404),
]
EMPTY = [
    Case(
        "no handovers",
        PATH,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0},
    ),
    Case("only what the code brings", CATALOGUES, check=lambda body: body["total"] == 4),
]
