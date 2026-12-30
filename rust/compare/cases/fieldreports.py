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
#: What the writes delete: a draft with one line in each log, and a template of a project of its own.
LOGGED, WORKER, MACHINE, THEIRS = (f"f1e20000-0000-4000-8000-00000000000{i}" for i in range(4))
#: Two documents of the shared project and one of another.
PLAN, PHOTO, ELSEWHERE = (f"f1e30000-0000-4000-8000-00000000000{i}" for i in range(3))
LINK = REPORTS + "{report_id}/link-documents/"

QUERY = {REPORTS + "calendar/": "&month=2026-05"}
BASE = {
    REPORTS + "{report_id}": REPORTS + FULL,
    ROOT + "/templates/{template_id}": f"{ROOT}/templates/{TEMPLATE}?project_id={{shared}}",
    "DELETE " + REPORTS + "{report_id}": REPORTS + BARE,
    "DELETE " + ROOT + "/workforce/{entry_id}": f"{ROOT}/workforce/{WORKER}",
    "DELETE " + ROOT + "/equipment/{entry_id}": f"{ROOT}/equipment/{MACHINE}",
}
BODY = {
    "POST " + ROOT + "/templates/": {
        "project_id": "{project_id}",
        "name": " Weekly ",
        "fields": [{"key": "crew", "label": "Crew", "type": "number"}],
    },
    "PATCH " + ROOT + "/templates/{template_id}": {"name": "Renamed"},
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


async def to_delete(world: World) -> None:
    """Rows only the writes ask for. The day and the project keep them out of what the reads count."""
    await report(world, "shared", date(2019, 3, 3), id=LOGGED)
    await world.add(
        "oe_fieldreports_workforce",
        id=WORKER,
        field_report_id=LOGGED,
        worker_type="mason",
        headcount=1,
        hours_worked="8",
        overtime_hours="0",
        metadata="{}",
    )
    await world.add(
        "oe_fieldreports_equipment",
        id=MACHINE,
        field_report_id=LOGGED,
        equipment_description="crane",
        hours_operational="1",
        hours_standby="0",
        hours_breakdown="0",
    )
    await template(world, "foreign", "theirs", [], id=THEIRS)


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
    await to_delete(world)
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


WRITTEN = "oe_fieldreports_template"
NEW = {f"INSERT {WRITTEN}": 1}
CHANGED = {f"UPDATE {WRITTEN}": 1}
OF = "?project_id={shared}"
ONE = TEMPLATES + TEMPLATE + OF
GERMAN = {"Accept-Language": "de"}


def create(what: str, expect: int = 201, project: str = "{shared}", **how: Any) -> Case:
    """A new template. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together", "headers") if key in how}
    body = {"project_id": project, "name": "New", **how}
    case.setdefault("leaves", NEW if expect == 201 and "again" not in case and "together" not in case else {})
    return Case(what, TEMPLATES, method="POST", expect=expect, body=body, **case)


def change(name: str, body: Any, expect: int = 200, path: str = ONE, **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(name, path, method="PATCH", expect=expect, body=body, **how)


def delete(name: str, path: str, expect: int = 204, gone: tuple[str, ...] = (), **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE oe_fieldreports_{table}": 1 for table in gone})
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


FIELD = {"key": "crew", "label": "Crew"}
CASES += [
    create(
        "every part",
        name="  Bautagebuch ",
        description="Müller \u2013 Süd",
        report_type="safety",
        fields=[
            {
                "key": "a_1",
                "label": "Lage",
                "type": "select",
                "required": True,
                "options": ["gut", ""],
                "placeholder": "p",
                "help_text": "h",
                "extra": 1,
            },
            FIELD,
        ],
        is_active=False,
        metadata={"z": 1, "a": [None, 0.5]},
        check=lambda body: body["name"] == "Bautagebuch" and body["fields"][1]["type"] == "text",
    ),
    create("defaults", check=lambda body: body["report_type"] == "daily" and body["fields"] == []),
    create("no description", description=None),
    create("a foreign project", 404, project="{foreign}", who="stranger"),
    create("a foreign project, German", 404, project="{foreign}", who="stranger", headers=GERMAN),
    create("by a viewer", 403, who="viewer"),
    *(
        create(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "no name": {"name": None},
            "an empty name": {"name": "   "},
            "a long name": {"name": "x" * 201},
            "a type that is none": {"report_type": "weekly"},
            "no type": {"report_type": None},
            "no fields": {"fields": None},
            "a field without a label": {"fields": [{"key": "a"}]},
            "a key with a space": {"fields": [{"key": "a b", "label": "x"}]},
            "a flag that is null": {"is_active": None},
        }.items()
    ),
    create("a label with spaces around it", by="python", fields=[{"key": "a", "label": " x "}]),
    create("sent twice", again=201, leaves={f"INSERT {WRITTEN}": 2}),
    create("sent four times at once", together=4, leaves={f"INSERT {WRITTEN}": 4}),
    change("another name", {"name": "Wöchentlich"}),
    change("the same name", {"name": "Täglich"}),
    change("nothing", {}, leaves={}, check=lambda body: body["name"] == "Täglich"),
    change("other fields", {"fields": [FIELD]}, check=lambda body: len(body["fields"]) == 1),
    change("no field left", {"fields": []}),
    change(
        "every part",
        {"description": None, "report_type": "concrete_pour", "is_active": False, "metadata": {"c": 3, "b": 9}},
        check=lambda body: list(body["metadata"].items()) == [("a", 2), ("b", 9), ("c", 3)],
    ),
    change("a name that is null", {"name": None}, 0, by="python"),
    change("a long name", {"name": "x" * 201}, 422, by="python"),
    change("a built-in template", {}, 400, TEMPLATES + "builtin:daily" + OF, by="python"),
    change("an unknown template", {}, 404, TEMPLATES + UNKNOWN + OF, by="python"),
    change("a template beside its project", {}, 404, TEMPLATES + THEIRS + OF, by="python"),
    change("a template of a foreign project", {}, 404, TEMPLATES + THEIRS + "?project_id={foreign}", who="stranger"),
    change("no project named", {}, 422, TEMPLATES + TEMPLATE, by="python"),
    change("by a viewer", {}, 403, who="viewer"),
    change("changed twice", {"name": "x"}, again=200, leaves={"UPDATE oe_fieldreports_template": 2}),
    change("changed four times at once", {"name": "x"}, together=4),
    delete("a template", ONE, gone=("template",)),
    delete("a template by an editor", ONE, 403, who="ann"),
    delete("a built-in template", TEMPLATES + "builtin:daily" + OF, 400, by="python"),
    delete("an unknown template", TEMPLATES + UNKNOWN + OF, 404, by="python"),
    delete("a template of a foreign project", TEMPLATES + THEIRS + "?project_id={foreign}", 404, who="stranger"),
    delete("a template beside its project", TEMPLATES + THEIRS + OF, 404, by="python"),
    delete("a template deleted twice", ONE, gone=("template",), again=404),
    delete("a template deleted at once", ONE, 0, ("template",), together=4, statuses=(204, 404)),
    delete("a draft report", REPORTS + BARE, gone=("report",)),
    delete("a report with its logs", REPORTS + LOGGED, gone=("report", "workforce", "equipment")),
    delete("an approved report", REPORTS + FULL, 400),
    delete("an approved report, German", REPORTS + FULL, 400, headers=GERMAN),
    delete("an unknown report", REPORTS + UNKNOWN, 404),
    delete("a report of a foreign project", REPORTS + FOREIGN, 404, who="stranger"),
    delete("a report by an editor", REPORTS + BARE, 403, who="ann"),
    delete("a report id that is none", REPORTS + "nothing", 0, by="python"),
    delete("a report deleted twice", REPORTS + BARE, gone=("report",), again=404),
    delete("a report deleted at once", REPORTS + BARE, 0, ("report",), together=4, statuses=(204, 404)),
    *(
        case
        for log, id in (("workforce", WORKER), ("equipment", MACHINE))
        for path in (f"{ROOT}/{log}/",)
        for case in (
            delete(f"a {log} line", path + id, gone=(log,)),
            delete(f"an unknown {log} line", path + UNKNOWN, 404),
            delete(f"an unknown {log} line, German", path + UNKNOWN, 404, headers=GERMAN),
            delete(f"a {log} line by an editor", path + id, 403, who="ann"),
            delete(f"a {log} line of a project of others", path + id, 404, who="stranger"),
            delete(f"a {log} line deleted twice", path + id, gone=(log,), again=404),
            delete(f"a {log} line deleted at once", path + id, 0, (log,), together=4, statuses=(204, 404)),
        )
    ),
]


# ── Documents linked to a draft ──

BASE |= {"POST " + LINK: REPORTS + LOGGED + "/link-documents/"}
BODY |= {"POST " + LINK: {"document_ids": [PLAN]}}


def link(name: str, ids: Any, expect: int = 200, report_id: str = LOGGED, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_fieldreports_report": 1} if expect == 200 else {})
    path = f"{REPORTS}{report_id}/link-documents/"
    return Case(name, path, method="POST", body={"document_ids": ids}, expect=expect, who=who, **how)


async def sent_in(world: World) -> None:
    await world.db.execute("UPDATE oe_fieldreports_report SET status = 'submitted' WHERE id = $1", LOGGED)


async def filed(world: World) -> None:
    """The documents to link. Other modules count the documents, so they are not seeded."""
    for document, project in ((PLAN, "shared"), (PHOTO, "shared"), (ELSEWHERE, "foreign")):
        await world.fill("oe_documents_document", id=document, project_id=world.projects[project])


async def linked_already(world: World) -> None:
    await filed(world)
    sql = "UPDATE oe_fieldreports_report SET document_ids = $2::json WHERE id = $1"
    await world.db.execute(sql, LOGGED, json.dumps([PHOTO, "an old link"]))


CASES += [
    link("documents linked", [PLAN, PHOTO, PLAN], before=filed),
    link("documents linked after those held", [PLAN, PHOTO], before=linked_already),
    link("documents to a report sent in", [PLAN], 400, before=sent_in),
    link("a document of another project", [PLAN, ELSEWHERE], 422, by="python", before=filed),
    link("a link that is no id", ["plan"], 0, by="python", leaves={"UPDATE oe_fieldreports_report": 1}),
    link("no document at all", [], 422, by="python"),
    link("documents of an unknown report", [PLAN], 404, UNKNOWN),
    link("documents linked by a viewer", [PLAN], 403, who="viewer"),
    link("documents linked from outside", [PLAN], 404, who="stranger"),
]
