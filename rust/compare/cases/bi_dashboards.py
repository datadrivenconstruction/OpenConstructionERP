"""BI dashboards: saved reports, their schedules and saved filters, as each caller may see them."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import shipped
from kit import Case, World

TABLES = [
    "oe_bi_dashboards_kpi_definition",
    "oe_bi_dashboards_widget",
    "oe_bi_dashboards_dashboard",
    "oe_bi_dashboards_report_schedule",
    "oe_bi_dashboards_report_definition",
    "oe_bi_dashboards_saved_filter",
]
ROOT = "/api/v1/bi-dashboards/"
REPORTS, SCHEDULES, FILTERS = ROOT + "reports", ROOT + "report-schedules", ROOT + "saved-filters"
KPIS, DASHBOARDS = ROOT + "kpis", ROOT + "dashboards"
START = datetime(2026, 4, 2, 9, 0, 0, 120000, tzinfo=UTC)
ID = "b1d00000-0000-4000-8000-{:012d}"


async def seed(world: World) -> None:
    ann, ben, shared = world.people["ann"], world.people["ben"], world.projects["shared"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    for number, code, owner, scope, project in (
        (1, "c-own", ann, "personal", None),
        (2, "a-global", ben, "global", shared),
        (3, "b-role", None, "role", world.projects["own"]),
        (4, "d-bens", ben, "personal", None),
    ):
        await world.add(
            "oe_bi_dashboards_report_definition",
            id=ID.format(number),
            code=code,
            name=f"Bericht «{code}»",
            description="",
            owner_user_id=owner,
            source_modules=json.dumps(["boq"]),
            query_spec_json=record,
            output_format="pdf",
            template_ref=None if number % 2 else "t",
            scope=scope,
            project_id=project,
        )
    # Each schedule has its own next run and only one has none.
    for number, report, project, days in ((1, 1, None, 3), (2, 2, shared, 1), (3, 2, None, None), (4, 4, None, 2)):
        await world.add(
            "oe_bi_dashboards_report_schedule",
            id=ID.format(100 + number),
            report_definition_id=ID.format(report),
            frequency="weekly",
            day_of_week=None if days is None else days,
            time_of_day="08:00",
            timezone="Europe/Berlin",
            recipients_json=json.dumps([{"type": "email", "value": "a@example.com"}]),
            enabled=number != 3,
            next_run_at=None if days is None else START + timedelta(days=days),
            filter_overrides_json=record,
            project_id=project,
        )
    for number, name, owner, scope, module, readers, project in (
        (1, "c mine", ann, "personal", "boq", [], None),
        (2, "a global", ben, "global", "risk", [], shared),
        (3, "b shared with ann", ben, "personal", "boq", [ann], None),
        (4, "d bens", ben, "personal", "boq", [], None),
        (5, "0 shared, sorted after the own ones", None, "personal", "boq", [ann], None),
    ):
        await world.add(
            "oe_bi_dashboards_saved_filter",
            id=ID.format(200 + number),
            name=name,
            owner_user_id=owner,
            scope=scope,
            module=module,
            filter_json=record,
            is_default=number == 1,
            shared_with_user_ids_json=json.dumps(readers),
            project_id=project,
        )
    await add_definitions(world)


async def add_definitions(world: World) -> None:
    ann, ben, shared = world.people["ann"], world.people["ben"], world.projects["shared"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    for number, code, category, target, project in (
        (1, "b.own", "cost", Decimal("1.5"), shared),
        (2, "a.all", "safety", None, None),
        (3, "c.other", "cost", Decimal(0), world.projects["own"]),
    ):
        await world.add(
            "oe_bi_dashboards_kpi_definition",
            id=ID.format(300 + number),
            code=code,
            name=f"KPI «{code}»",
            description="",
            formula_ref="spec",
            source_modules=json.dumps(["boq"]),
            unit="ratio",
            target_default=target,
            aggregation="last",
            category=category,
            is_system=number == 2,
            scope="project",
            spec_json=record,
            project_id=project,
        )
    for number, name, owner, scope, project in (
        (1, "mine", ann, "personal", None),
        (2, "for all", ben, "global", shared),
        (3, "for a role", None, "role", world.projects["own"]),
        (4, "bens", ben, "personal", None),
    ):
        await world.add(
            "oe_bi_dashboards_dashboard",
            id=ID.format(400 + number),
            name=name,
            description="",
            owner_user_id=owner,
            scope=scope,
            role_ref="manager" if scope == "role" else None,
            project_id=project,
            layout_json=record,
            is_default=number == 1,
            refresh_interval_seconds=300,
            cross_filter_enabled=False,
        )


def named(key: str, *wanted: str):  # noqa: ANN201
    return lambda body: [item[key] for item in body] == list(wanted)


def schedules(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(100 + n) for n in numbers]


def shared_cases(what: str, path: str) -> list[Case]:
    return [
        Case(f"{what}, German", path, headers={"Accept-Language": "de"}),
        Case(f"{what} of a project", path + "?project_id={shared}"),
        Case(f"{what} of a foreign project", path + "?project_id={foreign}", who="stranger", expect=404),
        Case(f"{what} of a project that is none", path + "?project_id=nothing", expect=422, by="python"),
    ]


EMPTY = [
    Case(f"nothing under {path}", path, check=lambda body: body == [])
    for path in (KPIS, DASHBOARDS, REPORTS, SCHEDULES, FILTERS)
]
CASES = [
    Case("every definition by code", KPIS, check=named("code", "a.all", "b.own", "c.other")),
    *shared_cases("definitions", KPIS),
    Case("definitions of one category", KPIS + "?category=cost", check=named("code", "b.own", "c.other")),
    Case("definitions of an unknown category", KPIS + "?category=nothing", check=lambda body: body == []),
    Case("own and common dashboards", DASHBOARDS, check=named("name", "for all", "mine", "for a role")),
    *shared_cases("dashboards", DASHBOARDS),
    Case("own and common reports by code", REPORTS, check=named("code", "a-global", "b-role", "c-own")),
    *shared_cases("reports", REPORTS),
    Case("reports of one project", REPORTS + "?project_id={shared}", check=named("code", "a-global", "c-own")),
    Case("schedules by next run", SCHEDULES, check=schedules(2, 1, 3)),
    *shared_cases("schedules", SCHEDULES),
    Case(
        "own and common filters before the shared ones",
        FILTERS,
        check=named("name", "a global", "c mine", "0 shared, sorted after the own ones", "b shared with ann"),
    ),
    *shared_cases("filters", FILTERS),
    Case(
        "filters of one module",
        FILTERS + "?module=boq",
        check=named("name", "c mine", "0 shared, sorted after the own ones", "b shared with ann"),
    ),
    Case("filters of an unknown module", FILTERS + "?module=nothing", check=lambda body: body == []),
]
CASES += shipped.cases(
    "/api/v1/bi-dashboards/dashboard-templates",
    "/api/v1/bi-dashboards/widget-types",
    "/api/v1/bi-dashboards/kpis/spec-catalog",
    "/api/v1/bi-dashboards/performance/presets",
)
