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
    "oe_documents_document",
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
#: Reports to submit and to approve, one of them silent, and a document of the project of the first.
HANDED_IN, SILENT, PLAIN_CREW, PAPER, THEIR_PAPER = (f"f1e40000-0000-4000-8000-00000000000{i}" for i in range(5))

QUERY = {REPORTS + "calendar/": "&month=2026-05"}
BASE = {
    REPORTS + "{report_id}": REPORTS + FULL,
    REPORTS + "{report_id}/documents/": f"{REPORTS}{FULL}/documents/",
    ROOT + "/templates/{template_id}": f"{ROOT}/templates/{TEMPLATE}?project_id={{shared}}",
    "DELETE " + REPORTS + "{report_id}": REPORTS + BARE,
    "PATCH " + REPORTS + "{report_id}": REPORTS + LOGGED,
    "DELETE " + ROOT + "/workforce/{entry_id}": f"{ROOT}/workforce/{WORKER}",
    "DELETE " + ROOT + "/equipment/{entry_id}": f"{ROOT}/equipment/{MACHINE}",
    "PATCH " + ROOT + "/workforce/{entry_id}": f"{ROOT}/workforce/{WORKER}",
    "PATCH " + ROOT + "/equipment/{entry_id}": f"{ROOT}/equipment/{MACHINE}",
    "POST " + REPORTS + "{report_id}/workforce/": f"{REPORTS}{LOGGED}/workforce/",
    "POST " + REPORTS + "{report_id}/equipment/": f"{REPORTS}{LOGGED}/equipment/",
    "POST " + REPORTS + "{report_id}/link-documents/": f"{REPORTS}{LOGGED}/link-documents/",
    "POST " + REPORTS + "{report_id}/submit/": f"{REPORTS}{LOGGED}/submit/",
    "POST " + REPORTS + "{report_id}/approve/": f"{REPORTS}{HANDED_IN}/approve/",
}
BODY = {
    "POST " + ROOT + "/templates/": {
        "project_id": "{project_id}",
        "name": " Weekly ",
        "fields": [{"key": "crew", "label": "Crew", "type": "number"}],
    },
    "POST " + REPORTS: {"project_id": "{project_id}", "report_date": "2026-05-06"},
    "PATCH " + ROOT + "/templates/{template_id}": {"name": "Renamed"},
    "PATCH " + REPORTS + "{report_id}": {"notes": "n"},
    "PATCH " + ROOT + "/workforce/{entry_id}": {"headcount": 2},
    "PATCH " + ROOT + "/equipment/{entry_id}": {"hours_standby": "2"},
    "POST " + REPORTS + "{report_id}/workforce/": {"field_report_id": UNKNOWN, "worker_type": "mason"},
    "POST " + REPORTS + "{report_id}/equipment/": {"field_report_id": UNKNOWN, "equipment_description": "crane"},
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


#: A draft with a delay nobody explained, a day to come, and lines that already break a rule.
LATE, LONG_CREW, LONG_KIT = (f"f1e30000-0000-4000-8000-00000000000{i}" for i in range(3))


async def broken(world: World) -> None:
    await report(world, "mine", date(2099, 1, 1), id=LATE, delay_hours=2.5)
    values = {"field_report_id": LATE, "metadata": "{}"}
    await world.fill(
        "oe_fieldreports_workforce", id=LONG_CREW, worker_type="mason", headcount=2, hours_worked="60", **values
    )
    await world.fill(
        "oe_fieldreports_equipment", id=LONG_KIT, equipment_description="crane", hours_operational="30", **values
    )


async def to_submit(world: World) -> None:
    crew = [{"trade": "mason", "count": 2, "hours": 7.5}, {"worker_type": "x", "hours": 3, "cost_rate": 1.5}]
    said = {"work_performed": "Walls", "created_by": world.people["ann"]}
    await report(world, "shared", date(2019, 3, 4), id=HANDED_IN, status="submitted", **said)
    await report(world, "shared", date(2019, 3, 5), id=SILENT, delay_hours=1.5)
    await report(
        world, "shared", date(2019, 3, 6), id=PLAIN_CREW, workforce=json.dumps(crew), safety_incidents=" cut ",
        metadata=json.dumps({"schedule_progress": [{"activity_id": "a", "percent": 5}]}),
    )  # fmt: skip
    await world.fill(
        "oe_fieldreports_workforce", field_report_id=HANDED_IN, worker_type="mason", headcount=2, hours_worked="16",
        overtime_hours="1.5", metadata=json.dumps({"resource_id": "r", "cost_rate": 42.5, "currency": "EUR"}),
    )  # fmt: skip
    for id, project in ((PAPER, "mine"), (THEIR_PAPER, "foreign")):
        await world.fill("oe_documents_document", id=id, project_id=world.projects[project], name="Plan")


async def hours_as_text(world: World) -> None:
    text = "jsonb_set(workforce::jsonb, '{1,hours}', '\"3\"')::json"
    await world.db.execute(f"UPDATE oe_fieldreports_report SET workforce = {text} WHERE id = $1", PLAIN_CREW)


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
    await to_submit(world)
    await broken(world)
    await link_papers(world)
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


SUMMARY = REPORTS + "summary/?project_id="
MONTH = REPORTS + "calendar/?project_id={shared}&month="
TEMPLATES = ROOT + "/templates/"
LISTED = REPORTS + "?project_id={shared}"
EMPTY = [
    Case("no reports in the list", LISTED, check=size(0)),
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


async def arrive(world: World) -> None:
    """The documents to link. Other modules count the documents, so they are not seeded."""
    for document, project in ((PLAN, "shared"), (PHOTO, "shared"), (ELSEWHERE, "foreign")):
        await world.fill("oe_documents_document", id=document, project_id=world.projects[project])


async def leave(world: World) -> None:
    number = "jsonb_set(workforce::jsonb, '{1,hours}', '3')::json"
    await world.db.execute(f"UPDATE oe_fieldreports_report SET workforce = {number} WHERE id = $1", PLAIN_CREW)
    await world.db.execute("DELETE FROM oe_documents_document WHERE id = ANY($1)", [PLAN, PHOTO, ELSEWHERE])


async def linked_already(world: World) -> None:
    sql = "UPDATE oe_fieldreports_report SET document_ids = $2::json WHERE id = $1"
    await world.db.execute(sql, LOGGED, json.dumps([PHOTO, "an old link"]))


CASES += [
    link("documents linked", [PLAN, PHOTO, PLAN]),
    link("documents linked after those held", [PLAN, PHOTO], before=linked_already),
    link("documents to a report sent in", [PLAN], 400, HANDED_IN),
    link("a document of another project", [PLAN, ELSEWHERE], 422, by="python"),
    link("a link that is no id", ["plan"]),
    link("no document at all", [], 422, by="python"),
    link("documents of an unknown report", [PLAN], 404, UNKNOWN),
    link("documents linked by a viewer", [PLAN], 403, who="viewer"),
    link("documents linked from outside", [PLAN], 404, who="stranger"),
]
# ── Lines of the logs, with the rules of the module ──

CREW, KIT = "oe_fieldreports_workforce", "oe_fieldreports_equipment"


def line(name: str, table: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    method = "POST" if path.startswith(REPORTS) else "PATCH"
    if expect == 200:
        how.setdefault("leaves", {("INSERT " if method == "POST" else "UPDATE ") + table: 1})
        expect = 201 if method == "POST" else 200
    elif expect not in (0, 201):
        how.setdefault("leaves", {})
    return Case(f"line: {name}", path, method=method, expect=expect, body=body, **how)


def says(**params: str):  # noqa: ANN201
    return lambda body: body["detail"]["errors"][0]["params"] == params


def warns(count: int):  # noqa: ANN201
    return lambda body: len(body["detail"]["warnings"]) == count


CREW_OF, KIT_OF = REPORTS + LOGGED + "/workforce/", REPORTS + LOGGED + "/equipment/"
A_CREW, A_KIT = f"{ROOT}/workforce/{WORKER}", f"{ROOT}/equipment/{MACHINE}"
MASON = {"field_report_id": LOGGED, "worker_type": "mason", "headcount": 2}
CRANE = {"field_report_id": LOGGED, "equipment_description": "crane"}
FULL_CREW = {
    **MASON,
    "worker_type": " Maurer \u2013 S\u00fcd ",
    "company": "",
    "hours_worked": " 48 ",
    "overtime_hours": "0",
    "wbs_id": "w",
    "cost_category": None,
    "metadata": {"b": 1.5, "a": [None]},
    "more": 1,
}
FULL_KIT = {
    **CRANE,
    "equipment_type": "crawler",
    "hours_operational": "20",
    "hours_standby": "4",
    "hours_breakdown": "x",
    "operator_name": "\u00d6",
    "metadata": {"z": 1},
}
CASES += [
    line("a crew", CREW, CREW_OF, FULL_CREW, check=lambda body: body["hours_worked"] == "48"),
    line("a crew, defaults", CREW, CREW_OF, {"field_report_id": UNKNOWN, "worker_type": "x"}),
    line("a crew on an approved report", CREW, REPORTS + FULL + "/workforce/", MASON),
    line(
        "a crew that works too long",
        CREW,
        CREW_OF,
        {**MASON, "hours_worked": "48", "overtime_hours": "0.5"},
        422,
        check=says(item="mason", hours="24.2"),
    ),
    line("a crew that works too long, German", CREW, CREW_OF, {**MASON, "hours_worked": "99"}, 422, headers=GERMAN),
    line("hours that are no number", CREW, CREW_OF, {**MASON, "hours_worked": "1,5", "overtime_hours": ""}),
    line("hours without an end", CREW, CREW_OF, {**MASON, "hours_worked": "nan"}, by="python"),
    line("a crew of nobody", CREW, CREW_OF, {**MASON, "headcount": 0, "hours_worked": "99"}),
    line(
        "a crew too long in a report that warns",
        CREW,
        REPORTS + LATE + "/workforce/",
        {**MASON, "hours_worked": "99"},
        422,
        check=warns(2),
    ),
    line(
        "a crew in a report that warns, German",
        CREW,
        REPORTS + LATE + "/workforce/",
        {**MASON, "hours_worked": "99"},
        422,
        headers=GERMAN,
    ),
    line("a good crew beside a broken one", CREW, REPORTS + LATE + "/workforce/", MASON),
    line("a machine", KIT, KIT_OF, FULL_KIT),
    line("a machine, defaults", KIT, KIT_OF, CRANE),
    line(
        "a machine that runs too long",
        KIT,
        KIT_OF,
        {**CRANE, "hours_operational": "20", "hours_standby": "4.25", "hours_breakdown": "1"},
        422,
        check=says(item="crane", hours="25.2"),
    ),
    line("a machine that runs too long, German", KIT, KIT_OF, {**CRANE, "hours_standby": "25"}, 422, headers=GERMAN),
    line(
        "every field of a crew",
        CREW,
        A_CREW,
        {
            "worker_type": "roofer",
            "company": "A",
            "headcount": 3,
            "hours_worked": "24",
            "overtime_hours": "1",
            "wbs_id": None,
            "cost_category": "c",
            "metadata": {"b": 1, "a": 2},
        },
    ),
    line("the same crew", CREW, A_CREW, {"headcount": 1}),
    line("nothing of a crew", CREW, A_CREW, {}, leaves={}),
    line("a crew that now works too long", CREW, A_CREW, {"hours_worked": "24.1"}, 422),
    line("a broken crew renamed", CREW, f"{ROOT}/workforce/{LONG_CREW}", {"worker_type": "x"}, 422),
    line("a broken crew, another field", CREW, f"{ROOT}/workforce/{LONG_CREW}", {"company": "x"}),
    line(
        "every field of a machine",
        KIT,
        A_KIT,
        {
            "equipment_description": "digger",
            "equipment_type": None,
            "hours_operational": "1",
            "hours_standby": "2",
            "hours_breakdown": "3",
            "operator_name": "O",
            "metadata": {},
        },
    ),  # fmt: skip
    line("nothing of a machine", KIT, A_KIT, {}, leaves={}),
    line("a machine that now runs too long", KIT, A_KIT, {"hours_standby": "24"}, 422),
    line("a broken machine, the same hours", KIT, f"{ROOT}/equipment/{LONG_KIT}", {"hours_standby": "0"}),
    line("a broken machine, worse", KIT, f"{ROOT}/equipment/{LONG_KIT}", {"hours_standby": "1"}, 422),
    *(
        case
        for table, new, one, first, change in (
            (CREW, "workforce", A_CREW, MASON, {"company": "x"}),
            (KIT, "equipment", A_KIT, CRANE, {"operator_name": "x"}),
        )
        for of in (REPORTS + LOGGED + f"/{new}/",)
        for case in (
            line(f"{new}: no name", table, of, {"field_report_id": LOGGED}, 422, by="python"),
            line(f"{new}: no report named", table, of, {**first, "field_report_id": None}, 422, by="python"),
            line(f"{new}: a null for the fields", table, one, {"metadata": None}, 0, by="python"),
            line(f"{new}: into an unknown report", table, f"{REPORTS}{UNKNOWN}/{new}/", first, 404),
            line(f"{new}: into a report of others", table, f"{REPORTS}{FOREIGN}/{new}/", first, 404, who="stranger"),
            line(f"{new}: by a viewer", table, of, first, 403, who="viewer"),
            line(f"{new}: an unknown line", table, f"{ROOT}/{new}/{UNKNOWN}", change, 404),
            line(f"{new}: a line of others", table, one, change, 404, who="stranger"),
            line(f"{new}: changed by a viewer", table, one, change, 403, who="viewer"),
            line(f"{new}: added twice", table, of, first, 201, again=201, leaves={f"INSERT {table}": 2}),
            line(f"{new}: added at once", table, of, first, 201, together=3, leaves={f"INSERT {table}": 3}),
            line(f"{new}: changed twice", table, one, change, again=200, leaves={f"UPDATE {table}": 2}),
            line(f"{new}: changed at once", table, one, change, together=3, leaves={f"UPDATE {table}": 1}),
        )
    ),
]


WHOLE = "oe_fieldreports_report"


def write(name: str, body: dict[str, Any], expect: int = 201, project: str = "{mine}", **how: Any) -> Case:
    if "again" not in how and "together" not in how:
        how.setdefault("leaves", {f"INSERT {WHOLE}": 1} if expect == 201 else {})
    body = {"project_id": project, "report_date": "2026-05-06", **body}
    return Case(f"report: {name}", REPORTS, method="POST", expect=expect, body=body, **how)


def move(name: str, id: str, step: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect not in (200, 0):
        how.setdefault("leaves", {})
    return Case(f"{step}: {name}", f"{REPORTS}{id}/{step}/", method="POST", expect=expect, body=body, **how)


#: The report, and its two events with what the timeline keeps of each.
SUBMITTED = {
    f"UPDATE {WHOLE}": 1,
    "INSERT oe_activity_log": 2,
    "INSERT oe_integrations_delivery": 2,
    "UPDATE oe_integrations_delivery": 2,
}
EVERY_PART = {
    "report_date": "2026-05-05", "report_type": "concrete_pour", "weather_condition": "partly_cloudy",
    "temperature_c": -3, "wind_speed": " 5 m/s ", "precipitation": "", "humidity": 100,
    "workforce": [{"trade": " Maurer \u00dc ", "count": 3, "hours": 8, "other": 1}],
    "equipment_on_site": [" Kran ", ""],
    "work_performed": " Beton\nC30 ", "delays": " Regen ", "delay_hours": 2, "visitors": "v", "deliveries": "d",
    "safety_incidents": "", "materials_used": ["Stahl"], "photos": ["a/b.jpg"], "notes": None, "signature_by": "S",
    "signature_data": "data:image/png;base64,AA==", "metadata": {"z": 1, "a": [None, 0.5]}, "lat": None,
}  # fmt: skip
CASES += [
    write("the least", {}, check=lambda body: body["status"] == "draft" and body["weather_condition"] == "clear"),
    write("every part", EVERY_PART, check=lambda body: body["workforce"][0]["hours"] == 8.0),
    write("a delay without a reason", {"delay_hours": 1.5}, check=lambda body: len(body["validation_warnings"]) == 1),
    write("a day to come, German", {"report_date": "2099-01-01"}, headers=GERMAN),
    write("a crew without sleep", {"workforce": [{"trade": "m", "count": 1, "hours": 25}]}, 422),
    write("with coordinates", {"lat": 48.1, "lon": 11.5}, by="python"),
    write("too cold", {"temperature_c": -101}, 422, by="python"),
    write("weather that is none", {"weather_condition": "windy"}, 422, by="python"),
    write("a signature that is none", {"signature_data": "x"}, 422, by="python"),
    write("a crew without a trade", {"workforce": [{"count": 1, "hours": 8}]}, 422, by="python"),
    write("no day", {"report_date": None}, 422, by="python"),
    write("a foreign project", {}, 404, project="{foreign}", who="stranger"),
    write("by a viewer", {}, 403, project="{shared}", who="viewer"),
    write("twice", {}, again=201, leaves={f"INSERT {WHOLE}": 2}),
    move("a document", LATE, "link-documents", body={"document_ids": [PAPER, PAPER]}, leaves={f"UPDATE {WHOLE}": 1}),
    move("a note", LOGGED, "link-documents", body={"document_ids": [" a note "]}, leaves={f"UPDATE {WHOLE}": 1}),
    move("a document and a note", LATE, "link-documents", 422, {"document_ids": [PAPER, "x"]}, by="python"),
    move("a document of others", LOGGED, "link-documents", 422, {"document_ids": [THEIR_PAPER]}, by="python"),
    move("none", LOGGED, "link-documents", 422, {"document_ids": []}, by="python"),
    move("to an approved report", FULL, "link-documents", 400, {"document_ids": ["x"]}),
    move("to a report of others", FOREIGN, "link-documents", 404, {"document_ids": ["x"]}, who="stranger"),
    move("a report with a crew", LOGGED, "submit", leaves=SUBMITTED),
    move(
        "a report with a free crew",
        PLAIN_CREW,
        "submit",
        before=hours_as_text,
        leaves=SUBMITTED
        | {
            "INSERT oe_costmodel_budget_line": 1,
            "UPDATE oe_costmodel_budget_line": 1,
            "INSERT oe_safety_observation": 1,
        },
    ),
    move("one that says nothing", SILENT, "submit", 422),
    move("one that says nothing, German", SILENT, "submit", 422, headers=GERMAN),
    move("a broken one", LATE, "submit", 422),
    move("an approved one", FULL, "submit", 400),
    move("an unknown one", UNKNOWN, "submit", 404),
    move("one of others", FOREIGN, "submit", 404, who="stranger"),
    move("by a viewer", LOGGED, "submit", 403, who="viewer"),
    move("twice", LOGGED, "submit", again=400),
    move("one that was handed in", HANDED_IN, "approve", who="manager"),
    move("a draft", LOGGED, "approve", 400, who="manager"),
    move("an unknown one", UNKNOWN, "approve", 404, who="manager"),
    move("by a viewer", HANDED_IN, "approve", 403, who="viewer"),
    move("twice", HANDED_IN, "approve", who="manager", again=400),
]


LINKED = "f1e50000-0000-4000-8000-000000000000"


async def link_papers(world: World) -> None:
    """A report that names a document, one of another project and a note."""
    linked = json.dumps([PAPER, THEIR_PAPER, "a note"])
    await report(world, "mine", date(2019, 3, 7), id=LINKED, document_ids=linked, metadata='{"b": 1, "a": 2}')


def edit(name: str, body: dict[str, Any], expect: int = 200, id: str = LOGGED, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {WHOLE}": 1} if expect == 200 else {})
    return Case(f"edit: {name}", REPORTS + id, method="PATCH", expect=expect, body=body, **how)


PART = {key: value for key, value in EVERY_PART.items() if key != "lat"}
CASES += [
    Case("reports, the latest first", LISTED, check=lambda body: body[0]["report_date"] == "2026-06-01"),
    Case("reports, a page", LISTED + "&limit=3&offset=2", check=size(3)),
    Case("reports, the largest page", LISTED + "&limit=100"),
    Case("reports of a type", LISTED + "&type=inspection", check=lambda body: body[0]["id"] == FULL),
    Case("reports of a status", LISTED + "&status=submitted", check=lambda body: body[0]["id"] == HANDED_IN),
    Case("reports of an unknown status", LISTED + "&status=nothing", check=size(0)),
    Case("reports of some days", LISTED + "&date_from=2026-05-20&date_to=2026-05-20", check=size(3)),
    Case("reports of days, a type and a status", LISTED + "&date_from=2026-05-01&type=daily&status=draft"),
    Case("reports of a foreign project", REPORTS + "?project_id={foreign}", who="stranger", expect=404),
    Case("reports, too many", LISTED + "&limit=101", expect=422, by="python"),
    Case("reports from a bad day", LISTED + "&date_from=1.5.2026", expect=422, by="python"),
    Case("documents of a report", f"{REPORTS}{LINKED}/documents/", check=size(1)),
    Case("documents that are none", f"{REPORTS}{FULL}/documents/", check=size(0)),
    Case("documents of a bare report", f"{REPORTS}{BARE}/documents/", check=size(0)),
    Case("documents of a foreign report", f"{REPORTS}{FOREIGN}/documents/", who="stranger", expect=404),
    Case("documents of an unknown report", f"{REPORTS}{UNKNOWN}/documents/", expect=404),
    edit("every part", PART, check=lambda body: body["workforce"][0]["hours"] == 8.0),
    edit("cleared", {"temperature_c": None, "humidity": None, "delays": None, "signature_data": None}),
    edit("nothing", {}, leaves={}),
    edit("an unknown field", {"status": "approved"}, leaves={}, check=lambda body: body["status"] == "draft"),
    edit(
        "more metadata",
        {"metadata": {"a": [0.5], "c": None}},
        id=LINKED,
        check=lambda body: list(body["metadata"].items()) == [("a", [0.5]), ("b", 1), ("c", None)],
    ),
    edit("a delay without a reason", {"delay_hours": 1.5}, check=lambda body: len(body["validation_warnings"]) == 1),
    edit("a crew without sleep", {"workforce": [{"trade": "m", "count": 1, "hours": 25}]}, 422),
    edit("a crew without sleep, German", {"workforce": [{"trade": "m", "count": 1, "hours": 25}]}, 422, headers=GERMAN),
    edit("a report that was broken before", {"notes": "n"}, id=LATE),
    edit("an approved one", {"notes": "n"}, 400, id=FULL),
    edit("an approved one, nothing", {}, 400, id=FULL),
    edit("an unknown one", {"notes": "n"}, 404, id=UNKNOWN),
    edit("one of others", {"notes": "n"}, 404, id=FOREIGN, who="stranger"),
    edit("by a viewer", {"notes": "n"}, 403, who="viewer"),
    edit("no crew at all", {"workforce": None}, 0, by="python", leaves=None),
    edit("weather that is none", {"weather_condition": "windy"}, 422, by="python"),
    edit("a tiny delay", {"delay_hours": 0.00001}, by="python"),
    edit("a signature that is none", {"signature_data": "x"}, 422, by="python"),
]
