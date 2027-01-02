"""Meetings: the register, one meeting, the open actions and where minutes are filed."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

TABLES = [
    "oe_meetings_attendance",
    "oe_meetings_minutes",
    "oe_meetings_recording",
    "oe_meetings_glossary_term",
    "oe_meetings_meeting",
    "oe_meetings_action_item",
    "oe_tasks_task",
    "oe_projects_project",
]
LIST = "/api/v1/meetings/"
ACTIONS, SETTINGS = LIST + "open-actions/", LIST + "minutes-settings/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8005-00000000000{}"
FULL, NULLS, FOREIGN, ODD = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)
DOCUMENT = "7c2e1111-0000-4000-8000-000000000001"
# Meetings and terms of the writes.
WRITTEN = "7c2e0000-0000-4000-8006-0000000000{:02}"
DRAFT, ISSUED, THEIR_DRAFT, THEIR_ISSUED, ODD_NOTES = (
    WRITTEN.format(i) for i in range(5)
)
# In the project of lead, where no case counts the meetings.
CLOSED = WRITTEN.format(5)
TERM = "7c2e0000-0000-4000-8007-0000000000{:02}"
REBAR, FORMWORK, THEIR_TERM = (TERM.format(i) for i in range(3))
# What the removals touch.
ACTION = "7c2e0000-0000-4000-8008-0000000000{:02}"
OPEN_TASK, DONE_TASK = (f"7c2e0000-0000-4000-8009-00000000000{i}" for i in (1, 2))

# Every date and number differs from row to row, so that each order has one answer only.
_MANY = """
    INSERT INTO oe_meetings_meeting (id, created_at, updated_at, project_id, meeting_number, meeting_type, title,
                                     meeting_date, status, minutes, action_items)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || lpad(i::text, 6, '0'),
           CASE WHEN i % 5 = 0 THEN 'safety' ELSE 'progress' END, 'compare ' || lpad(i::text, 6, '0'),
           to_char(date '2025-12-31' - i, 'YYYY-MM-DD'), CASE WHEN i % 3 = 0 THEN 'completed' ELSE 'scheduled' END,
           repeat('x', 200),
           CASE WHEN i % 4 = 0 THEN '[{"description": "a", "status": "open"}, {"description": "b", "status": "done"}]'
                ELSE '[]' END::json
      FROM generate_series(1, $3::int) AS i"""

PLAIN = {
    "meeting_type": "progress",
    "title": "meeting",
    "meeting_date": "2026-05-01",
    "status": "scheduled",
}


def add_odd(**values: Any):  # noqa: ANN201
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def add(world: World) -> None:
        own = world.projects["own"]
        await world.add(
            "oe_meetings_meeting",
            **PLAIN,
            id=ODD,
            project_id=own,
            meeting_number="O-1",
            **values,
        )

    return add


def choose(settings: str):  # noqa: ANN201
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET metadata = $2::json WHERE id = $1",
            world.projects["company"],
            settings,
        )

    return change


async def seed(world: World) -> None:
    async def meeting(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "meeting_number": f"MTG-{at:03}",
            "title": f"meeting {at}",
            "meeting_date": f"2026-06-{30 - at:02}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add("oe_meetings_meeting", **row)

    await world.db.execute(
        _MANY, START, world.projects["shared"], min(world.scale, 5000)
    )
    actions = [
        {
            "description": "Смета prüfen",
            "owner_id": world.people["ben"],
            "due_date": "2026-07-01",
            "status": "open",
        },
        {"description": "erledigt", "status": "completed"},
        {"owner_id": None},
        {"description": "", "status": None},
    ]
    await meeting(
        1,
        id=FULL,
        title="Baubesprechung \u2013 Decke",
        meeting_type="design",
        location="Büro 3",
        chairperson_id=world.people["ben"],
        attendees=json.dumps(
            [
                {
                    "user_id": None,
                    "name": "Ł. Öz",
                    "company": "Bau",
                    "status": "present",
                },
                {},
            ]
        ),
        agenda_items=json.dumps([{"number": "1", "topic": "Beton", "share": 0.5}]),
        action_items=json.dumps(actions),
        minutes='Смета «Б» "quoted"\n100% done',
        status="in_progress",
        document_ids=json.dumps([DOCUMENT]),
        series_id=FULL,
        is_series_master=True,
        created_by=world.people["ben"],
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
    )
    await meeting(
        2,
        id=NULLS,
        chairperson_id="",
        attendees="null",
        agenda_items="null",
        action_items="null",
        document_ids="null",
        minutes="",
        series_id="",
    )
    await meeting(3, status="cancelled", action_items=json.dumps(actions))
    await meeting(4, meeting_date="soon", chairperson_id="Ada, typed by hand")
    await meeting(5, "foreign", id=FOREIGN)
    await seed_records(world)
    await writes(world)


async def seed_records(world: World) -> None:
    """Attendance, two minutes revisions, recordings and glossary terms of the first meeting."""
    project = world.projects["shared"]

    async def add(table: str, n: int, **values: Any) -> None:
        moment = START + timedelta(minutes=n, microseconds=n * 7)
        await world.add(
            table,
            id=f"7c2e2222-0000-4000-8000-{n:012d}",
            created_at=moment,
            updated_at=START,
            **values,
        )

    await add(
        "oe_meetings_attendance",
        1,
        meeting_id=FULL,
        user_id=world.people["ben"],
        checked_in_at=START,
        signature_image_path="sig/1.png",
    )
    await add("oe_meetings_attendance", 2, meeting_id=FULL, external_name="Ł. Öz")
    of_meeting = {"project_id": project, "meeting_id": FULL}
    issued = {
        "status": "issued",
        "content": json.dumps({"b": [1, 2.5], "a": "Ü"}),
        "next_meeting_date": "2026-07-01",
        "issued_at": START,
        "issued_by": world.people["ben"],
        "distributed_at": START + timedelta(days=1),
        "distributed_to": json.dumps(["ann", "ben"]),
        "change_summary": "first",
        "document_id": DOCUMENT,
        "cde_container_id": UNKNOWN,
        "cde_revision_id": UNKNOWN,
        "storage_folder": "Meetings/design",
        "is_current": False,
        "revision_number": 1,
        "metadata": json.dumps(
            {
                "carry_over": {"count": 2, "next_meeting_id": NULLS},
                "transmittal_id": UNKNOWN,
                "naming_violations": [{"field": "name", "got": "x"}],
            }
        ),
    }
    await add("oe_meetings_minutes", 3, **of_meeting, **issued)
    await add(
        "oe_meetings_minutes",
        4,
        **of_meeting,
        status="draft",
        content="{}",
        distributed_to="[]",
        revision_number=2,
        is_current=True,
        metadata="{}",
    )
    for n, key, extra in (
        (
            5,
            "audio/a.webm",
            {
                "audio_filename": "a.webm",
                "audio_size_bytes": 10,
                "duration_seconds": 61,
            },
        ),
        (
            6,
            "",
            {
                "audio_deleted_at": START,
                "language": "de",
                "consent_confirmed_at": START,
            },
        ),
    ):
        await add(
            "oe_meetings_recording",
            n,
            **of_meeting,
            source="upload",
            status="transcribed",
            audio_storage_key=key,
            delete_audio_after_transcription=n == 6,
            transcript="Hallo\nWelt",
            segments=json.dumps([{"start": 0.5, "text": "Hallo"}]),
            speakers=json.dumps({"S1": {"name": "Ben"}}),
            proposals="{}",
            metadata=json.dumps({"glossary_replacements": 3} if n == 5 else {}),
            **extra,
        )
    for n, kind, term, expansion in (
        (7, "term", "Decke", None),
        (8, "acronym", "BÜ", "Bauüberwachung"),
    ):
        await add(
            "oe_meetings_glossary_term",
            n,
            project_id=project,
            term=term,
            term_key=term.lower(),
            kind=kind,
            expansion=expansion,
            aliases=json.dumps(["x"] if expansion else []),
            source="manual",
        )


async def writes(world: World) -> None:
    """What the writes change. The meetings come after every other one by date."""
    notes = {
        "summary": "Stand",
        "agenda": [{"topic": "Beton", "required": True}],
        "next_meeting_date": None,
    }
    meta = {
        "carry_over": {"count": 2, "next_meeting_id": FULL},
        "transmittal_id": "T-1",
        "naming_violations": [{}],
    }
    for at, (id, project, status, noted) in enumerate(
        (
            (DRAFT, "shared", "draft", meta),
            (ISSUED, "shared", "issued", meta),
            (THEIR_DRAFT, "foreign", "draft", {}),
            (THEIR_ISSUED, "foreign", "issued", {}),
            (ODD_NOTES, "shared", "draft", {"carry_over": []}),
        )
    ):
        await world.add(
            "oe_meetings_meeting",
            **{**PLAIN, "meeting_date": "2000-01-01"},
            id=id,
            project_id=world.projects[project],
            meeting_number=f"W-{at}",
            created_at=START - timedelta(days=1, minutes=at),
        )
        await world.add(
            "oe_meetings_minutes",
            project_id=world.projects[project],
            meeting_id=id,
            status=status,
            revision_number=at + 1,
            is_current=True,
            content=json.dumps(notes),
            next_meeting_date="2026-07-01",
            issued_at=START if status == "issued" else None,
            issued_by="somebody" if status == "issued" else None,
            distributed_to=json.dumps(["a"]),
            metadata=json.dumps(noted),
        )
    await world.add(
        "oe_meetings_meeting",
        **{**PLAIN, "meeting_date": "2000-01-01", "status": "completed"},
        id=CLOSED,
        project_id=world.projects["own"],
        meeting_number="W-5",
        created_at=START - timedelta(days=2),
    )
    for id, term, project in (
        (REBAR, "Bewehrung", "shared"),
        (FORMWORK, "Schalung", "shared"),
    ):
        await glossary(world, id, term, project)
    await glossary(world, THEIR_TERM, "Mörtel", "foreign")
    world.objects |= {"term_id_shared": REBAR, "term_id_foreign": THEIR_TERM}
    for number, place in enumerate(("own", "company", "archived"), 10):
        world.objects[f"term_id_{place}"] = TERM.format(number)
        await glossary(world, TERM.format(number), "Bewehrung", place)
    await removals(world)


async def removals(world: World) -> None:
    """The tracked actions that the removals touch."""
    for id, project, meeting, noted in (
        (ACTION.format(1), "shared", DRAFT, {}),
        (ACTION.format(2), "shared", DRAFT, {"task_id": DONE_TASK}),
        (ACTION.format(3), "shared", DRAFT, {"task_id": OPEN_TASK}),
        (ACTION.format(4), "shared", DRAFT, {"task_id": UNKNOWN}),
        (ACTION.format(5), "foreign", THEIR_DRAFT, {}),
    ):
        await world.add(
            "oe_meetings_action_item",
            id=id,
            project_id=world.projects[project],
            origin_meeting_id=meeting,
            description="Prüfen",
            status="open",
            metadata=json.dumps(noted),
        )


async def with_tasks(world: World) -> None:
    """Two tasks of the draft. Other modules count the tasks, so they are not seeded; more than one case adds them."""
    await world.db.execute(
        "DELETE FROM oe_tasks_task WHERE id = ANY($1)", [OPEN_TASK, DONE_TASK]
    )
    for id, status in ((OPEN_TASK, "open"), (DONE_TASK, "completed")):
        await world.fill(
            "oe_tasks_task",
            id=id,
            project_id=world.projects["shared"],
            status=status,
            meeting_id=DRAFT,
        )


async def glossary(world: World, id: str, term: str, project: str) -> None:
    await world.add(
        "oe_meetings_glossary_term",
        id=id,
        project_id=world.projects[project],
        term=term,
        term_key=term.lower(),
        kind="term",
        aliases=json.dumps(["Bewerung"]),
        source="manual",
        created_at=START,
        updated_at=START,
    )


def of(meeting: str, tail: str) -> str:
    return f"{LIST}{meeting}/{tail}"


RECORD_CASES = [
    Case("figures", LIST + "stats/?project_id={shared}"),
    Case("figures of nothing", LIST + "stats/?project_id={mine}"),
    Case(
        "figures stranger",
        LIST + "stats/?project_id={shared}",
        who="stranger",
        expect=404,
    ),
    Case("glossary", LIST + "glossary/?project_id={shared}"),
    Case(
        "glossary stranger",
        LIST + "glossary/?project_id={shared}",
        who="stranger",
        expect=404,
    ),
    Case("attendance", of(FULL, "attendance/")),
    Case("attendance none", of(NULLS, "attendance/")),
    Case("attendance stranger", of(FULL, "attendance/"), who="stranger", expect=404),
    Case("attendance unknown", of(UNKNOWN, "attendance/"), expect=404),
    Case("minutes latest", of(FULL, "minutes/")),
    Case("minutes none", of(NULLS, "minutes/"), expect=404),
    Case("minutes stranger", of(FULL, "minutes/"), who="stranger", expect=404),
    Case("revisions", of(FULL, "minutes/revisions/")),
    Case("revisions page", of(FULL, "minutes/revisions/?offset=1&limit=1")),
    Case(
        "revisions bad page",
        of(FULL, "minutes/revisions/?limit=0"),
        expect=422,
        by="python",
    ),
    Case("recordings", of(FULL, "recordings/")),
    Case("recordings none", of(NULLS, "recordings/")),
    Case("recordings stranger", of(FULL, "recordings/"), who="stranger", expect=404),
]


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body] == list(wanted)


def first(title: str, size: int):  # noqa: ANN201
    return lambda body: body[0]["title"] == title and len(body) == size


FIRST = "Baubesprechung \u2013 Decke"
SHARED, PROJECT = LIST + "?project_id={shared}", "?project_id={shared}"
COMPANY = SETTINGS + "?project_id={company}"
DEFAULTS = {
    "folder_template": "Meetings/{series}",
    "distribute_on_issue": True,
    "create_transmittal": False,
}
EMPTY = [
    Case("no meetings", SHARED, check=lambda body: body == []),
    Case("no open actions", ACTIONS + PROJECT, check=lambda body: body == []),
]
CASES = [
    Case("the latest date first", SHARED, check=first("meeting 4", 50)),
    Case("a page", SHARED + "&limit=3&offset=1", check=first(FIRST, 3)),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=titles()),
    Case("by type", SHARED + "&type=design", check=titles(FIRST)),
    Case("by status", SHARED + "&status=cancelled", check=titles("meeting 3")),
    Case(
        "all filters", SHARED + "&type=safety&status=completed&search=compare&limit=5"
    ),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty type", SHARED + "&type=", check=titles()),
    Case(
        "search in the title",
        SHARED + "&search=%20BAUBESPRECHUNG%20",
        check=titles(FIRST),
    ),
    Case(
        "search in the minutes",
        SHARED + "&search=%D1%81%D0%BC%D0%B5%D1%82%D0%B0",
        check=titles(FIRST),
    ),
    Case("search in the number", SHARED + "&search=mtg-002", check=titles("meeting 2")),
    Case("search with a wildcard", SHARED + "&search=b-_00001"),
    Case("search for blanks", SHARED + "&search=%20&limit=3"),
    Case("search for a backslash", SHARED + "&search=%5C", by="python"),
    *(
        Case(
            f"sorted by {name}, {order}",
            f"{SHARED}&sort_by={name}&sort_order={order}&limit=10",
        )
        for name in ("date", "meeting_date", "created_at", "title", "meeting_number")
        for order in ("asc", "desc")
    ),
    *(
        Case(
            f"one status sorted by status, {order}",
            f"{SHARED}&type=design&sort_by=status&sort_order={order}",
        )
        for order in ("asc", "desc")
    ),
    Case(
        "only the direction is given",
        SHARED + "&sort_order=asc",
        check=first("meeting 4", 50),
    ),
    Case("sorted by nothing", SHARED + "&sort_by=", check=first("meeting 4", 50)),
    Case("sorted by an unknown name", SHARED + "&sort_by=nothing", by="python"),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in (
            "limit=0",
            "limit=101",
            "offset=-1",
            "limit=x",
            "sort_order=up",
            "search=" + "x" * 201,
        )
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case(
        "one meeting",
        LIST + FULL,
        check=lambda body: body["document_ids"] == [DOCUMENT],
    ),
    Case(
        "a meeting of nulls",
        LIST + NULLS,
        check=lambda body: (
            body["attendees"] == []
            and body["chairperson_id"] is None
            and body["series_id"] == ""
        ),
    ),
    Case("meeting of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("meeting of the default company", LIST + FOREIGN, who="clerk"),
    Case("meeting of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown meeting", LIST + UNKNOWN, expect=404),
    Case("meeting id that is none", LIST + "nothing", expect=400, by="python"),
    Case("meeting id in capitals", LIST + FULL.upper(), by="python"),
    Case(
        "open actions",
        ACTIONS + PROJECT,
        check=lambda body: (
            [row["description"] for row in body[:3]] == ["Смета prüfen", "", "a"]
        ),
    ),
    Case("open actions without a project", ACTIONS, expect=422, by="python"),
    Case("minutes never set", SETTINGS + PROJECT, check=lambda body: body == DEFAULTS),
    *(
        Case(
            f"minutes with {settings}",
            COMPANY,
            who="lead",
            by=by,
            check=lambda body, wanted=wanted: body == {**DEFAULTS, **wanted},
            before=choose(json.dumps({"meetings_minutes": settings})),
        )
        for settings, wanted, by in (
            ({}, {}, "rust"),
            (None, {}, "rust"),
            (
                {"folder_template": " Prot/Öz ", "a": 1},
                {"folder_template": "Prot/Öz"},
                "rust",
            ),
            ({"distribute_on_issue": False, "create_transmittal": True},) * 2
            + ("rust",),
            ({"distribute_on_issue": "no"}, {"distribute_on_issue": False}, "python"),
            ({"folder_template": " ", "create_transmittal": True}, {}, "python"),
            ([], {}, "python"),
        )
    ),
    Case(
        "minutes with an empty project record", COMPANY, who="lead", before=choose("{}")
    ),
    Case(
        "a document id in capitals",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_odd(document_ids=json.dumps([DOCUMENT.replace("7c", "7C")])),
    ),
    Case(
        "a meeting with a document id in capitals", LIST + ODD, who="lead", by="python"
    ),
]
CASES += RECORD_CASES


GLOSSARY = LIST + "glossary/"
ADD, ONE_TERM = GLOSSARY + "?project_id={shared}", GLOSSARY + "{term_id}"
MINUTES, REVISE = LIST + "{}/minutes/", LIST + "{}/minutes/revise/"
NOTES_ROUTE, REVISE_ROUTE = (
    LIST + "{meeting_id}/minutes/",
    LIST + "{meeting_id}/minutes/revise/",
)
GERMAN = {"Accept-Language": "de"}
BASE = {
    "PATCH " + ONE_TERM: GLOSSARY + REBAR,
    "DELETE " + ONE_TERM: GLOSSARY + FORMWORK,
    "PATCH " + NOTES_ROUTE: MINUTES.format(DRAFT),
    "POST " + REVISE_ROUTE: REVISE.format(ISSUED),
}
BODY = {
    "POST " + GLOSSARY: {"term": "Estrich"},
    "PATCH " + ONE_TERM: {"expansion": "Stahl im Beton"},
    "PATCH " + NOTES_ROUTE: {"content": {"summary": "Neu"}},
}
RECORDS = {ONE_TERM: True}
EVERY_PART = {
    "term": "  Fließestrich ",
    "kind": "abbreviation",
    "expansion": " Calciumsulfat ",
    "aliases": [
        "Fliess Estrich",
        "FLIESSESTRICH",
        "fliessestrich",
        " x ",
        "12.5",
        "Стяжка  пола",
        "Fließ Estrich",
    ],
}


def add(name: str, body: Any, expect: int = 201, who: str = "ann", **how: Any) -> Case:
    return Case(name, ADD, method="POST", body=body, expect=expect, who=who, **how)


def change(
    name: str,
    body: Any,
    expect: int = 200,
    term: str = REBAR,
    who: str = "ann",
    **how: Any,
) -> Case:
    return Case(
        name, GLOSSARY + term, method="PATCH", body=body, expect=expect, who=who, **how
    )


def drop(
    name: str, expect: int = 204, term: str = REBAR, who: str = "ann", **how: Any
) -> Case:
    return Case(name, GLOSSARY + term, method="DELETE", expect=expect, who=who, **how)


def edit(
    name: str,
    body: Any,
    expect: int = 200,
    meeting: str = DRAFT,
    who: str = "ann",
    **how: Any,
) -> Case:
    return Case(
        name,
        MINUTES.format(meeting),
        method="PATCH",
        body=body,
        expect=expect,
        who=who,
        **how,
    )


def revise(
    name: str,
    expect: int = 201,
    meeting: str = ISSUED,
    who: str = "ann",
    query: str = "",
    **how: Any,
) -> Case:
    return Case(
        name,
        REVISE.format(meeting) + query,
        method="POST",
        expect=expect,
        who=who,
        **how,
    )


CASES += [
    add("a term with every part", EVERY_PART),
    add("a term with its defaults", {"term": "Estrich", "expansion": None}),
    add(
        "a term with empty parts", {"term": "Estrich", "expansion": "  ", "aliases": []}
    ),
    add("a term of digits", {"term": "12.5"}, 422, leaves={}),
    add("a term of digits, German", {"term": "1 000"}, 422, headers=GERMAN, leaves={}),
    add("a term that is there", {"term": " BEWEHRUNG "}, 409, leaves={}),
    add(
        "a term that is there, German",
        {"term": "Bewehrung"},
        409,
        headers=GERMAN,
        leaves={},
    ),
    add("a term in greek letters", {"term": "Σκυρόδεμα"}, by="python"),
    add("a short term", {"term": "a"}, 422, by="python"),
    add("no term", {}, 422, by="python"),
    add("no such kind", {"term": "Estrich", "kind": "thing"}, 422, by="python"),
    add("a kind of null", {"term": "Estrich", "kind": None}, 422, by="python"),
    add(
        "too many aliases",
        {"term": "Estrich", "aliases": ["ab"] * 21},
        422,
        by="python",
    ),
    add("a term by a viewer", {"term": "Estrich"}, 403, "viewer", leaves={}),
    add("a term from outside", {"term": "Estrich"}, 404, "stranger", leaves={}),
    add("a term twice", {"term": "Estrich"}, again=409),
    add(
        "a term four times at once",
        {"term": "Estrich"},
        0,
        together=4,
        statuses=(201, 409, 500),
    ),
    change("a term rewritten", EVERY_PART),
    change(
        "a term as it is",
        {"term": "Bewehrung", "kind": "term", "aliases": ["Bewerung"]},
        leaves={},
    ),
    change("a term written in capitals", {"term": "BEWEHRUNG"}),
    change("an expansion emptied", {"expansion": ""}, leaves={}),
    change("nothing of a term", {}, leaves={}),
    change(
        "nulls of a term",
        {"term": None, "kind": None, "expansion": None, "aliases": None},
        leaves={},
    ),
    change("aliases without the term itself", {"aliases": ["bewehrung", "Armierung"]}),
    change("a term renamed onto another", {"term": "schalung"}, 409, leaves={}),
    change("a term turned into digits", {"term": "42"}, 422, leaves={}),
    change("an unknown term", {"kind": "boq"}, 404, TERM.format(99), leaves={}),
    change(
        "an unknown term, German",
        {"kind": "boq"},
        404,
        TERM.format(99),
        headers=GERMAN,
        leaves={},
    ),
    change("a foreign term", {"kind": "boq"}, 404, THEIR_TERM, leaves={}),
    change("a term changed by a viewer", {"kind": "boq"}, 403, who="viewer", leaves={}),
    change(
        "a term changed from outside", {"kind": "boq"}, 404, who="stranger", leaves={}
    ),
    change("a term changed twice", {"kind": "boq"}, again=200),
    change("a term changed four times at once", {"kind": "boq"}, together=4),
    drop("a term removed", leaves={"DELETE oe_meetings_glossary_term": 1}),
    drop("an unknown term removed", 404, TERM.format(99), leaves={}),
    drop("a foreign term removed", 404, THEIR_TERM, leaves={}),
    drop("a term removed by a viewer", 403, who="viewer", leaves={}),
    drop("a term removed from outside", 404, who="stranger", leaves={}),
    drop("a term removed twice", again=404),
    drop("a term removed four times at once", 0, together=4, statuses=(204, 404)),
    edit(
        "minutes rewritten",
        {
            "content": {"summary": "Neu — Öl", "agenda": []},
            "next_meeting_date": " 2026-08-01 ",
        },
        check=lambda body: (
            body["carry_over_count"] == 2
            and body["content"]["next_meeting_date"] == "2026-08-01"
        ),
    ),
    edit("only the next date", {"next_meeting_date": "2026-08-02"}),
    edit("only the content", {"content": {}}),
    edit("the next date as it is", {"next_meeting_date": "2026-07-01"}),
    edit("nothing of the minutes", {}, leaves={}),
    edit("minutes with nulls", {"content": None, "next_meeting_date": None}, leaves={}),
    edit("issued minutes edited", {"content": {}}, 400, ISSUED, leaves={}),
    edit(
        "issued minutes edited, German",
        {"content": {}},
        400,
        ISSUED,
        headers=GERMAN,
        leaves={},
    ),
    edit("a meeting without minutes edited", {}, 404, NULLS, leaves={}),
    edit("an unknown meeting edited", {}, 404, UNKNOWN, leaves={}),
    edit("foreign minutes edited", {}, 404, THEIR_DRAFT, leaves={}),
    edit("minutes edited by a viewer", {}, 403, who="viewer", leaves={}),
    edit("minutes edited from outside", {}, 404, who="stranger", leaves={}),
    edit(
        "notes of an odd shape",
        {"content": {}},
        meeting=ODD_NOTES,
        expect=0,
        by="python",
    ),
    edit("a day that is none", {"next_meeting_date": "soon"}, 422, by="python"),
    edit("a whole fraction", {"content": {"a": 1.0}}, by="python"),
    edit("minutes edited twice", {"content": {"summary": "Neu"}}, again=200),
    edit(
        "minutes edited four times at once", {"content": {"summary": "Neu"}}, together=4
    ),
    revise("a revision"),
    revise(
        "a revision with a summary", query="?change_summary=Zahl%20berichtigt%20%C3%9C"
    ),
    revise("a revision with an empty summary", query="?change_summary="),
    revise("a long summary", 422, query="?change_summary=" + "x" * 2001, by="python"),
    revise("a draft revised", 409, DRAFT, leaves={}),
    revise("a draft revised, German", 409, DRAFT, headers=GERMAN, leaves={}),
    revise("a meeting without minutes revised", 404, NULLS, leaves={}),
    revise("an unknown meeting revised", 404, UNKNOWN, leaves={}),
    revise("foreign minutes revised", 404, THEIR_ISSUED, leaves={}),
    revise("a revision by a viewer", 403, who="viewer", leaves={}),
    revise("a revision from outside", 404, who="stranger", leaves={}),
    revise("revised twice", again=409),
    revise("revised four times at once", 0, together=4, statuses=(201, 409, 500)),
]

# ── Removals and the settings of the minutes ──

ONE_MEETING, ONE_ACTION = LIST + "{meeting_id}", LIST + "actions/{action_id}"
CHOSEN = SETTINGS + "?project_id={shared}"
BASE |= {
    "DELETE " + ONE_MEETING: LIST + DRAFT,
    "DELETE " + ONE_ACTION: LIST + "actions/" + ACTION.format(1),
    "PUT " + SETTINGS: CHOSEN,
}
BODY |= {"PUT " + SETTINGS: {"folder_template": "Protokolle/{series}"}}


def remove(
    name: str, path: str, expect: int = 204, who: str = "ann", **how: Any
) -> Case:
    how.setdefault("leaves", {} if expect != 204 else how.get("rows"))
    how.pop("rows", None)
    return Case(name, LIST + path, method="DELETE", expect=expect, who=who, **how)


def put(name: str, body: Any, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    return Case(name, CHOSEN, method="PUT", body=body, expect=expect, who=who, **how)


CASES += [
    remove(
        "a meeting removed with what hangs on it",
        DRAFT,
        rows={
            "DELETE oe_meetings_meeting": 1,
            "DELETE oe_meetings_minutes": 1,
            "DELETE oe_meetings_action_item": 4,
            "UPDATE oe_tasks_task": 2,
        },
        before=with_tasks,
    ),
    remove("a completed meeting removed", CLOSED, 409, who="lead"),
    remove("a meeting with issued minutes removed", ISSUED, 409),
    remove("an unknown meeting removed", UNKNOWN, 404),
    remove("a foreign meeting removed", THEIR_DRAFT, 404),
    remove("a meeting removed by a viewer", DRAFT, 403, who="viewer"),
    remove("a meeting removed from outside", DRAFT, 404, who="stranger"),
    remove(
        "an action removed",
        "actions/" + ACTION.format(1),
        rows={"DELETE oe_meetings_action_item": 1},
    ),
    remove(
        "an action whose task is done",
        "actions/" + ACTION.format(2),
        rows={"DELETE oe_meetings_action_item": 1},
        before=with_tasks,
    ),
    remove(
        "an action whose task is gone",
        "actions/" + ACTION.format(4),
        rows={"DELETE oe_meetings_action_item": 1},
    ),
    remove(
        "an action whose task is open",
        "actions/" + ACTION.format(3),
        rows={"DELETE oe_meetings_action_item": 1, "DELETE oe_tasks_task": 1},
        by="python",
        before=with_tasks,
    ),
    remove("an unknown action removed", "actions/" + UNKNOWN, 404),
    remove("a foreign action removed", "actions/" + ACTION.format(5), 404),
    remove(
        "an action removed by a viewer",
        "actions/" + ACTION.format(1),
        403,
        who="viewer",
    ),
    remove(
        "an action removed from outside",
        "actions/" + ACTION.format(1),
        404,
        who="stranger",
    ),
    put(
        "settings chosen",
        {
            "folder_template": " Protokolle/Ö ",
            "distribute_on_issue": False,
            "create_transmittal": True,
        },
        leaves={"UPDATE oe_projects_project": 1},
    ),
    put("settings by their defaults", {}, leaves={"UPDATE oe_projects_project": 1}),
    put("an empty folder", {"folder_template": " "}, 422, by="python", leaves={}),
    put("settings by a viewer", {}, 403, who="viewer", leaves={}),
    put("settings from outside", {}, 404, who="stranger", leaves={}),
]

RECORD_ROUTE = LIST + "{meeting_id}"
BASE |= {"PATCH " + RECORD_ROUTE: LIST + DRAFT}
BODY |= {
    "POST " + LIST: {
        "project_id": "{project_id}",
        "meeting_type": "progress",
        "title": "Jour fixe",
        "meeting_date": "2026-05-04",
    },
    "POST " + LIST + "series/": {
        "project_id": "{project_id}",
        "meeting_type": "safety",
        "title": "Weekly",
        "meeting_date": "2026-05-04",
        "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO",
    },
    "PATCH " + RECORD_ROUTE: {"title": "Jour fixe II"},
}
RECORD = {
    "project_id": "{shared}",
    "meeting_type": "design",
    "title": "  Planungsrunde „Nord“ ",
    "meeting_date": "2026-05-04",
    "location": "Container 3",
    "chairperson_id": None,
    "attendees": [
        {"name": "Jürgen", "status": "excused"},
        {"name": "Ö", "user_id": "not a user", "extra": 1},
    ],
    "agenda_items": [{"topic": "Bewehrung", "number": "1", "notes": " x "}],
    "action_items": [{"description": "Plan liefern", "due_date": "2026-05-11"}],
    "minutes": " offen ",
    "status": "scheduled",
    "metadata": {"b": 1.5, "a": [None, "Ü"]},
}
WEEKLY = RECORD | {"recurrence_rule": "FREQ=WEEKLY;BYDAY=MO;COUNT=6"}
SHORT = {
    "project_id": "{shared}",
    "meeting_type": "progress",
    "title": "Jour fixe",
    "meeting_date": "2026-05-04",
}
ADDED = {
    "INSERT oe_meetings_meeting": 1,
    "INSERT oe_core_audit_log": 1,
    "INSERT oe_activity_log": 1,
}


def record(
    name: str,
    body: Any,
    expect: int = 201,
    who: str = "ann",
    path: str = "",
    **how: Any,
) -> Case:
    return Case(
        name, LIST + path, method="POST", body=body, expect=expect, who=who, **how
    )


def amend(
    name: str,
    body: Any,
    expect: int = 200,
    meeting: str = DRAFT,
    who: str = "ann",
    **how: Any,
) -> Case:
    return Case(
        name, LIST + meeting, method="PATCH", body=body, expect=expect, who=who, **how
    )


CASES += [
    record("a meeting with every field", RECORD),
    record("a meeting with its defaults", SHORT, leaves=ADDED),
    record(
        "a meeting that tells its attendee",
        SHORT
        | {
            "status": "scheduled",
            "attendees": [
                {"name": "Ben", "user_id": "{ben}"},
                {"name": "Ben again", "user_id": "{ben}"},
            ],
        },
    ),
    record("a meeting twice", SHORT, again=201),
    record(
        "a meeting with a document that is none",
        SHORT | {"document_ids": [UNKNOWN]},
        422,
        by="python",
    ),
    record("a meeting of no kind", SHORT | {"meeting_type": "party"}, 422, by="python"),
    record("a meeting without a title", SHORT | {"title": "  "}, 422, by="python"),
    record(
        "an attendee without a name",
        SHORT | {"attendees": [{"company": "x"}]},
        422,
        by="python",
    ),
    record("a meeting by a viewer", SHORT, 403, "viewer", leaves={}),
    record("a meeting from outside", SHORT, 404, "stranger", leaves={}),
    record("a series", WEEKLY, path="series/"),
    record(
        "a series with its defaults",
        SHORT | {"recurrence_rule": "FREQ=DAILY"},
        path="series/",
    ),
    record(
        "a series with its dates",
        WEEKLY | {"materialize_until": "2026-06-01"},
        path="series/",
        by="python",
    ),
    record(
        "a series by another rule",
        WEEKLY | {"recurrence_rule": "FREQ=YEARLY"},
        422,
        path="series/",
        by="python",
    ),
    record("a series by a viewer", WEEKLY, 403, "viewer", path="series/", leaves={}),
    record("a series from outside", WEEKLY, 404, "stranger", path="series/", leaves={}),
    amend(
        "every field changed",
        {k: v for k, v in RECORD.items() if k != "project_id"} | {"document_ids": []},
    ),
    amend("nothing changed", {}, leaves={}),
    amend("the same title again", {"title": "Jour fixe II"}, again=200),
    amend("texts emptied", {"location": None, "minutes": None, "chairperson_id": None}),
    amend("metadata merged", {"metadata": {"new": True}}),
    amend("to a status it cannot become", {"status": "completed"}, 400, by="python"),
    amend("a title of null", {"title": None}, 0, by="python"),
    amend("a document that is none", {"document_ids": [UNKNOWN]}, 422, by="python"),
    amend("an unknown meeting", {"title": "x"}, 404, meeting=UNKNOWN, by="python"),
    amend("a foreign meeting", {"title": "x"}, 404, meeting=THEIR_DRAFT, leaves={}),
    amend("changed by a viewer", {"title": "x"}, 403, who="viewer", leaves={}),
    amend("changed from outside", {"title": "x"}, 404, who="stranger", leaves={}),
    amend("changed four times at once", {"title": "x"}, together=4),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a meeting with every field", "attendees", "metadata"),
]

STAMP = r"DTSTAMP:\d{8}T\d{6}Z"
SERIES = LIST + "series/"


async def tracked(world: World) -> None:
    rows = [
        (
            20,
            "completed",
            "2026-01-01",
            {"task_id": OPEN_TASK, "references": [{"type": " RFI ", "id": "7"}]},
        ),
        (21, "open", "2026-01-02", {"owner_contact_id": None}),
        (
            22,
            "in_progress",
            None,
            {"references": [{"type": "Rfi", "id": " a ", "label": "Ü"}, {"type": "x"}]},
        ),
        (23, "cancelled", "2099-01-01", {}),
    ]
    for at, status, due, metadata in rows:
        await world.add(
            "oe_meetings_action_item",
            id=ACTION.format(at),
            project_id=world.projects["shared"],
            series_id=FULL,
            origin_meeting_id=FULL,
            description=f"action {at}",
            status=status,
            due_date=due,
            metadata=json.dumps(metadata),
            created_at=START + timedelta(minutes=at),
        )


def calendar(name: str, meeting: str, tail: str = "calendar.ics", **how: Any) -> Case:
    return Case(name, LIST + meeting + "/" + tail, random=STAMP, **how)


CASES += [
    calendar("a calendar entry with everything", FULL),
    calendar("a calendar entry by the export address", FULL, "export/ics/"),
    calendar("a calendar entry of little", DRAFT),
    calendar("the export of little", DRAFT, "export/ics/"),
    Case("an unknown calendar entry", LIST + UNKNOWN + "/calendar.ics", expect=404),
    Case(
        "a foreign calendar entry",
        LIST + FULL + "/calendar.ics",
        who="stranger",
        expect=404,
    ),
    Case("an unknown export", LIST + UNKNOWN + "/export/ics/", expect=404),
    Case("a foreign export", LIST + FULL + "/export/ics/", who="stranger", expect=404),
    Case(
        "the actions of a series",
        SERIES + FULL + "/actions/",
        before=tracked,
        borrowed=True,
    ),
    Case("the actions of one meeting", SERIES + DRAFT + "/actions/"),
    Case(
        "the actions of an unknown series", SERIES + UNKNOWN + "/actions/", expect=404
    ),
    Case(
        "the actions of a foreign series",
        SERIES + FULL + "/actions/",
        who="stranger",
        expect=404,
    ),
    Case(
        "the series of a project",
        SERIES + "?project_id={shared}",
        before=tracked,
        borrowed=True,
    ),
    Case("a page of series", SERIES + "?project_id={shared}&offset=1&limit=1"),
    Case("no series", SERIES + "?project_id={mine}"),
    Case(
        "series with no page",
        SERIES + "?project_id={shared}&limit=0",
        expect=422,
        by="python",
    ),
    Case(
        "series from outside",
        SERIES + "?project_id={shared}",
        who="stranger",
        expect=404,
    ),
]

CHECK_IN, WALK_IN = LIST + "{}/check-in/", LIST + "{}/external-attendee/"
ONE_CHECK, ONE_WALK = (
    LIST + "{meeting_id}/check-in/",
    LIST + "{meeting_id}/external-attendee/",
)
ARRIVED = {"INSERT oe_meetings_attendance": 1}
BASE |= {
    "POST " + ONE_CHECK: CHECK_IN.format(DRAFT),
    "POST " + ONE_WALK: WALK_IN.format(DRAFT),
}
BODY |= {"POST " + ONE_CHECK: {}, "POST " + ONE_WALK: {"name": "Gast"}}


def arriving(
    name: str, path: str, body: Any, expect: int = 200, who: str = "ann", **how: Any
) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, who=who, **how)


CASES += [
    arriving("a check-in", CHECK_IN.format(DRAFT), {}, leaves=ARRIVED),
    arriving(
        "a check-in twice",
        CHECK_IN.format(DRAFT),
        {"signature_image_data": ""},
        again=200,
    ),
    arriving("a check-in to no meeting", CHECK_IN.format(UNKNOWN), {}, 404, leaves={}),
    arriving(
        "a check-in to a foreign meeting",
        CHECK_IN.format(THEIR_DRAFT),
        {},
        404,
        leaves={},
    ),
    arriving(
        "a check-in by a viewer", CHECK_IN.format(DRAFT), {}, 403, "viewer", leaves={}
    ),
    arriving(
        "a walk-in",
        WALK_IN.format(DRAFT),
        {"name": "  Łukasz Gast "},
        201,
        leaves=ARRIVED,
    ),
    arriving(
        "a walk-in without a name",
        WALK_IN.format(DRAFT),
        {"name": " "},
        422,
        by="python",
        leaves={},
    ),
    arriving(
        "a walk-in to no meeting",
        WALK_IN.format(UNKNOWN),
        {"name": "Gast"},
        404,
        leaves={},
    ),
    arriving(
        "a walk-in to a foreign meeting",
        WALK_IN.format(THEIR_DRAFT),
        {"name": "Gast"},
        404,
        leaves={},
    ),
    arriving(
        "a walk-in from outside",
        WALK_IN.format(DRAFT),
        {"name": "Gast"},
        404,
        "stranger",
        leaves={},
    ),
]

OF_ONE = LIST + "{}/actions/"
BASE |= {"GET " + LIST + "{meeting_id}/actions/": OF_ONE.format(DRAFT)}
CASES += [
    Case(
        "the actions a meeting raised",
        OF_ONE.format(FULL),
        before=tracked,
        borrowed=True,
    ),
    Case(
        "a meeting without actions", OF_ONE.format(DRAFT), before=tracked, borrowed=True
    ),
    Case("the actions of an unknown meeting", OF_ONE.format(UNKNOWN), expect=404),
    Case("the actions of a foreign meeting", OF_ONE.format(THEIR_DRAFT), expect=404),
]
