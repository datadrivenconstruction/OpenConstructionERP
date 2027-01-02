"""Stakeholders: the register, the plan, what was promised, who decides, and the frameworks behind them."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, World, changed_rules

#: What the module keeps for a project, in the order it can be emptied.
KEPT = [
    "oe_stakeholders_commitment",
    "oe_stakeholders_event",
    "oe_stakeholders_plan_item",
    "oe_stakeholders_mandate",
    "oe_stakeholders_body_member",
    "oe_stakeholders_body",
    "oe_stakeholders_role",
    "oe_stakeholders_settings",
    "oe_stakeholders_assessment",
    "oe_stakeholders_stakeholder",
]
TABLES = [
    *KEPT,
    "oe_requirements_item",
    "oe_requirements_set",
    *catalogues.TABLES,
]
FRAMEWORKS = "/api/v1/stakeholders/frameworks"
CHANGES = FRAMEWORKS + "/{}/diff"
OWN = "ca7a0005-0000-4000-8000-00000000000{}"
BASE = {
    FRAMEWORKS + "/{catalogue_id}/diff": FRAMEWORKS,
    FRAMEWORKS + "/shipped/{framework_id}": FRAMEWORKS + "/shipped/neutral",
}
ROOT = "/api/v1/stakeholders/projects/"
START = datetime(2026, 4, 2, 9, 0, 0, tzinfo=UTC)
ID = "57a00000-0000-4000-8000-{:012d}"
PARTY, QUIET, ELSEWHERE, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 999))


def history(project: str, stakeholder: str) -> str:
    return f"{ROOT}{project}/stakeholders/{stakeholder}/assessments"


async def settings(world: World, project: str) -> None:
    await world.add(
        "oe_stakeholders_settings",
        project_id=project,
        framework_source="shipped",
        framework_id="neutral",
        framework_version=1,
        analysis_method="power_interest",
        review_interval_days=180,
        owner_area_code="stakeholders",
    )


async def commitment(
    world: World, project: str, key: str, code: str, **values: Any
) -> str:
    row = {
        "stakeholder_ids": "[]",
        "source_kind": "manual",
        "source_snapshot": "{}",
        "text": f"promise {code} «Ü»",
        "category": "noise",
        "status": "proposed",
        "decision_ref": "{}",
    }
    return await world.fill(
        "oe_stakeholders_commitment",
        id=key,
        project_id=project,
        code=code,
        **{**row, **values},
    )


async def records(world: World, name: str) -> None:
    """One record of each other kind, which the project cases read by these names."""
    project = world.projects[name]
    world.objects[f"item_id_{name}"] = await world.fill(
        "oe_stakeholders_plan_item",
        project_id=project,
        title="Aushang",
        audience_stakeholder_ids="[]",
        audience_categories='["neighbour"]',
        participation_level="inform",
        channel="letter",
        frequency="once",
        starts_on=date(2026, 9, 1),
        status="planned",
    )
    world.objects[f"event_id_{name}"] = await world.fill(
        "oe_stakeholders_event",
        project_id=project,
        title="Termin",
        participation_level="consult",
        stakeholder_ids="[]",
        correspondence_ids="[]",
        cde_container_ids="[]",
        status="planned",
    )
    world.objects[f"body_id_{name}"] = await world.fill(
        "oe_stakeholders_body",
        project_id=project,
        code="B-1",
        body_type="steering_committee",
        name="Runde",
        quorum_kind="majority",
        decision_level=1,
    )
    world.objects[f"role_code_{name}"] = "client_pm"


async def seed(world: World) -> None:
    await catalogues.seed(world, "stakeholder_framework", OWN)
    others = [
        (ID.format(10 + at), name)
        for at, name in enumerate(("mine", "company", "foreign", "archived"))
    ]
    for at, name in enumerate(
        ("shared", "own", "mine", "company", "foreign", "archived")
    ):
        await settings(world, world.projects[name])
        world.objects[f"commitment_id_{name}"] = await commitment(
            world, world.projects[name], ID.format(20 + at), "C-1"
        )
        await records(world, name)
    # The project cases read the party of each project by this name.
    for key, name in ((PARTY, "shared"), (ELSEWHERE, "own"), *others):
        world.objects[f"stakeholder_id_{name}"] = key
    parties = [
        (PARTY, "shared", "S-1"),
        (QUIET, "shared", "S-2"),
        (ELSEWHERE, "own", "S-1"),
    ]
    for key, project, code in [*parties, *((key, name, "S-1") for key, name in others)]:
        await world.add(
            "oe_stakeholders_stakeholder",
            id=key,
            project_id=world.projects[project],
            code=code,
            display_name=f"party {code}",
            category="authority",
            is_group=False,
            interests="",
            expectations="",
            concerns="",
            is_confidential=False,
            status="active",
        )
    # Each assessment of one party has its own time, two share the day.
    for at, micro, values in (
        (1, 0, {"classification": "keep_satisfied", "attitude": 0}),
        (
            2,
            250000,
            {
                "engagement_current": "neutral",
                "engagement_desired": "supportive",
                "attitude": -2,
            },
        ),
        (3, 0, {"rationale": "Prüfung «Ü»\n", "assessed_by": world.people["ann"]}),
    ):
        await world.add(
            "oe_stakeholders_assessment",
            project_id=world.projects["shared"],
            stakeholder_id=PARTY,
            method_code="power_interest",
            method_version=at,
            scores=json.dumps(
                {"power": 4, "interest": at, "note": {"b": None, "a": "x"}}
            ),
            assessed_at=START + timedelta(days=at, microseconds=micro),
            **{"rationale": "", **values},
        )
    for number, name in ((2, "Windows"), (1, "Doors «Ü»")):
        await world.add(
            "oe_requirements_set",
            id=ID.format(100 + number),
            project_id=world.projects["shared"],
            name=name,
            description="",
            source_type="manual",
            source_filename="",
            status="draft",
            created_by="",
        )
    for at, (number, entity, attribute) in enumerate(
        (
            (2, "window", "u_value"),
            (1, "door", "fire_rating"),
            (1, "door", "acoustic"),
            (2, "sill", "depth"),
        ),
        start=1,
    ):
        await world.add(
            "oe_requirements_item",
            id=ID.format(200 + at),
            requirement_set_id=ID.format(100 + number),
            entity=entity,
            attribute=attribute,
            constraint_type="equals",
            constraint_value="F90",
            unit="" if at % 2 else "mm",
            category="general",
            priority="must",
            source_ref="",
            status="open",
            notes="",
            created_by="",
        )


FIRST = history("{shared}", PARTY)
EMPTY = [
    Case(
        "no requirements",
        ROOT + "{shared}/requirements",
        check=lambda b: b == {"items": []},
    ),
    Case(
        "no settings",
        ROOT + "{shared}/settings",
        expect=404,
        check=lambda b: "can" in b["detail"],
    ),
    Case("no stage gates", ROOT + "{shared}/gates", check=lambda b: b["items"] == []),
]
CASES = [
    Case(
        "newest first",
        FIRST,
        check=lambda b: [a["method_version"] for a in b["items"]] == [3, 2, 1],
    ),
    Case(
        "nothing assessed", history("{shared}", QUIET), check=lambda b: b["total"] == 0
    ),
    Case("German", FIRST, headers={"Accept-Language": "de"}),
    Case("unknown stakeholder", history("{shared}", UNKNOWN), expect=404),
    Case("stakeholder of another project", history("{shared}", ELSEWHERE), expect=404),
    Case(
        "unknown stakeholder, German",
        history("{shared}", UNKNOWN),
        expect=404,
        headers={"Accept-Language": "de"},
    ),
    Case(
        "stakeholder id that is none",
        history("{shared}", "nothing"),
        expect=0,
        by="python",
    ),
    Case("history of a foreign project", FIRST, who="stranger", expect=404),
    Case(
        "requirements by set and entity",
        ROOT + "{shared}/requirements",
        check=lambda b: (
            [r["attribute"] for r in b["items"] if r["id"][:8] == ID[:8]]
            == ["acoustic", "fire_rating", "depth", "u_value"]
        ),
    ),
    Case(
        "requirements of a foreign project",
        ROOT + "{foreign}/requirements",
        who="stranger",
        expect=404,
    ),
    Case(
        "release items",
        ROOT + "{shared}/release-items",
        check=lambda b: b["available"] is False,
    ),
    Case(
        "release items of a foreign project",
        ROOT + "{foreign}/release-items",
        who="stranger",
        expect=404,
    ),
]
SHIPPED = FRAMEWORKS + "/shipped/"
CASES += [
    *catalogues.listed(FRAMEWORKS, 4),
    *catalogues.changed(
        CHANGES,
        OWN,
        "stakeholder_categories",
        "analysis_methods",
        "engagement_levels",
        "participation_levels",
        "channels",
        "participation_formats",
        "roles",
        "body_types",
        "decision_types",
        "mandate_template",
    ),
    catalogues.another_kind(CHANGES, OWN),
    *(
        Case(
            f"framework {name}",
            SHIPPED + name,
            check=lambda b, name=name: b["id"] == name,
        )
        for name in (
            "neutral",
            "elf_module_framework",
            "de_public_participation",
            "uk_planning_consultation",
        )
    ),
    Case("framework in its version", SHIPPED + "neutral?version=1"),
    Case(
        "framework in a version that is not there",
        SHIPPED + "neutral?version=7",
        expect=404,
    ),
    Case(
        "framework in a version that is none",
        SHIPPED + "neutral?version=x",
        expect=422,
        by="python",
    ),
    Case("unknown framework", SHIPPED + "nothing", expect=404),
    Case(
        "unknown framework, German",
        SHIPPED + "nothing",
        expect=404,
        headers={"Accept-Language": "de"},
    ),
    Case(
        "framework without the permission",
        SHIPPED + "neutral",
        who="nobody",
        expect=403,
    ),
]

#: A project apart with everything in it, because half of its rows are in the tables of other modules.
APART = "57a00000-0000-4000-8000-000000000500"
TOLD = ROOT + "{told}/"
DAY = "today=2026-06-15"
AREA, REGISTER, HANDBOOK = (ID.format(i) for i in (510, 511, 512))
PERSON, TOWN, BLANK = (ID.format(i) for i in (520, 521, 522))
ANN, DEPUTY, LEAD = (ID.format(i) for i in (530, 531, 532))
CLIENT, NEIGHBOUR, COUNCIL, CROWD, PRESS, STRANGE, UTILITY = (
    ID.format(i) for i in range(541, 548)
)
STEERING, BOARD, IDLE = (ID.format(i) for i in (551, 552, 553))
WEEKLY, MONTHLY, TRIGGERED, OVER, ONCE = (ID.format(i) for i in range(561, 566))
FIRST_PROMISE = ID.format(571)
#: Tables of other modules, in the order they can be emptied.
LENT = [
    "oe_governance_gate",
    "oe_governance_document",
    "oe_governance_area",
    "oe_governance_model",
    "oe_schedule_schedule",
    "oe_teams_roster_member",
]


async def register(world: World) -> None:
    for key, names in (
        (
            PERSON,
            {"first_name": "Erika", "last_name": "Müller", "company_name": "unused"},
        ),
        (TOWN, {"first_name": "", "company_name": "Stadt «Ü»"}),
        (BLANK, {}),
    ):
        await world.fill(
            "oe_contacts_contact",
            id=key,
            contact_type="other",
            is_active=True,
            created_by=world.people["ben"],
            **names,
        )
    for number, (key, category, name, more) in enumerate(
        (
            (
                CLIENT,
                "client",
                "Bauherr",
                {
                    "interests": "price",
                    "relationship_owner_user_id": world.people["ann"],
                },
            ),
            (
                NEIGHBOUR,
                "neighbour",
                "Nachbar",
                {
                    "contact_id": PERSON,
                    "is_confidential": True,
                    "geo": '{"lon": 8.5, "lat": 49.0}',
                },
            ),
            (
                COUNCIL,
                "municipality",
                "Rat",
                {
                    "contact_id": TOWN,
                    "is_group": True,
                    "group_size_estimate": 12,
                    "parent_stakeholder_id": CLIENT,
                },
            ),
            (
                CROWD,
                "public",
                "",
                {
                    "contact_id": UNKNOWN,
                    "is_group": True,
                    "user_id": world.people["viewer"],
                },
            ),
            (PRESS, "media", "Zeitung", {"status": "archived", "geo": "null"}),
            (STRANGE, "martian", "", {"contact_id": BLANK, "is_confidential": True}),
            (UTILITY, "utility", "Werke", {"risk_id": UNKNOWN}),
        ),
        start=1,
    ):
        await world.fill(
            "oe_stakeholders_stakeholder",
            id=key,
            project_id=APART,
            code=f"S-{number:02}",
            category=category,
            display_name=name,
            **{"status": "active", **more},
        )
    for number, (key, moment, method, values) in enumerate(
        (
            (
                CLIENT,
                datetime(2026, 6, 1, tzinfo=UTC),
                "power_interest",
                {"classification": "keep_satisfied"},
            ),
            (
                CLIENT,
                datetime(2026, 6, 1, tzinfo=UTC),
                "attitude",
                {
                    "attitude": 2,
                    "engagement_current": "neutral",
                    "engagement_desired": "leading",
                },
            ),
            (CLIENT, datetime(2026, 5, 1, tzinfo=UTC), "attitude", {"attitude": -1}),
            (
                NEIGHBOUR,
                datetime(2026, 6, 2, 1, 2, 3, 400, tzinfo=UTC),
                "salience",
                {"classification": "dependent"},
            ),
            (
                COUNCIL,
                datetime(2025, 1, 2, tzinfo=UTC),
                "power_interest",
                {"classification": None},
            ),
            (
                UTILITY,
                datetime(2026, 6, 3, tzinfo=UTC),
                "power_interest",
                {
                    "classification": "manage_closely",
                    "engagement_current": "resistant",
                    "engagement_desired": "supportive",
                },
            ),
        )
    ):
        scores = {
            "power_interest": {"power": 4, "interest": 5},
            "attitude": {"attitude": 2},
            "salience": {"power": False, "legitimacy": True, "urgency": True},
        }
        await world.fill(
            "oe_stakeholders_assessment",
            id=ID.format(600 + number),
            project_id=APART,
            stakeholder_id=key,
            method_code=method,
            method_version=1,
            scores=json.dumps(scores[method]),
            assessed_at=moment,
            created_at=START + timedelta(minutes=number),
            **values,
        )


async def organisation(world: World) -> None:
    ann, manager = world.people["ann"], world.people["manager"]
    for key, values in (
        (ANN, {"user_id": ann, "display_name": "Ann vom Plan"}),
        (DEPUTY, {"user_id": manager}),
        (LEAD, {"contact_id": TOWN, "display_name": "Entwurf Ü"}),
    ):
        await world.fill("oe_teams_roster_member", id=key, project_id=APART, **values)
    for number, (role, values) in enumerate(
        (
            ("client", {"holder_contact_id": PERSON, "custom_label": "Bauherrin"}),
            ("client_pm", {"roster_member_id": ANN, "deputy_roster_member_id": DEPUTY}),
            (
                "project_manager",
                {"roster_member_id": ANN, "conflict_rationale": " agreed "},
            ),
            (
                "project_manager",
                {"roster_member_id": DEPUTY, "valid_from": date(2026, 7, 1)},
            ),
            ("lead_designer", {"roster_member_id": LEAD, "valid_to": date(2026, 1, 1)}),
            (
                "project_controller",
                {"roster_member_id": DEPUTY, "valid_from": date(2026, 6, 15)},
            ),
            (
                "art_adviser",
                {"holder_contact_id": UNKNOWN, "custom_label": "Kunst am Bau"},
            ),
            ("operator", {"holder_contact_id": BLANK}),
        )
    ):
        await world.fill(
            "oe_stakeholders_role",
            project_id=APART,
            role_code=role,
            created_at=START + timedelta(minutes=number),
            **values,
        )
    for key, code, level, values in (
        (
            STEERING,
            "steering",
            1,
            {"quorum_kind": "majority", "chair_role_code": "client_pm"},
        ),
        (
            BOARD,
            "board",
            0,
            {
                "quorum_kind": "min_members",
                "quorum_min": 3,
                "meeting_series_ref": "MS-1",
            },
        ),
        (IDLE, "idle", 1, {"quorum_kind": "unanimous", "terms_container_id": UNKNOWN}),
    ):
        await world.fill(
            "oe_stakeholders_body",
            id=key,
            project_id=APART,
            code=code,
            name=f"Gremium {code}",
            body_type="steering_committee",
            decision_level=level,
            **values,
        )
    for number, (body, values) in enumerate(
        (
            (STEERING, {"role_code": "client_pm", "voting": True}),
            (STEERING, {"user_id": manager, "voting": True}),
            (STEERING, {"contact_id": PERSON, "voting": False}),
            (
                STEERING,
                {
                    "user_id": world.people["viewer"],
                    "voting": True,
                    "valid_to": date(2026, 6, 14),
                },
            ),
            (BOARD, {"role_code": "lead_designer", "voting": True}),
            (BOARD, {"user_id": world.people["ben"], "voting": True}),
        )
    ):
        await world.fill(
            "oe_stakeholders_body_member",
            project_id=APART,
            body_id=body,
            created_at=START + timedelta(minutes=number),
            **values,
        )
    for decision, scope, kind, code, letter in (
        ("order_award", "", "role", "project_manager", "D"),
        ("order_award", "", "role", "client_pm", "P"),
        ("order_award", "lot 1", "role", "client", "D"),
        ("design_decision", "", "role", "project_manager", "D"),
        ("design_decision", "", "role", "client_pm", "P"),
        ("design_decision", "", "body", "steering", "A"),
        ("budget_release", "", "body", "board", "D"),
        ("gate_decision", "", "body", "ghost", "D"),
        ("user_change", "", "role", "lead_designer", "D"),
        ("scope_change", "lot 1", "role", "client_pm", "D"),
        ("stakeholder_commitment", "", "body", "steering", "D"),
    ):
        await world.fill(
            "oe_stakeholders_mandate",
            project_id=APART,
            decision_type=decision,
            scope=scope,
            holder_kind=kind,
            holder_code=code,
            letter=letter,
            limit_ref='{"b": 1, "a": "x"}' if letter == "P" else None,
        )


async def communication(world: World) -> None:
    for number, (key, title, values) in enumerate(
        (
            (
                WEEKLY,
                "Rundbrief",
                {
                    "frequency": "FREQ=WEEKLY;BYDAY=MO",
                    "starts_on": date(2026, 5, 4),
                    "ends_on": date(2026, 7, 31),
                    "next_due": date(2026, 6, 1),
                    "audience_stakeholder_ids": json.dumps([CLIENT, COUNCIL]),
                    "audience_categories": '["neighbour"]',
                    "owner_user_id": world.people["ann"],
                },
            ),
            (
                MONTHLY,
                "Bericht",
                {
                    "frequency": "FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=-1",
                    "starts_on": date(2026, 1, 31),
                    "next_due": date(2026, 7, 31),
                    "participation_level": "consult",
                    "status": "active",
                },
            ),
            (
                TRIGGERED,
                "Anlass",
                {
                    "trigger_kind": "gate",
                    "trigger_ref": "strategy_to_brief",
                    "triggered_on": date(2026, 6, 10),
                    "next_due": date(2026, 6, 20),
                    "format_code": "site_tour",
                },
            ),
            (
                OVER,
                "Vorbei",
                {
                    "frequency": "FREQ=DAILY",
                    "starts_on": date(2026, 6, 1),
                    "status": "done",
                },
            ),
            (
                ONCE,
                "Einmal",
                {
                    "frequency": "once",
                    "starts_on": date(2026, 6, 12),
                    "next_due": date(2026, 6, 12),
                },
            ),
        )
    ):
        row = {
            "participation_level": "inform",
            "channel": "letter",
            "status": "planned",
            "audience_stakeholder_ids": "[]",
            "audience_categories": "[]",
        }
        await world.fill(
            "oe_stakeholders_plan_item",
            id=key,
            project_id=APART,
            title=title,
            created_at=START + timedelta(minutes=number),
            **{**row, **values},
        )
    for number, (title, values) in enumerate(
        (
            (
                "Anhörung «Ü»",
                {
                    "held_on": date(2026, 4, 1),
                    "stakeholder_ids": json.dumps([NEIGHBOUR, CROWD]),
                },
            ),
            ("", {"held_on": date(2026, 4, 1), "feedback_summary": "  "}),
            (
                "Antwort",
                {
                    "held_on": date(2026, 4, 2),
                    "feedback_summary": "done",
                    "attendance_count": 30,
                },
            ),
            (
                "Brief",
                {
                    "held_on": date(2026, 6, 1),
                    "participation_level": "inform",
                    "plan_item_id": WEEKLY,
                },
            ),
            (
                "Brief spät",
                {
                    "held_on": date(2026, 6, 9),
                    "occurrence_date": date(2026, 6, 8),
                    "plan_item_id": WEEKLY,
                },
            ),
            ("Geplant", {"status": "planned", "correspondence_ids": '["x"]'}),
            (
                "Gelöscht",
                {
                    "held_on": date(2026, 6, 15),
                    "deleted_at": START,
                    "plan_item_id": WEEKLY,
                },
            ),
        )
    ):
        row = {
            "participation_level": "consult",
            "status": "held",
            "stakeholder_ids": "[]",
            "correspondence_ids": "[]",
            "cde_container_ids": "[]",
        }
        await world.fill(
            "oe_stakeholders_event",
            id=ID.format(580 + number),
            project_id=APART,
            title=title,
            created_at=START + timedelta(minutes=number),
            **{**row, **values},
        )


async def promises(world: World) -> None:
    owned = {"owner_user_id": world.people["ann"], "due_date": date(2026, 6, 14)}
    for number, values in enumerate(
        (
            {"stakeholder_ids": json.dumps([CLIENT, CLIENT, NEIGHBOUR]), **owned},
            {
                "cost_estimate": Decimal("1250.5"),
                "currency": "EUR",
                "source_snapshot": '{"b": 1, "a": "ü"}',
            },
            {
                "status": "agreed",
                "owner_user_id": world.people["manager"],
                "due_date": date(2026, 6, 15),
            },
            {
                "status": "in_progress",
                "pending_target": "withdrawn",
                "stakeholder_ids": json.dumps([UTILITY]),
                **owned,
            },
            {"status": "breached", "breach_rationale": " ", **owned},
            {"status": "breached", "breach_rationale": "late", **owned},
            {"status": "fulfilled", **owned},
            {"status": "fulfilled", "owner_user_id": world.people["manager"]},
            {
                "status": "verified",
                "communicated_back_at": datetime(2026, 6, 1, 2, 3, 4, 50, tzinfo=UTC),
                "decision_ref": '{"id": "x"}',
                **owned,
            },
            {
                "status": "withdrawn",
                "withdraw_rationale": "gone",
                "loop_not_required_rationale": "none",
            },
        ),
        start=1,
    ):
        await commitment(
            world, APART, ID.format(570 + number), f"C-{number:02}", **values
        )


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects["told"] = world.objects.pop("shared")
    await settings(world, APART)
    await register(world)
    await organisation(world)
    await communication(world)
    await promises(world)
    await world.fill(
        "oe_governance_model",
        project_id=APART,
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )
    for at, (key, area, document, file, read_only) in enumerate(
        (
            (REGISTER, "stakeholders", "stakeholder_register", UNKNOWN, False),
            (HANDBOOK, "integration", "project_handbook", UNKNOWN, True),
        )
    ):
        home = await world.fill(
            "oe_governance_area",
            project_id=APART,
            code=area,
            sort_order=at,
            applicable=True,
        )
        await world.fill(
            "oe_governance_document",
            id=key,
            project_id=APART,
            area_id=home,
            doc_type=document,
            required_at_gates="[]",
            container_id=file,
            read_only=read_only,
            status="binding",
        )
    plan = await world.fill(
        "oe_schedule_schedule", project_id=APART, name="plan", status="draft"
    )
    day = await world.fill(
        "oe_schedule_activity",
        schedule_id=plan,
        name="gate",
        start_date="2026-02-01",
        end_date="2026-02-03",
    )
    for order, code, values in (
        (
            2,
            "brief_to_concept",
            {"schedule_activity_id": day, "target_date": "2026-01-01"},
        ),
        (
            1,
            "strategy_to_brief",
            {"status": "passed", "target_date": "2026-01-15T10:00:00"},
        ),
        (3, "own_gate", {"schedule_activity_id": UNKNOWN}),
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
    await world.clear_apart(APART, *KEPT, *LENT)
    await world.db.execute(
        "DELETE FROM oe_contacts_contact WHERE id = ANY($1)", [PERSON, TOWN, BLANK]
    )


def codes(*expected: str):
    return lambda body: [item["code"] for item in body["items"]] == list(expected)


def mine(**pin: Any):
    """Another framework for the project "mine"."""

    async def change(world: World) -> None:
        for name, value in (
            {"framework_source": "shipped", "framework_version": 1} | pin
        ).items():
            sql = (
                f"UPDATE oe_stakeholders_settings SET {name} = $2 WHERE project_id = $1"
            )
            await world.db.execute(sql, world.projects["mine"], value)

    return change


async def unset(world: World) -> None:
    await world.db.execute(
        "DELETE FROM oe_stakeholders_settings WHERE project_id = $1",
        world.projects["mine"],
    )


GERMAN = {"Accept-Language": "de"}
#: Every route of a project that takes a day, and those that do not ask for the framework.
DATED = [
    "stakeholders",
    "grid",
    "plan-items",
    "plan-items/due",
    "events",
    "commitments",
    "readiness",
    "validation",
    "organisation/roles",
    "organisation/bodies",
    "organisation/mandates",
    "organisation/conflicts",
]
FREE = {"plan-items/due", "organisation/bodies"}
WHO = TOLD + "organisation/who-decides?" + DAY + "&decision_type="
QUERY = {ROOT + "{project_id}/organisation/who-decides": "?decision_type=order_award"}


def decided(flags: list[str], *users: str):
    def check(body: dict[str, Any]) -> bool:
        return body["flags"] == flags and len(body["user_ids"]) == len(users)

    return check


CASES += [
    *(
        Case(f"{name}, {how}", f"{TOLD}{name}?{day}", who=who, headers=headers)
        for name in DATED
        for how, who, day, headers in (
            ("editor", "ann", DAY, {}),
            ("manager", "manager", DAY, {}),
            ("viewer", "viewer", DAY, {}),
            ("German", "ann", DAY, GERMAN),
            ("later", "ann", "today=2026-12-24", {}),
            ("today", "ann", "", {}),
        )
    ),
    *(
        Case(f"{name}, stranger", f"{TOLD}{name}?{DAY}", who="stranger", expect=404)
        for name in DATED
    ),
    *(
        Case(f"{name}, no day", f"{TOLD}{name}?today=x", expect=422, by="python")
        for name in DATED
    ),
    Case(
        "register",
        f"{TOLD}stakeholders?{DAY}",
        check=codes("S-01", "S-02", "S-03", "S-04", "S-06", "S-07"),
    ),
    Case(
        "names an editor may not read",
        f"{TOLD}stakeholders?{DAY}&category=neighbour",
        check=lambda b: (
            b["items"][0]["name"] is None and b["items"][0]["masked"] is True
        ),
    ),
    Case(
        "names a manager may read",
        f"{TOLD}stakeholders?{DAY}&category=neighbour",
        who="manager",
        check=lambda b: b["items"][0]["name"] == "Erika Müller",
    ),
    Case(
        "register with archived ones",
        f"{TOLD}stakeholders?{DAY}&include_archived=true",
        who="manager",
    ),
    Case(
        "register of a class",
        f"{TOLD}stakeholders?classification=manage_closely",
        check=codes("S-07"),
    ),
    Case(
        "register to review",
        f"{TOLD}stakeholders?{DAY}&review_due=true",
        check=codes("S-03", "S-04"),
    ),
    Case(
        "register reviewed",
        f"{TOLD}stakeholders?{DAY}&review_due=0",
        check=codes("S-01", "S-02", "S-06", "S-07"),
    ),
    Case(
        "register from the second",
        f"{TOLD}stakeholders?{DAY}&offset=1&limit=2",
        check=codes("S-02", "S-03"),
    ),
    Case(
        "register behind the end", f"{TOLD}stakeholders?{DAY}&offset=50", check=codes()
    ),
    Case(
        "register, too many", f"{TOLD}stakeholders?limit=1001", expect=422, by="python"
    ),
    *(
        Case(f"stakeholder {key[-1]} for {who}", f"{TOLD}stakeholders/{key}", who=who)
        for key in (CLIENT, NEIGHBOUR, COUNCIL, CROWD, PRESS, STRANGE)
        for who in ("ann", "manager")
    ),
    Case("no such stakeholder", f"{TOLD}stakeholders/{UNKNOWN}", expect=404),
    Case(
        "no such stakeholder, German",
        f"{TOLD}stakeholders/{UNKNOWN}",
        expect=404,
        headers=GERMAN,
    ),
    Case("somebody of another project", f"{TOLD}stakeholders/{ELSEWHERE}", expect=404),
    Case(
        "one stakeholder, stranger",
        f"{TOLD}stakeholders/{CLIENT}",
        who="stranger",
        expect=404,
    ),
    *(
        Case(f"grid of {method}", f"{TOLD}grid?{DAY}&method={method}", who="manager")
        for method in ("salience", "attitude", "influence", "engagement_level", "")
    ),
    Case("grid of no method", f"{TOLD}grid?method=nothing", expect=0, by="python"),
    Case(
        "due in a window",
        f"{TOLD}plan-items/due?{DAY}&start=2026-06-01&end=2026-06-30",
        check=lambda b: (
            [i["date"] for i in b["items"] if i["done"]] == ["2026-06-01", "2026-06-08"]
        ),
    ),
    Case("due from a day", f"{TOLD}plan-items/due?{DAY}&start=2026-07-01"),
    Case(
        "due backwards",
        f"{TOLD}plan-items/due?start=2026-07-02&end=2026-07-01",
        expect=0,
        by="python",
    ),
    Case(
        "due in ten years",
        f"{TOLD}plan-items/due?start=2026-07-02&end=2036-07-01",
        expect=0,
        by="python",
    ),
    Case(
        "events with somebody",
        f"{TOLD}events?{DAY}&stakeholder_id={NEIGHBOUR}",
        check=lambda b: [i["feedback_not_reported"] for i in b["items"]] == [True],
    ),
    Case(
        "events with nobody known",
        f"{TOLD}events?{DAY}&stakeholder_id={UNKNOWN}",
        check=lambda b: b["total"] == 0,
    ),
    Case(
        "events with an id that is none",
        f"{TOLD}events?stakeholder_id=x",
        expect=422,
        by="python",
    ),
    Case(
        "promises of a state",
        f"{TOLD}commitments?{DAY}&status=breached",
        check=codes("C-05", "C-06"),
    ),
    Case(
        "promises to somebody",
        f"{TOLD}commitments?{DAY}&stakeholder_id={CLIENT}",
        check=codes("C-01"),
    ),
    Case(
        "promises that are late",
        f"{TOLD}commitments?{DAY}&overdue=true",
        check=codes("C-01", "C-04"),
    ),
    Case("promises that are not late", f"{TOLD}commitments?{DAY}&overdue=false"),
    Case("promises that are not late, in a word", f"{TOLD}commitments?{DAY}&overdue=no", by="python"),
    Case(
        "who may agree",
        f"{TOLD}commitments?{DAY}&stakeholder_id={CLIENT}",
        check=lambda b: b["items"][0]["can"]["agreed"]["allowed"] is True,
    ),
    Case("one promise", f"{TOLD}commitments/{FIRST_PROMISE}", who="manager"),
    Case("one promise, viewer", f"{TOLD}commitments/{FIRST_PROMISE}", who="viewer"),
    Case(
        "one promise, stranger",
        f"{TOLD}commitments/{FIRST_PROMISE}",
        who="stranger",
        expect=404,
    ),
    Case("no such promise", f"{TOLD}commitments/{UNKNOWN}", expect=404),
    Case(
        "no such promise, German",
        f"{TOLD}commitments/{UNKNOWN}",
        expect=404,
        headers=GERMAN,
    ),
    Case(
        "a promise of another project", f"{TOLD}commitments/{ID.format(21)}", expect=404
    ),
    Case(
        "nobody approves his own proposal",
        f"{TOLD}organisation/conflicts?{DAY}",
        check=lambda b: (
            {(c["decision_type"], c["severity"]) for c in b["items"]}
            >= {("order_award", "error"), ("design_decision", "warning")}
        ),
    ),
    *(
        Case(f"who decides {name}", WHO + name, check=check)
        for name, check in (
            ("order_award", decided([], "ann")),
            ("order_award&scope=lot%201", decided([])),
            ("order_award&scope=lot%202", decided([], "ann")),
            (
                "order_award&amount=1000.50&currency=EUR",
                decided(["authority_not_evaluated"], "ann"),
            ),
            ("design_decision&amount=5", decided([], "ann")),
            ("budget_release", None),
            ("gate_decision", decided(["unknown_body"])),
            ("user_change", decided(["role_vacant"])),
            ("scope_change", decided(["mandate_missing"])),
            ("scope_change&scope=lot%201", decided([], "ann")),
            ("claim_settlement", decided(["mandate_missing"])),
            ("stakeholder_commitment", decided([], "ann", "manager")),
        )
    ),
    Case("who decides, stranger", WHO + "order_award", who="stranger", expect=404),
    Case("who decides nothing", WHO + "nothing", expect=0, by="python"),
    Case(
        "who decides an odd amount",
        WHO + "order_award&amount=1e3",
        expect=0,
        by="python",
    ),
    Case(
        "who decides in a long currency",
        WHO + "order_award&currency=EURO",
        expect=422,
        by="python",
    ),
    Case(
        "who decides without a decision",
        TOLD + "organisation/who-decides",
        expect=422,
        by="python",
    ),
    *(
        Case(f"{name}, {how}", TOLD + name, who=who, headers=headers)
        for name in ("settings", "gates")
        for how, who, headers in (
            ("editor", "ann", {}),
            ("manager", "manager", {}),
            ("viewer", "viewer", {}),
            ("German", "manager", GERMAN),
            ("French", "ann", {"Accept-Language": "fr"}),
        )
    ),
    Case(
        "where the exports are filed",
        TOLD + "settings",
        who="manager",
        check=lambda b: (
            [b["can_file"][name]["reason"] for name in ("register", "organisation")]
            == [None, "frame_document_read_only"]
        ),
    ),
    Case(
        "gates in their order",
        TOLD + "gates",
        check=lambda b: (
            [g["code"] for g in b["items"]]
            == ["strategy_to_brief", "brief_to_concept", "own_gate"]
            and b["items"][2]["name"] == "own_gate"
        ),
    ),
    Case("gates, stranger", TOLD + "gates", who="stranger", expect=404),
    Case("settings, stranger", TOLD + "settings", who="stranger", expect=404),
    Case(
        "gates of a project without",
        ROOT + "{mine}/gates",
        check=lambda b: b["gates_in_use"] is False,
    ),
    Case("settings of a project without gates", ROOT + "{mine}/settings"),
    Case(
        "settings of another framework",
        ROOT + "{mine}/settings",
        before=mine(framework_id="de_public_participation"),
        check=lambda b: b["framework"]["id"] == "de_public_participation",
    ),
    Case(
        "settings of a version that is gone",
        ROOT + "{mine}/settings",
        expect=404,
        before=mine(framework_version=9),
    ),
    Case(
        "register of a version that is gone",
        ROOT + "{mine}/stakeholders",
        expect=404,
        headers=GERMAN,
    ),
    Case(
        "settings of a pack",
        ROOT + "{mine}/settings",
        expect=0,
        by="python",
        before=mine(framework_source="pack"),
    ),
    Case(
        "no settings any more",
        ROOT + "{mine}/settings",
        expect=404,
        before=unset,
        check=lambda b: "can" in b["detail"],
    ),
    Case(
        "no settings any more, German",
        ROOT + "{mine}/settings",
        expect=404,
        headers=GERMAN,
    ),
    *(
        Case(
            f"{name} without settings",
            f"{ROOT}{{mine}}/{name}",
            expect=200 if name in FREE else 404,
        )
        for name in DATED
    ),
    Case(
        "who decides without settings",
        ROOT + "{mine}/organisation/who-decides?decision_type=x",
        expect=404,
    ),
]


def removed(
    name: str, path: str, expect: int, leaves: dict[str, int] | None = None, **how: Any
) -> Case:
    how.setdefault("who", "manager")
    return Case(
        f"DELETE {name}",
        ROOT + path,
        method="DELETE",
        expect=expect,
        leaves=leaves or {},
        **how,
    )


def removals(
    what: str, path: str, row: str, expect: int, leaves: dict[str, int]
) -> list[Case]:
    """What every removal of one record is asked."""
    one, unknown = f"{{told}}/{path}/{row}", f"{{told}}/{path}/{UNKNOWN}"
    return [
        removed(what, one, expect, leaves),
        removed(f"{what}, unknown", unknown, 404),
        removed(f"{what}, unknown, German", unknown, 404, headers=GERMAN),
        removed(f"{what} of another project", f"{{own}}/{path}/{row}", 404, who="lead"),
        removed(
            f"{what}, a foreign project",
            f"{{foreign}}/{path}/{row}",
            404,
            who="stranger",
        ),
        removed(f"{what}, a viewer", one, 403, who="viewer"),
        removed(f"{what}, no sign-in", one, 401, who=None),
    ]


PLAN, EVENT, BODY_ROW, PARTY_ROW = (
    f"oe_stakeholders_{name}" for name in ("plan_item", "event", "body", "stakeholder")
)
FREE_EVENT, PLANNED_EVENT, GONE_EVENT = (ID.format(i) for i in (580, 583, 586))

CASES += [
    *removals("plan item", "plan-items", MONTHLY, 204, {f"DELETE {PLAN}": 1}),
    removed(
        "plan item, twice",
        f"{{told}}/plan-items/{MONTHLY}",
        204,
        {f"DELETE {PLAN}": 1},
        again=404,
    ),
    *removals("event", "events", FREE_EVENT, 204, {f"UPDATE {EVENT}": 1}),
    removed(
        "event, twice",
        f"{{told}}/events/{FREE_EVENT}",
        204,
        {f"UPDATE {EVENT}": 1},
        again=404,
    ),
    removed("event that is gone", f"{{told}}/events/{GONE_EVENT}", 404),
    Case(
        "DELETE event of a plan item",
        ROOT + f"{{told}}/events/{PLANNED_EVENT}",
        method="DELETE",
        who="manager",
        expect=204,
        by="python",
    ),
    *removals("body", "organisation/bodies", IDLE, 204, {f"DELETE {BODY_ROW}": 1}),
    removed("body in use", f"{{told}}/organisation/bodies/{STEERING}", 409),
    removed(
        "body in use, German",
        f"{{told}}/organisation/bodies/{STEERING}",
        409,
        headers=GERMAN,
    ),
    *removals("party", "stakeholders", CLIENT, 200, {f"UPDATE {PARTY_ROW}": 1}),
    removed(
        "party, twice",
        f"{{told}}/stakeholders/{CLIENT}",
        200,
        {f"UPDATE {PARTY_ROW}": 1},
        again=200,
    ),
    removed("party, archived before", f"{{told}}/stakeholders/{PRESS}", 200),
]

CASES += changed_rules("stakeholders", f"{TOLD}validation?{DAY}")


def sent(
    name: str,
    path: str,
    body: Any,
    leaves: dict[str, int] | None = None,
    expect: int = 201,
    method: str = "POST",
    **how: Any,
) -> Case:
    """A write on the project apart."""
    how.setdefault("who", "manager")
    return Case(
        f"{method} {name}",
        TOLD + path,
        method=method,
        body=body,
        expect=expect,
        leaves=leaves or {},
        **how,
    )


def changed(
    name: str, path: str, body: Any, leaves: dict[str, int] | None = None, **how: Any
) -> Case:
    how.setdefault("expect", 200)
    return sent(name, path, body, leaves, method="PATCH", **how)


ASSESSMENT = "oe_stakeholders_assessment"
PARTIES, ITEMS, EVENTS = "stakeholders", "plan-items", "events"
NEW_PARTY = {"display_name": "Anwohner «Ü»", "category": "neighbour"}
SCORES = {"scores": {"power": 4, "interest": 4}, "rationale": "Gespräch «Ü»"}
NEW_ITEM = {
    "title": "Aushang",
    "audience_categories": ["neighbour", "neighbour"],
    "participation_level": "inform",
    "channel": "letter",
    "frequency": "FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=1",
    "starts_on": "2026-09-01",
}
BY_FORMAT = {
    "title": "Rundgang",
    "format_code": "site_tour",
    "audience_stakeholder_ids": [CLIENT],
    "starts_on": "2026-09-01",
}
NEW_EVENT = {"title": "Termin «Ü»", "participation_level": "consult"}
ADDED_PARTY, ADDED_ITEM, ADDED_EVENT = (
    {f"INSERT {PARTY_ROW}": 1},
    {f"INSERT {PLAN}": 1},
    {f"INSERT {EVENT}": 1},
)
ASSESSED = {f"INSERT {ASSESSMENT}": 1}

CASES += [
    sent("party", PARTIES, NEW_PARTY, ADDED_PARTY),
    sent(
        "party of a contact",
        PARTIES,
        {"category": "neighbour", "contact_id": TOWN},
        ADDED_PARTY,
        # The contact is ben's, so the manager may not assign it.
        who="admin",
    ),
    sent("party twice", PARTIES, NEW_PARTY, {f"INSERT {PARTY_ROW}": 2}, again=201),
    sent(
        # One code for all of them, so that exactly one is stored.
        "parties at once",
        PARTIES,
        {**NEW_PARTY, "code": "X-2"},
        ADDED_PARTY,
        together=4,
        statuses=(201, 409),
    ),
    sent(
        "party, code in use",
        PARTIES,
        {**NEW_PARTY, "code": "X-1"},
        ADDED_PARTY,
        again=409,
    ),
    sent(
        "party without a name",
        PARTIES,
        {"category": "neighbour"},
        expect=422,
        by="python",
    ),
    sent(
        "party of an unknown category",
        PARTIES,
        {**NEW_PARTY, "category": "nobody"},
        expect=422,
        by="python",
    ),
    sent(
        "party, field too many",
        PARTIES,
        {**NEW_PARTY, "colour": "red"},
        expect=422,
        by="python",
    ),
    changed(
        "party",
        f"{PARTIES}/{CLIENT}",
        {"interests": "Termine «Ü»"},
        {f"UPDATE {PARTY_ROW}": 1},
    ),
    changed("party, nothing new", f"{PARTIES}/{CLIENT}", {"interests": "price"}),
    changed("party, unknown", f"{PARTIES}/{UNKNOWN}", {"interests": "x"}, expect=404),
    changed(
        "party of another project", f"{PARTIES}/{PARTY}", {"interests": "x"}, expect=404
    ),
    changed(
        "party without a name",
        f"{PARTIES}/{STRANGE}",
        {"display_name": ""},
    ),
    sent("assessment", f"{PARTIES}/{CLIENT}/assessments", SCORES, ASSESSED),
    sent(
        "assessment twice",
        f"{PARTIES}/{CLIENT}/assessments",
        SCORES,
        {f"INSERT {ASSESSMENT}": 2},
        again=201,
    ),
    sent(
        "assessment of nobody", f"{PARTIES}/{UNKNOWN}/assessments", SCORES, expect=404
    ),
    sent(
        "assessment out of range",
        f"{PARTIES}/{CLIENT}/assessments",
        {"scores": {"power": 99}},
        expect=422,
        by="python",
    ),
    sent("plan item", ITEMS, NEW_ITEM, ADDED_ITEM),
    sent("plan item by its format", ITEMS, BY_FORMAT, ADDED_ITEM),
    sent("plan item twice", ITEMS, NEW_ITEM, {f"INSERT {PLAN}": 2}, again=201),
    sent(
        "plan item without audience",
        ITEMS,
        {**NEW_ITEM, "audience_categories": []},
        expect=422,
        by="python",
    ),
    sent(
        "plan item without schedule",
        ITEMS,
        {**NEW_ITEM, "starts_on": None},
        expect=422,
        by="python",
    ),
    sent(
        "plan item, ends first",
        ITEMS,
        {**NEW_ITEM, "ends_on": "2026-01-01"},
        expect=422,
        by="python",
    ),
    sent(
        "plan item, foreign party",
        ITEMS,
        {**BY_FORMAT, "audience_stakeholder_ids": [PARTY]},
        expect=404,
        by="python",
    ),
    changed(
        "plan item",
        f"{ITEMS}/{WEEKLY}",
        {"title": "Bericht «Ü»"},
        {f"UPDATE {PLAN}": 1},
    ),
    changed(
        "plan item, moved",
        f"{ITEMS}/{WEEKLY}",
        {"starts_on": "2026-05-11"},
        {f"UPDATE {PLAN}": 1},
    ),
    changed("plan item that reaches nobody", f"{ITEMS}/{MONTHLY}", {"title": "x"}, expect=422, by="python"),
    changed("plan item, unknown", f"{ITEMS}/{UNKNOWN}", {"title": "x"}, expect=404),
    changed(
        "plan item, new state",
        f"{ITEMS}/{WEEKLY}",
        {"status": "active"},
        {f"UPDATE {PLAN}": 1},
        by="python",
    ),
    sent(
        "record",
        f"{ITEMS}/{MONTHLY}/record",
        {"held_on": "2026-08-01"},
        {**ADDED_EVENT, f"UPDATE {PLAN}": 1},
    ),
    sent(
        "record, weekly",
        f"{ITEMS}/{WEEKLY}/record",
        {"held_on": "2026-06-16"},
        {**ADDED_EVENT, f"UPDATE {PLAN}": 1},
    ),
    sent(
        "record, unknown item",
        f"{ITEMS}/{UNKNOWN}/record",
        {"held_on": "2026-08-01"},
        expect=404,
    ),
    sent("event", EVENTS, NEW_EVENT, ADDED_EVENT),
    sent(
        "event with everything",
        EVENTS,
        {
            **NEW_EVENT,
            "held_on": "2026-05-01",
            "stakeholder_ids": [CLIENT, CLIENT],
            "attendance_count": 7,
        },
        ADDED_EVENT,
    ),
    sent("event twice", EVENTS, NEW_EVENT, {f"INSERT {EVENT}": 2}, again=201),
    sent(
        "event without a title",
        EVENTS,
        {"participation_level": "consult"},
        expect=422,
        by="python",
    ),
    sent(
        "event held on no day",
        EVENTS,
        {**NEW_EVENT, "status": "held"},
        expect=422,
        by="python",
    ),
    sent(
        "event, unknown meeting",
        EVENTS,
        {**NEW_EVENT, "meeting_id": UNKNOWN},
        expect=404,
        by="python",
    ),
    sent("event of an unknown item", EVENTS, {"plan_item_id": UNKNOWN}, expect=404),
    changed(
        "event",
        f"{EVENTS}/{FREE_EVENT}",
        {"outcome": "Zugesagt «Ü»"},
        {f"UPDATE {EVENT}": 1},
    ),
    changed(
        "event of a plan item",
        f"{EVENTS}/{PLANNED_EVENT}",
        {"outcome": "Zugesagt"},
        {f"UPDATE {EVENT}": 1, f"UPDATE {PLAN}": 1},
    ),
    changed(
        "event that is gone", f"{EVENTS}/{GONE_EVENT}", {"outcome": "x"}, expect=404
    ),
    changed("event, unknown", f"{EVENTS}/{UNKNOWN}", {"outcome": "x"}, expect=404),
]


async def unmandated(world: World) -> None:
    """No mandates on the project apart, so that no change of the organisation is in conflict."""
    await world.db.execute(
        "DELETE FROM oe_stakeholders_mandate WHERE project_id = $1", APART
    )


BODIES, COMMITMENTS = "organisation/bodies", "commitments"
MANDATES = "organisation/mandates"
NEW_BODY = {"body_type": "steering_committee", "name": "Lenkungskreis «Ü»"}
NEW_PROMISE = {"stakeholder_ids": [CLIENT, CLIENT], "text": "Ruhe ab 18 Uhr «Ü»"}
FULL_PROMISE = NEW_PROMISE | {
    "source_kind": "permit_condition",
    "source_ref": "Auflage 7",
    "category": "noise",
    "due_date": "2026-09-01",
    "verification": "Messung",
    "cost_estimate": "1250.50",
    "currency": "EUR",
}
SEATS = {
    "members": [
        {"role_code": "client_pm"},
        {"role_code": "lead_designer", "voting": False, "valid_to": "2027-01-01"},
    ]
}
MATRIX = {
    "rows": [
        {
            "decision_type": "order_award",
            "holder_kind": "role",
            "holder_code": "project_manager",
            "letter": "D",
            "scope_note": "bis 1 Mio. «Ü»",
        },
        {
            "decision_type": "budget_release",
            "scope": "lot 1",
            "holder_kind": "body",
            "holder_code": "board",
            "letter": "D",
        },
    ]
}
BODY_ADDED = {"INSERT oe_stakeholders_body": 1}
SEATED = {
    "DELETE oe_stakeholders_body_member": 4,
    "INSERT oe_stakeholders_body_member": 2,
}
HELD = {"DELETE oe_stakeholders_role": 1, "INSERT oe_stakeholders_role": 1}
PROMISED = {"INSERT oe_stakeholders_commitment": 1}
REPROMISED = {"UPDATE oe_stakeholders_commitment": 1}
SEATING = f"{BODIES}/{STEERING}/members"
ONE_PROMISE = f"{COMMITMENTS}/{FIRST_PROMISE}"


def put(
    name: str, path: str, body: Any, leaves: dict[str, int] | None = None, **how: Any
) -> Case:
    how.setdefault("expect", 200)
    return sent(name, path, body, leaves, method="PUT", **how)


CASES += [
    sent("body", BODIES, NEW_BODY, BODY_ADDED),
    sent(
        "body with every field",
        BODIES,
        NEW_BODY
        | {
            "code": "works",
            "chair_role_code": "client_pm",
            "quorum_kind": "min_members",
            "quorum_min": 2,
            "decision_level": 3,
            "meeting_series_ref": "MS-9",
            "terms_container_id": None,
        },
        BODY_ADDED,
    ),
    sent("body with a code in use", BODIES, NEW_BODY | {"code": "board"}, expect=409),
    sent("body of no type", BODIES, {"name": "x"}, expect=422, by="python"),
    sent(
        "body, unknown chair",
        BODIES,
        NEW_BODY | {"chair_role_code": "nobody"},
        expect=422,
        by="python",
    ),
    sent("body, a viewer", BODIES, NEW_BODY, who="viewer", expect=403),
    changed(
        "body",
        f"{BODIES}/{IDLE}",
        {"name": "Neu «Ü»", "decision_level": 2},
        {"UPDATE oe_stakeholders_body": 1},
    ),
    changed("body, nothing changed", f"{BODIES}/{IDLE}", {"quorum_kind": "unanimous"}),
    changed(
        "body, short of its quorum",
        f"{BODIES}/{IDLE}",
        {"quorum_kind": "min_members"},
        expect=422,
        by="python",
    ),
    changed("body, unknown", f"{BODIES}/{UNKNOWN}", {"name": "x"}, expect=404),
    put("members", SEATING, SEATS, SEATED, before=unmandated,
        borrowed=True),
    put(
        "members, none",
        SEATING,
        {"members": []},
        {"DELETE oe_stakeholders_body_member": 4},
        before=unmandated,
        borrowed=True,
    ),
    put(
        "members, two in one seat",
        SEATING,
        {"members": [{"role_code": "client_pm", "user_id": UNKNOWN}]},
        expect=422,
        by="python",
    ),
    put("members of an unknown body", f"{BODIES}/{UNKNOWN}/members", SEATS, expect=404),
    put("members, a viewer", SEATING, SEATS, who="viewer", expect=403),
    put(
        "holders",
        "organisation/roles/client_pm",
        {"holders": [{"roster_member_id": ANN, "valid_from": "2026-01-01"}]},
        HELD,
        before=unmandated,
        borrowed=True,
    ),
    put(
        "holders, none",
        "organisation/roles/client_pm",
        {"holders": []},
        {"DELETE oe_stakeholders_role": 1},
        before=unmandated,
        borrowed=True,
    ),
    put(
        "holders of an unknown role",
        "organisation/roles/nobody",
        {"holders": []},
        expect=422,
        by="python",
    ),
    put(
        "holders, both kinds",
        "organisation/roles/client_pm",
        {"holders": [{}]},
        expect=422,
        by="python",
    ),
    put(
        "holders, a viewer",
        "organisation/roles/client_pm",
        {"holders": []},
        who="viewer",
        expect=403,
    ),
    put(
        "matrix",
        MANDATES,
        MATRIX,
        {"DELETE oe_stakeholders_mandate": 11, "INSERT oe_stakeholders_mandate": 2},
    ),
    put(
        "matrix, emptied",
        MANDATES,
        {"rows": []},
        {"DELETE oe_stakeholders_mandate": 11},
    ),
    put(
        "matrix, two deciders",
        MANDATES,
        {"rows": [MATRIX["rows"][0], MATRIX["rows"][0] | {"holder_code": "client_pm"}]},
        expect=422,
        by="python",
    ),
    put("matrix, a viewer", MANDATES, MATRIX, who="viewer", expect=403),
    sent("promise", COMMITMENTS, NEW_PROMISE, PROMISED),
    sent("promise with every field", COMMITMENTS, FULL_PROMISE, PROMISED),
    sent(
        "promise without a text",
        COMMITMENTS,
        {"stakeholder_ids": [CLIENT]},
        expect=422,
        by="python",
    ),
    sent(
        "promise to nobody",
        COMMITMENTS,
        {"text": "x", "stakeholder_ids": []},
        expect=422,
        by="python",
    ),
    sent("promise, a viewer", COMMITMENTS, NEW_PROMISE, who="viewer", expect=403),
    changed(
        "promise",
        ONE_PROMISE,
        {"text": "Neu «Ü»", "cost_estimate": "10.00", "currency": "EUR", "due_date": None},
        REPROMISED,
    ),
    changed(
        "promise, a price without a currency",
        ONE_PROMISE,
        {"cost_estimate": "10.00"},
        expect=422,
        by="python",
    ),
    changed("promise, no change", ONE_PROMISE, {}),
    changed("promise, unknown", f"{COMMITMENTS}/{UNKNOWN}", {"text": "x"}, expect=404),
    changed(
        "promise, unknown, German",
        f"{COMMITMENTS}/{UNKNOWN}",
        {"text": "x"},
        expect=404,
        headers=GERMAN,
    ),
    changed(
        "promise that is verified",
        f"{COMMITMENTS}/{ID.format(579)}",
        {"text": "x"},
        expect=409,
        by="python",
    ),
    changed("promise, a viewer", ONE_PROMISE, {"text": "x"}, who="viewer", expect=403),
]

_ONE = ROOT + "{project_id}/"
BODY = {
    "POST " + _ONE + PARTIES: NEW_PARTY,
    "PATCH " + _ONE + PARTIES + "/{stakeholder_id}": {"interests": "x"},
    "POST " + _ONE + PARTIES + "/{stakeholder_id}/assessments": SCORES,
    "POST " + _ONE + ITEMS: NEW_ITEM,
    "PATCH " + _ONE + ITEMS + "/{item_id}": {"title": "x"},
    "POST " + _ONE + ITEMS + "/{item_id}/record": {"held_on": "2026-08-01"},
    "POST " + _ONE + EVENTS: NEW_EVENT,
    "PATCH " + _ONE + EVENTS + "/{event_id}": {"outcome": "x"},
    "POST " + _ONE + BODIES: NEW_BODY,
    "PATCH " + _ONE + BODIES + "/{body_id}": {"name": "x"},
    "PUT " + _ONE + BODIES + "/{body_id}/members": {"members": []},
    "PUT " + _ONE + "organisation/roles/{role_code}": {"holders": []},
    "PUT " + _ONE + MANDATES: {"rows": []},
    # The parties of NEW_PROMISE are of the project apart.
    "POST " + _ONE + COMMITMENTS: {"stakeholder_ids": ["{stakeholder_id}"], "text": "Ruhe"},
    "PATCH " + _ONE + COMMITMENTS + "/{commitment_id}": {"text": "x"},
}

# Python adds an item and then writes its next date, so only the end counts.
IN_STEPS = {"POST " + _ONE + ITEMS, "PATCH " + _ONE + ITEMS + "/{item_id}"}

# Each of these writes is also told to the history: case name and the number of entries.
LOGGED = dict.fromkeys(
    (
        "DELETE plan item", "DELETE event", "DELETE body", "DELETE party", "POST party", "PATCH party",
        "PATCH party, nothing new", "PATCH party without a name", "POST assessment", "POST record",
        "POST record, weekly", "POST event", "PATCH event", "PATCH event of a plan item", "POST body",
        "PATCH body", "PATCH body, nothing changed", "PUT members", "PUT members, none", "PUT holders",
        "PUT holders, none", "POST promise", "PATCH promise, no change", "DELETE plan item, twice",
        "DELETE event, twice", "DELETE party, twice", "POST party of a contact", "POST parties at once",
        "POST party, code in use", "POST plan item", "POST plan item by its format", "PATCH plan item",
        "PATCH plan item, moved", "POST event with everything",
        "POST body with every field", "PUT matrix", "PUT matrix, emptied", "POST promise with every field",
        "PATCH promise",
    ),
    1,
) | {"POST party twice": 2, "POST assessment twice": 2, "POST event twice": 2, "POST plan item twice": 2, "PATCH plan item, new state": 2}  # fmt: skip
CASES = [
    replace(case, leaves={**(case.leaves or {}), "INSERT oe_activity_log": LOGGED[case.name]})
    if case.name in LOGGED
    else case
    for case in CASES
]

