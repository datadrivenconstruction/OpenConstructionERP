"""Staffing: the staffing models a project can pin, the handovers between fills, personnel files, trips and leave."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import catalogues
from kit import Case, Reader, World

TABLES = [
    # Of the teams module: named here so that a general case can copy the person it proposes.
    "oe_teams_roster_member",
    "oe_staffing_travel",
    "oe_staffing_document",
    "oe_credentials_credential",
    "oe_accommodation_booking",
    "oe_accommodation_room",
    "oe_accommodation_accommodation",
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
    for member, project, name in (
        (NEWCOMER, "shared", "Maurerin"),
        (IDLE, "shared", "Vermesser"),
        (IDLE_MINE, "mine", "Polier"),
        *(
            (fixed(f"newcomer {other}"), other, "Maurerin")
            for other in ("own", "company", "foreign", "archived", "mine")
        ),
    ):
        await world.fill("oe_teams_roster_member", id=member, project_id=world.projects[project], display_name=name)


async def leave(world: World) -> None:
    await unrecord(world)
    newcomers = [fixed(f"newcomer {other}") for other in ("own", "company", "foreign", "archived", "mine")]
    for member in (ROSTERED, NEWCOMER, IDLE, IDLE_MINE, *newcomers):
        await world.db.execute("DELETE FROM oe_teams_roster_member WHERE id = $1", member)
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
    # The person a general case proposes: `arrive` adds the row, and each other project gets a copy of it.
    world.objects["member_shared"] = ROSTERED
    world.objects["newcomer_shared"] = NEWCOMER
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
        await seed_people(world, project, plan)


#: Name, kind, days the record still holds, its state, and what the document says. No state: no record.
PAPERS: tuple[tuple[str, str, int | None, str, dict[str, Any]], ...] = (
    ("document", "employment_contract", 10, "active", {"recorded_by": "clerk"}),
    ("expired", "safety_training", -3, "active", {}),
    ("checked", "passport", 75, "active", {"verified_by": "manager", "number_last4": "4711"}),
    ("bare", "professional_licence", None, "", {}),
    ("stopped", "occupational_health_certificate", 200, "suspended", {"fit_for_role": "yes"}),
    ("waived", "visa", None, "", {"waived": True, "waiver_rationale": "EU"}),
)


def house(project: str) -> tuple[str, str, str]:
    return fixed(f"house {project}"), fixed(f"room {project}"), fixed(f"stay {project}")


async def records(world: World) -> None:
    """Documents, their validity records and a bed for the person of the main file of three projects."""
    for project in ("shared", "own", "mine"):
        first = world.objects[f"document_id_{project}"]
        if await world.db.fetchval("SELECT 1 FROM oe_staffing_document WHERE id = $1", first):
            continue
        of = {"project_id": world.projects[project]}
        for _name, kind, days, state, values in PAPERS:
            credential = None
            if state:
                credential = await world.add(
                    "oe_credentials_credential",
                    id=fixed(f"record {kind} {project}"),
                    holder_name="Kranführer",
                    holder_kind="person",
                    credential_type=kind,
                    notify_days_before=30,
                    status=state,
                    issued_at=date(2025, 6, 1),
                    valid_until=None if days is None else datetime.now(UTC).date() + timedelta(days=days),
                    **of,
                )
            row = {"waived": False, "waiver_rationale": ""} | values
            for who in ("recorded_by", "verified_by"):
                if who in row:
                    row[who] = world.people[row[who]]
            if "verified_by" in row:
                row["verified_at"] = START
            await world.add(
                "oe_staffing_document",
                id=fixed(f"{kind} {project}"),
                personnel_file_id=world.objects[f"file_id_{project}"],
                document_kind=kind,
                credential_id=credential,
                **row,
                **of,
            )
        hall, room, stay = house(project)
        await world.fill("oe_accommodation_accommodation", id=hall, project_id=of["project_id"], name="Lager Nord")
        await world.fill("oe_accommodation_room", id=room, accommodation_id=hall, label="B 12")
        await world.fill(
            "oe_accommodation_booking",
            id=stay,
            room_id=room,
            roster_member_id=world.objects[f"member_id_{project}"],
            check_in=date(2025, 12, 1) if project == "shared" else date(2026, 2, 1),
            status="reserved",
        )


async def unrecord(world: World) -> None:
    for project in ("shared", "own", "mine"):
        hall, room, stay = house(project)
        for table, row in (("booking", stay), ("room", room), ("accommodation", hall)):
            await world.db.execute(f"DELETE FROM oe_accommodation_{table} WHERE id = $1", row)
        for _name, kind, *_ in PAPERS:
            await world.db.execute("DELETE FROM oe_staffing_document WHERE id = $1", fixed(f"{kind} {project}"))
            await world.db.execute(
                "DELETE FROM oe_credentials_credential WHERE id = $1", fixed(f"record {kind} {project}")
            )


def with_records(*hooks: Any) -> Any:
    async def before(world: World) -> None:
        await records(world)
        for hook in hooks:
            await hook(world)

    return before


#: Who leads somebody in every project. Ann leads too, but an editor does not hold the permission.
LEADERS = ("manager", "lead", "clerk", "admin", "superuser", "ann")


async def seed_people(world: World, project: str, plan: str) -> None:
    """Personnel files: one of a person with running assignments, and in "shared" and "mine" some others."""
    of = {"project_id": world.projects[project]}
    record = world.objects

    async def person(leaders: tuple[str, ...], state: str = "confirmed", **values: Any) -> str:
        filed = values.pop("filed", True)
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
        if not filed:
            return ""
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

    main = str(uuid4())
    file = await person(LEADERS, member=main)
    record[f"file_id_{project}"] = file
    # The documents themselves are added by `records`, for other modules count what a seed brings.
    record[f"document_id_{project}"] = fixed(f"employment_contract {project}")
    # No document of this kind yet.
    record[f"document_kind_{project}"] = "site_induction"
    record[f"member_id_{project}"] = main
    record[f"travel_id_{project}"] = await trip(
        file,
        "mobilisation",
        date(2026, 3, 1),
        return_date=date(2026, 3, 9),
        cost=Decimal("120.5"),
        currency="EUR",
    )
    record[f"leave_id_{project}"] = await leave_of(file, "annual", date(2026, 7, 1), date(2026, 7, 14))
    record[f"ended_{project}"] = await person(LEADERS, status="ended")
    record[f"held_{project}"] = await person(LEADERS, status="retention_hold")
    # A document somebody else recorded and nobody has checked.
    signed = await person(LEADERS)
    record[f"signed_{project}"] = signed
    record[f"paper_{project}"] = await world.add(
        "oe_staffing_document",
        id=fixed(f"paper {project}"),
        personnel_file_id=signed,
        document_kind="passport",
        credential_id=str(uuid4()),
        waived=False,
        waiver_rationale="",
        **of,
    )
    if project != "shared":
        record[f"newcomer_{project}"] = fixed(f"newcomer {project}")
        await person(LEADERS, member=record[f"newcomer_{project}"], filed=False)
    if project not in ("shared", "mine"):
        return
    for name, kind, *_ in PAPERS[1:]:
        record[f"{name}_{project}"] = fixed(f"{kind} {project}")
    if project == "shared":
        await person(LEADERS, member=NEWCOMER, filed=False)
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
#: People of the roster without a file: one on the plan, one on no position.
NEWCOMER = "57aff000-0000-4000-8000-000000000003"
IDLE = "57aff000-0000-4000-8000-000000000004"
IDLE_MINE = "57aff000-0000-4000-8000-000000000005"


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

FILE_BODIES = {
    f"POST {ROOT}/{{project_id}}/personnel-files": {"roster_member_id": "{newcomer}"},
    f"PATCH {OF_FILE}": {"employer_organisation": "Bau GmbH"},
    f"POST {OF_FILE}/hold": {"rationale": "Klage"},
    f"POST {OF_FILE}/documents/{{document_kind}}/waive": {"rationale": "Vor Ort"},
}
BODY |= FILE_BODIES
# A transition starts from its own state: the general cases ask it of a file that is in it.
BASE = {
    f"POST {OF_FILE}/hold": f"{ROOT}/{{project_id}}/personnel-files/{{ended}}/hold",
    f"POST {OF_FILE}/release": f"{ROOT}/{{project_id}}/personnel-files/{{held}}/release",
    f"POST {OF_FILE}/documents/{{document_id}}/verify": (
        f"{ROOT}/{{project_id}}/personnel-files/{{signed}}/documents/{{paper}}/verify"
    ),
}
READERS |= dict.fromkeys(
    (
        *FILE_BODIES,
        f"POST {OF_FILE}/end",
        f"POST {OF_FILE}/release",
        f"POST {OF_FILE}/documents/{{document_id}}/verify",
    ),
    Reader(("manager", "lead", "clerk", "superuser"), by="rust"),
)

TRAVEL, LEAVE = "oe_staffing_travel", "oe_staffing_leave"
FILES = f"{ROOT}/{{shared}}/personnel-files"
OWN_FILE = f"{FILES}/{{file_id_shared}}"
IN_MINE = f"{ROOT}/{{mine}}/personnel-files"


def guarded(method: str, what: str, tail: str, body: object, of: str) -> list[Case]:
    """Who may not, and records that are not there. `tail` follows the file, `of` names the record in it."""

    def asked(name: str, file: str, expect: int, **how: Any) -> Case:
        return write(method, f"{what}, {name}", f"{FILES}/{file}/{tail}".rstrip("/"), expect, body, **how)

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
    cases = [replace(case, path=case.path.rstrip("/")) for case in cases]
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


PERSONNEL, DOCUMENT = "oe_staffing_file", "oe_staffing_document"


def filed(name: str, status: str) -> Any:
    """The state the file is in when the case is asked."""

    async def before(world: World) -> None:
        await world.db.execute(f"UPDATE {PERSONNEL} SET status = $1 WHERE id = $2", status, world.objects[name])

    return before


def lodging(project: str) -> Any:
    async def before(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_staffing_plan SET requires_accommodation = TRUE WHERE project_id = $1",
            world.projects[project],
        )

    return before


async def assignment_ends(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_staffing_fill SET to_date = $1 WHERE roster_member_id = "
        f"(SELECT roster_member_id FROM {PERSONNEL} WHERE id = $2)",
        date(2026, 3, 5),
        world.objects["file_id_mine"],
    )


def lists() -> list[Case]:
    shown: list[Case] = []
    for name, tail in (("personnel files", "personnel-files"), ("compliance", "compliance"), ("upcoming", "upcoming")):
        path = f"{ROOT}/{{shared}}/{tail}"
        shown += [
            Case(name, path, who="manager", before=records),
            Case(f"{name}, an editor", path),
            Case(f"{name}, a viewer", path, who="viewer"),
            Case(f"{name}, an admin, German", path, who="admin", headers=GERMAN),
            Case(f"{name} of the area", f"{ROOT}/{{mine}}/{tail}", who="admin", before=records),
            Case(f"{name} of a foreign project", f"{ROOT}/{{foreign}}/{tail}", who="lead", expect=404),
        ]
    coming = f"{ROOT}/{{shared}}/upcoming"
    shown += [
        Case("upcoming, one day", f"{coming}?days=1", who="manager", before=records),
        Case(
            "upcoming, a year",
            f"{coming}?days=365",
            who="manager",
            before=records,
            check=lambda body: len(body["expiring"]) >= 4,
        ),
        Case("upcoming, no day", f"{coming}?days=0", who="manager", expect=422, by="python"),
        Case("upcoming, too far", f"{coming}?days=366", who="manager", expect=422, by="python"),
        Case("upcoming, no number", f"{coming}?days=soon", who="manager", expect=422, by="python"),
    ]
    return shown


def lifecycle() -> list[Case]:
    noted = {f"UPDATE {PERSONNEL}": 1, NOTED: 1}
    # One statement a step, as Python writes them.
    closed, moved = ({f"UPDATE {PERSONNEL}": steps, NOTED: 2} for steps in (3, 2))
    made = {"leaves": {f"INSERT {PERSONNEL}": 1, NOTED: 1}}
    new = {"roster_member_id": "{newcomer_shared}"}
    full = {
        **new,
        "employer_organisation": "  Bau GmbH  ",
        "employment_basis": "posted_worker",
        "nationality_required": True,
        "lawful_basis": "legitimate_interest",
    }
    erased = f"{FILES}/{{erased_shared}}"
    change = {
        "employer_organisation": "  Gerüstbau  ",
        "employment_basis": "posted_worker",
        "nationality_required": True,
        "lawful_basis": "legal_obligation",
    }
    ends, holds, frees = f"{OWN_FILE}/end", f"{OWN_FILE}/hold", f"{OWN_FILE}/release"
    why = {"rationale": "  Klage anhängig  "}
    active = {"before": filed("file_id_shared", "active")}
    ended = {"before": filed("file_id_shared", "ended")}
    held = {"before": filed("file_id_shared", "retention_hold")}
    return [
        write("POST", "file", FILES, 201, full, **made),
        write("POST", "file, the least", FILES, 201, new, again=409, **made),
        write("POST", "file, there already", FILES, 403, {"roster_member_id": ROSTERED}),
        write("POST", "file of somebody else's person", FILES, 403, {"roster_member_id": IDLE}),
        write("POST", "file, an editor", FILES, 403, new, who="ann"),
        write("POST", "file, a viewer", FILES, 403, new, who="viewer"),
        write("POST", "file, nobody of the roster", FILES, 404, {"roster_member_id": UNKNOWN}),
        write("POST", "file, roster of another project", FILES, 404, {"roster_member_id": IDLE_MINE}, headers=GERMAN),
        write("POST", "file, no person", FILES, 422, {}, by="python"),
        write("POST", "file, unknown basis", FILES, 422, {**new, "employment_basis": "guest"}, by="python"),
        write("POST", "file, a foreign project", f"{ROOT}/{{foreign}}/personnel-files", 404, new),
        write("POST", "file by the area", IN_MINE, 201, {"roster_member_id": IDLE_MINE}, who="admin", **made),
        write("PATCH", "file", OWN_FILE, 200, change, leaves=noted),
        write("PATCH", "file, nothing sent", OWN_FILE, 200, {}, leaves={NOTED: 1}),
        write("PATCH", "file, a null", OWN_FILE, 422, {"employer_organisation": None}, headers=GERMAN),
        write("PATCH", "file, nulls", OWN_FILE, 422, {"lawful_basis": None, "employment_basis": None}),
        write("PATCH", "file, unknown field", OWN_FILE, 422, {"status": "ended"}, by="python"),
        write("PATCH", "file, anonymised", erased, 409, change),
        # The whole view, as opening the file would show it.
        write(
            "PATCH",
            "file with its records",
            f"{IN_MINE}/{{file_id_mine}}",
            200,
            {},
            who="admin",
            before=records,
            leaves={NOTED: 1},
        ),
        write(
            "PATCH",
            "file, no bed on the first day",
            f"{IN_MINE}/{{file_id_mine}}",
            200,
            {},
            before=with_records(lodging("mine")),
            who="admin",
            leaves={NOTED: 1},
        ),
        write("PATCH", "file, a bed", OWN_FILE, 200, {}, before=with_records(lodging("shared")), leaves={NOTED: 1}),
        write(
            "PATCH",
            "file, home after the assignment",
            f"{IN_MINE}/{{file_id_mine}}",
            200,
            {},
            before=with_records(assignment_ends),
            who="admin",
            headers=GERMAN,
            leaves={NOTED: 1},
        ),
        *guarded("PATCH", "file", "", {}, ""),
        write("POST", "file ends", ends, 200, again=409, leaves=closed, **active),
        write("POST", "file ends, ended", f"{FILES}/{{ended_shared}}/end", 409, headers=GERMAN),
        *guarded("POST", "file ends", "end", None, ""),
        write("POST", "file held", holds, 200, why, leaves=moved, **ended),
        write("POST", "file held twice", holds, 200, why, again=409, leaves=moved, **ended),
        write("POST", "file held, running", holds, 409, why, **active),
        write("POST", "file held, no reason", holds, 422, {"rationale": "   "}, by="python"),
        write("POST", "file held, nothing sent", holds, 422, {}, by="python"),
        *guarded("POST", "file held", "hold", why, ""),
        write("POST", "file released", frees, 200, again=409, leaves=moved, **held),
        write("POST", "file released, not held", frees, 409, **ended),
        write("POST", "file released, German", frees, 409, headers=GERMAN, **active),
        *guarded("POST", "file released", "release", None, ""),
    ]


def papers() -> list[Case]:
    noted = {f"UPDATE {DOCUMENT}": 1, NOTED: 1}
    added = {f"INSERT {DOCUMENT}": 1, f"UPDATE {DOCUMENT}": 1, NOTED: 1}
    verify = f"{OWN_FILE}/documents/{{document_id_shared}}/verify"
    waive = f"{OWN_FILE}/documents/site_induction/waive"
    why = {"rationale": "  Vor Ort erfolgt  "}
    of = f"{OWN_FILE}/documents"
    cases = [
        write("POST", "document verified", verify, 200, again=409, leaves=noted),
        write("POST", "document verified by its recorder", verify, 409, who="clerk"),
        write("POST", "document verified already", f"{of}/{{checked_shared}}/verify", 409),
        write("POST", "document without validity", f"{of}/{{bare_shared}}/verify", 409, headers=GERMAN),
        write("POST", "document expired verified", f"{of}/{{expired_shared}}/verify", 200, leaves=noted),
        *guarded("POST", "document verified", f"documents/{UNKNOWN}/verify", None, ""),
        write("POST", "document of another file", f"{of}/{{document_id_own}}/verify", 404),
        write("POST", "document waived", waive, 200, why, again=409, leaves=added),
        write("POST", "document with a record waived", f"{of}/safety_training/waive", 200, why, leaves=noted),
        write("POST", "document waived already", f"{of}/visa/waive", 409, why),
        write("POST", "document of no kind", f"{of}/diploma/waive", 422, why, headers=GERMAN),
        write("POST", "document waived, no reason", waive, 422, {"rationale": " "}, by="python"),
        write("POST", "document waived, anonymised", f"{FILES}/{{erased_shared}}/documents/visa/waive", 409, why),
        *guarded("POST", "document waived", "documents/visa/waive", why, ""),
    ]
    return [replace(case, before=records) for case in cases]


#: The key roles of the neutral model that a plan must hold besides the site manager it has.
KEY_ROLES = (
    "project_director",
    "project_manager",
    "design_manager",
    "cost_manager",
    "contract_manager",
    "hse_manager",
    "commissioning_manager",
    "operator_plant_manager",
)


async def complete(world: World) -> None:
    """The plan of "own" with nothing left to find: a project without gates, so it can be submitted."""
    project = world.projects["own"]
    await world.db.execute(
        "UPDATE oe_staffing_plan SET status = 'draft', commissioning_date = $2 WHERE project_id = $1",
        project,
        date(2027, 1, 1),
    )
    await world.db.execute("UPDATE oe_staffing_position SET handover_role = FALSE WHERE project_id = $1", project)
    plan = await world.db.fetchval("SELECT id FROM oe_staffing_plan WHERE project_id = $1", project)
    for role in KEY_ROLES:
        await world.fill(
            "oe_staffing_position",
            id=fixed(f"key {role}"),
            project_id=project,
            plan_id=plan,
            role_code=role,
            organisation="owner",
            phase="execution",
            custom_label="",
            title="",
            fte=1,
            headcount=1,
            entry_date=date(2026, 6, 1),
            key_role=True,
            handover_role=False,
            status="open",
            notes="",
            sort_order=2,
        )


async def twice_booked(world: World) -> None:
    """One person of "own" confirmed twice over the same days, and a handover role nobody hands over."""
    project = world.projects["own"]
    for at, share in enumerate(("0.6", "0.75")):
        await world.fill(
            "oe_staffing_fill",
            id=fixed(f"double {at}"),
            project_id=project,
            position_id=world.objects[("giver_own", "taker_own")[at]],
            roster_member_id=world.objects["member_id_own"],
            from_date=date(2026, 2, 1 + at),
            fte_share=Decimal(share),
            status="confirmed",
        )
    await world.db.execute(
        "UPDATE oe_staffing_position SET handover_role = TRUE, exit_date = $2, entry_date = $3 WHERE id = $1",
        world.objects["spare_own"],
        date(2026, 3, 1),
        date(2026, 4, 1),
    )


async def keys_at_gates(world: World) -> None:
    """Key positions of "mine": one a gate asks for, one no phase can ask for."""
    await planned("draft")(world)
    for name, tag in (("giver_mine", "construction_start"), ("taker_mine", "never_enabled")):
        await world.db.execute(
            "UPDATE oe_staffing_position SET key_role = TRUE, required_before = $2 WHERE id = $1",
            world.objects[name],
            tag,
        )


def reviews() -> list[Case]:
    shared, mine, own = (f"{ROOT}/{{{project}}}" for project in ("shared", "mine", "own"))
    found, submit, back = "plan/findings", "plan/submit", "plan/return"
    moved = {"leaves": {"UPDATE oe_staffing_plan": 1, NOTED: 2}}
    sent = {"leaves": {"UPDATE oe_staffing_plan": 2, NOTED: 2}}

    def codes(*wanted: str) -> Any:
        return lambda body: set(wanted) <= {row["code"] for row in body["items"]}

    def gate(code: str, root: str = mine) -> str:
        return f"{root}/readiness?gate_code={code}"

    return [
        Case("plan findings", f"{shared}/{found}", who="manager", check=codes("key_role_missing")),
        Case("plan findings, a viewer", f"{shared}/{found}", who="viewer"),
        Case("plan findings of a foreign project", f"{ROOT}/{{foreign}}/{found}", who="lead", expect=404),
        Case("plan findings of an unknown project", f"{ROOT}/{UNKNOWN}/{found}", expect=404),
        Case("plan findings, no sign-in", f"{shared}/{found}", who=None, expect=401),
        Case("no plan findings", f"{own}/{found}", who="lead", before=complete, check=lambda body: body["total"] == 0),
        write("POST", "plan submitted", f"{own}/{submit}", 200, before=complete, **sent),
        write("POST", "plan submitted twice", f"{own}/{submit}", 200, before=complete, again=409, **sent),
        write("POST", "incomplete plan submitted", f"{shared}/{submit}", 422),
        write("POST", "incomplete plan submitted, German", f"{shared}/{submit}", 422, headers=GERMAN),
        write("POST", "plan submitted in review", f"{mine}/{submit}", 409, **IN_REVIEW),
        write("POST", "plan submitted without its document", f"{mine}/{submit}", 409, who="ann", before=planned("draft")),
        write("POST", "plan submitted, a viewer", f"{shared}/{submit}", 403, who="viewer"),
        write("POST", "plan of a foreign project submitted", f"{ROOT}/{{foreign}}/{submit}", 404),
        write("POST", "plan returned", f"{mine}/{back}", 200, **IN_REVIEW, **moved),
        write("POST", "plan returned twice", f"{mine}/{back}", 200, again=409, **IN_REVIEW, **moved),
        write("POST", "draft returned", f"{mine}/{back}", 409, who="ann", before=planned("draft")),
        write("POST", "draft returned, German", f"{mine}/{back}", 409, who="ann", before=planned("draft"), headers=GERMAN),
        write("POST", "plan returned, a viewer", f"{shared}/{back}", 403, who="viewer"),
        write("POST", "plan of a foreign project returned", f"{ROOT}/{{foreign}}/{back}", 404),
        Case("readiness", gate("award_to_construction"), who="ann", before=keys_at_gates,
             check=lambda body: body["key_role_findings"] and body["unresolved_tags"] == ["never_enabled"]),
        Case("readiness at a later gate", gate("detail_to_tender"), who="ann", before=keys_at_gates),
        Case("readiness in review", gate("award_to_construction"), who="ann", before=planned("in_review"),
             check=lambda body: body["submitted"] is True),
        Case("readiness of an unknown gate", gate("nowhere"), who="ann", expect=404),
        Case("readiness of an unknown gate, German", gate("nowhere"), who="ann", expect=404, headers=GERMAN),
        Case("readiness without gates", gate("award_to_construction", shared), who="manager", expect=404),
        Case("readiness, no gate named", f"{mine}/readiness", who="ann", expect=422),
        Case("readiness of a foreign project", gate("x", f"{ROOT}/{{foreign}}"), who="lead", expect=404),
        Case("readiness, no sign-in", gate("x", shared), who=None, expect=401),
        Case("twice booked", f"{own}/{found}", who="lead", before=twice_booked,
             check=codes("person_overallocated", "handover_missing", "exit_before_entry")),
        write("POST", "twice booked plan submitted", f"{own}/{submit}", 422),
    ]  # fmt: skip


CASES = [
    # First: cases below leave another catalogue pinned.
    *plans(),
    *positions(),
    *trips(),
    *absences(),
    *lists(),
    *papers(),
    *lifecycle(),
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
    # After the writes, for they fill the plan of "own".
    *reviews(),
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
