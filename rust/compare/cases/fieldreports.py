"""Field reports: the counts and the month of a project, one report, its logs and the templates."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_fieldreports_workforce",
    "oe_fieldreports_equipment",
    "oe_fieldreports_report",
    "oe_fieldreports_template",
]
ROOT = "/api/v1/fieldreports"
REPORTS = ROOT + "/reports/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "f1e10000-0000-4000-8000-00000000000{}"
FULL, BARE, FOREIGN, TEMPLATE, PLAIN, ODD, ARCHIVED = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(9)

QUERY = {REPORTS + "calendar/": "&month=2026-05"}
BASE = {
    REPORTS + "{report_id}": REPORTS + FULL,
    ROOT + "/templates/{template_id}": f"{ROOT}/templates/{TEMPLATE}?project_id={{shared}}",
}

_MANY = """
    INSERT INTO oe_fieldreports_report (id, created_at, updated_at, project_id, report_date, report_type,
                                        weather_condition, workforce, work_performed, delay_hours, status)
    SELECT gen_random_uuid()::text, $1, $1, $2, date '2020-01-01' + i / 4,
           CASE WHEN i % 9 = 0 THEN 'safety' ELSE 'daily' END, 'clear',
           ('[{"trade": "mason", "count": ' || i % 7 || ', "hours": ' || i % 10 || '.1}]')::json, 'work ' || i,
           i % 3 / 10.0, CASE WHEN i % 4 = 0 THEN 'draft' ELSE 'approved' END
      FROM generate_series(1, $3::int) AS i"""


async def report(world: World, project: str, day: date, **values: Any) -> str:
    row = {
        "project_id": world.projects[project],
        "report_date": day,
        "report_type": "daily",
        "weather_condition": "clear",
        "work_performed": "",
        "delay_hours": 0.0,
        "status": "draft",
        "created_at": START,
        "updated_at": START,
        **values,
    }
    return await world.add("oe_fieldreports_report", **row)


async def template(world: World, project: str, name: str, fields: list[Any], **values: Any) -> str:
    return await world.add(
        "oe_fieldreports_template",
        project_id=world.projects[project],
        name=name,
        report_type=values.pop("report_type", "daily"),
        fields=json.dumps(fields),
        is_active=values.pop("is_active", True),
        **values,
    )


async def add_odd(world: World) -> None:
    """Values only Python can answer, in projects no other case counts on."""
    crew = json.dumps([{"count": "3", "hours": 8}])
    await report(world, "company", date(2026, 5, 5), id=ODD, workforce=crew, photos="[1]")
    await template(world, "company", "odd", [{"key": "a b", "label": "x"}])


async def seed(world: World) -> None:
    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000))
    await report(
        world,
        "shared",
        date(2026, 5, 4),
        id=FULL,
        report_type="inspection",
        weather_condition="rain",
        temperature_c=-3.25,
        wind_speed="5 m/s",
        precipitation="",
        humidity=0,
        workforce=json.dumps(
            [
                {"trade": "Maurer \u2013 Süd", "count": 3, "hours": 7.1},
                {"count": None, "hours": 8},
                {"count": True, "hours": 0.2},
                {"count": 2},
                {"count": [1], "hours": 5},
            ]
        ),
        equipment_on_site='["Kran", ""]',
        work_performed='Beton "C30/37"\n\u2028 gegossen',
        delays="",
        delay_hours=2.5,
        visitors="v",
        deliveries="d",
        safety_incidents="none",
        materials_used='["Stahl"]',
        photos='["a/b.jpg"]',
        notes="n",
        signature_by="Ü",
        signature_data="data:image/png;base64,AA==",
        status="approved",
        approved_by=world.people["ben"],
        approved_at=START + timedelta(microseconds=1),
        document_ids='["d1", "d2"]',
        created_by=world.people["ann"],
        metadata=json.dumps({"z": 1, "a": {"n": 0.1}}),
    )
    await report(world, "shared", date(2026, 5, 31), id=BARE, delay_hours=0.05)
    for at in range(3):
        # The same day more than once, and the days beside the month.
        await report(world, "shared", date(2026, 5, 20), work_performed=f"tie {at}")
    await report(world, "shared", date(2026, 4, 30), work_performed="April")
    await report(world, "shared", date(2026, 6, 1), work_performed="June")
    await report(world, "shared", date(2025, 12, 31), work_performed="December")
    await report(world, "foreign", date(2026, 5, 2), id=FOREIGN)
    await report(world, "archived", date(2026, 5, 2), id=ARCHIVED)

    for at in range(4):
        await world.add(
            "oe_fieldreports_workforce",
            field_report_id=FULL,
            worker_type=f"type {at}",
            company="Bau GmbH" if at else None,
            headcount=at,
            hours_worked="8.0" if at else "0",
            overtime_hours="1,5" if at == 2 else "0",
            wbs_id="w" if at else None,
            cost_category="" if at else None,
            metadata='{"b": 1.50, "a": []}',
        )
        await world.add(
            "oe_fieldreports_equipment",
            field_report_id=FULL,
            equipment_description=f"Bagger {at}",
            equipment_type="excavator" if at else None,
            hours_operational=str(at),
            hours_standby="0",
            hours_breakdown="0.25",
            operator_name="Ö" if at else None,
        )

    await template(
        world,
        "shared",
        "Täglich",
        [
            {"key": "crew", "label": "Crew", "type": "number", "required": True, "extra": 1},
            {"label": "Zustand", "key": "state", "type": "select", "options": ["gut", "schlecht"], "help_text": "h"},
        ],
        id=TEMPLATE,
        description="",
        created_by=world.people["ann"],
        metadata='{"b": 1, "a": 2}',
        created_at=START,
    )
    for at in range(3):
        await template(world, "shared", f"same moment {at}", [], id=PLAIN if at == 0 else ID.format(6 + at))
    await world.db.execute("UPDATE oe_fieldreports_template SET created_at = $1 WHERE id <> $2", START, TEMPLATE)
    await world.db.execute(
        "UPDATE oe_fieldreports_template SET created_at = $1 WHERE id = $2", START + timedelta(days=1), TEMPLATE
    )
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


SUMMARY = REPORTS + "summary/?project_id="
MONTH = REPORTS + "calendar/?project_id={shared}&month="
TEMPLATES = ROOT + "/templates/"
EMPTY = [
    Case("no reports", SUMMARY + "{shared}", check=lambda body: body["total"] == 0 and body["by_status"] == {}),
    Case("an empty month", MONTH + "2026-05", check=size(0)),
    Case("built-in templates only", TEMPLATES + "?project_id={shared}", check=size(3)),
]
CASES = [
    Case("counts", SUMMARY + "{shared}", check=lambda body: body["by_type"]["inspection"] == 1),
    Case("counts, German", SUMMARY + "{shared}", headers={"Accept-Language": "de"}),
    Case("counts of one report", SUMMARY + "{own}", who="lead", check=lambda body: body["total"] == 0),
    Case("a month", MONTH + "2026-05", check=size(5)),
    Case("a full month", MONTH + "2020-02"),
    Case("the last month of a year", MONTH + "2025-12", check=size(1)),
    Case("a month without reports", MONTH + "1999-01", check=size(0)),
    *(
        Case(f"month {month!r}", MONTH + month, expect=0, by="python")
        for month in ("2026-13", "2026-5", "2026-00", "", "x", "2026-05-01", "0000-01")
    ),
    Case("no month", REPORTS + "calendar/?project_id={shared}", expect=422, by="python"),
    Case(
        "no month of a foreign project",
        REPORTS + "calendar/?project_id={foreign}",
        who="stranger",
        expect=422,
        by="python",
    ),
    Case("a full report", REPORTS + FULL, check=lambda body: body["temperature_c"] == -3.25),
    Case("a bare report", REPORTS + BARE, check=lambda body: body["workforce"] == [] and body["delay_hours"] == 0.05),
    Case("a report, German", REPORTS + FULL, headers={"Accept-Language": "de"}),
    Case("unknown report", REPORTS + UNKNOWN, expect=404),
    Case("foreign report", REPORTS + FOREIGN, who="stranger", expect=404),
    Case("foreign report, viewer", REPORTS + FOREIGN, who="viewer", expect=404),
    Case("foreign report, administrator", REPORTS + FOREIGN, who="admin"),
    Case("report of an archived project", REPORTS + ARCHIVED, who="lead"),
    Case("report id that is none", REPORTS + "nothing", expect=400, by="python"),
    Case("report id in capitals", REPORTS + FULL.upper(), by="python"),
    *(
        case
        for log in ("workforce", "equipment")
        for case in (
            Case(f"{log} log", f"{REPORTS}{FULL}/{log}/", check=size(4)),
            Case(f"empty {log} log", f"{REPORTS}{BARE}/{log}/", check=size(0)),
            Case(f"{log} log of an unknown report", f"{REPORTS}{UNKNOWN}/{log}/", expect=404),
            Case(f"{log} log of a foreign report", f"{REPORTS}{FOREIGN}/{log}/", who="stranger", expect=404),
            Case(f"{log} log of no report", f"{REPORTS}x/{log}/", expect=400, by="python"),
        )
    ),
    Case("templates", TEMPLATES + "?project_id={shared}", check=lambda body: body[3]["name"] == "Täglich"),
    Case("templates, German", TEMPLATES + "?project_id={shared}", headers={"Accept-Language": "de"}),
    Case("a template", f"{TEMPLATES}{TEMPLATE}?project_id={{shared}}", check=lambda body: len(body["fields"]) == 2),
    Case("a template without fields", f"{TEMPLATES}{PLAIN}?project_id={{shared}}"),
    Case("a template of another project", f"{TEMPLATES}{PLAIN}?project_id={{foreign}}", who="stranger", expect=404),
    Case(
        "a template beside its project",
        f"{TEMPLATES}{PLAIN}?project_id={{own}}",
        who="lead",
        expect=404,
        by="python",
    ),
    Case("unknown template", f"{TEMPLATES}{UNKNOWN}?project_id={{shared}}", expect=404, by="python"),
    Case("a template of no project", TEMPLATES + TEMPLATE, expect=0, by="python"),
    Case("a report with odd values", REPORTS + ODD, who="lead", expect=0, by="python", before=add_odd),
    Case("hours stored as text", SUMMARY + "{company}", who="lead", expect=0, by="python"),
    Case("a template with odd fields", TEMPLATES + "?project_id={company}", who="lead", expect=0, by="python"),
]
