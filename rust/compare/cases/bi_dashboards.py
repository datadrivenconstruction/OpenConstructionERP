"""BI dashboards: saved reports, their schedules and saved filters, as each caller may see them."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = [
    "oe_bi_dashboards_report_schedule",
    "oe_bi_dashboards_report_definition",
    "oe_bi_dashboards_saved_filter",
]
ROOT = "/api/v1/bi-dashboards/"
REPORTS, SCHEDULES, FILTERS = ROOT + "reports", ROOT + "report-schedules", ROOT + "saved-filters"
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


EMPTY = [Case(f"nothing under {path}", path, check=lambda body: body == []) for path in (REPORTS, SCHEDULES, FILTERS)]
CASES = [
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
