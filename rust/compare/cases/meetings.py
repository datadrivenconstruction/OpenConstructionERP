"""Meetings: the register, one meeting, the open actions and where minutes are filed."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_meetings_attendance",
    "oe_meetings_minutes",
    "oe_meetings_recording",
    "oe_meetings_glossary_term",
    "oe_meetings_meeting",
]
LIST = "/api/v1/meetings/"
ACTIONS, SETTINGS = LIST + "open-actions/", LIST + "minutes-settings/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8005-00000000000{}"
FULL, NULLS, FOREIGN, ODD = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)
DOCUMENT = "7c2e1111-0000-4000-8000-000000000001"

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

PLAIN = {"meeting_type": "progress", "title": "meeting", "meeting_date": "2026-05-01", "status": "scheduled"}


def add_odd(**values: Any):  # noqa: ANN201
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def add(world: World) -> None:
        own = world.projects["own"]
        await world.add("oe_meetings_meeting", **PLAIN, id=ODD, project_id=own, meeting_number="O-1", **values)

    return add


def choose(settings: str):  # noqa: ANN201
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET metadata = $2::json WHERE id = $1", world.projects["company"], settings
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

    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000))
    actions = [
        {"description": "Смета prüfen", "owner_id": world.people["ben"], "due_date": "2026-07-01", "status": "open"},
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
        attendees=json.dumps([{"user_id": None, "name": "Ł. Öz", "company": "Bau", "status": "present"}, {}]),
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


async def seed_records(world: World) -> None:
    """Attendance, two minutes revisions, recordings and glossary terms of the first meeting."""
    project = world.projects["shared"]

    async def add(table: str, n: int, **values: Any) -> None:
        moment = START + timedelta(minutes=n, microseconds=n * 7)
        await world.add(table, id=f"7c2e2222-0000-4000-8000-{n:012d}", created_at=moment, updated_at=START, **values)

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
        (5, "audio/a.webm", {"audio_filename": "a.webm", "audio_size_bytes": 10, "duration_seconds": 61}),
        (6, "", {"audio_deleted_at": START, "language": "de", "consent_confirmed_at": START}),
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
    for n, kind, term, expansion in ((7, "term", "Decke", None), (8, "acronym", "BÜ", "Bauüberwachung")):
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


def of(meeting: str, tail: str) -> str:
    return f"{LIST}{meeting}/{tail}"


RECORD_CASES = [
    Case("figures", LIST + "stats/?project_id={shared}"),
    Case("figures of nothing", LIST + "stats/?project_id={mine}"),
    Case("figures stranger", LIST + "stats/?project_id={shared}", who="stranger", expect=404),
    Case("glossary", LIST + "glossary/?project_id={shared}"),
    Case("glossary stranger", LIST + "glossary/?project_id={shared}", who="stranger", expect=404),
    Case("attendance", of(FULL, "attendance/")),
    Case("attendance none", of(NULLS, "attendance/")),
    Case("attendance stranger", of(FULL, "attendance/"), who="stranger", expect=404),
    Case("attendance unknown", of(UNKNOWN, "attendance/"), expect=404),
    Case("minutes latest", of(FULL, "minutes/")),
    Case("minutes none", of(NULLS, "minutes/"), expect=404),
    Case("minutes stranger", of(FULL, "minutes/"), who="stranger", expect=404),
    Case("revisions", of(FULL, "minutes/revisions/")),
    Case("revisions page", of(FULL, "minutes/revisions/?offset=1&limit=1")),
    Case("revisions bad page", of(FULL, "minutes/revisions/?limit=0"), expect=422, by="python"),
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
DEFAULTS = {"folder_template": "Meetings/{series}", "distribute_on_issue": True, "create_transmittal": False}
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
    Case("all filters", SHARED + "&type=safety&status=completed&search=compare&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an empty type", SHARED + "&type=", check=titles()),
    Case("search in the title", SHARED + "&search=%20BAUBESPRECHUNG%20", check=titles(FIRST)),
    Case("search in the minutes", SHARED + "&search=%D1%81%D0%BC%D0%B5%D1%82%D0%B0", check=titles(FIRST)),
    Case("search in the number", SHARED + "&search=mtg-002", check=titles("meeting 2")),
    Case("search with a wildcard", SHARED + "&search=b-_00001"),
    Case("search for blanks", SHARED + "&search=%20&limit=3"),
    Case("search for a backslash", SHARED + "&search=%5C", by="python"),
    *(
        Case(f"sorted by {name}, {order}", f"{SHARED}&sort_by={name}&sort_order={order}&limit=10")
        for name in ("date", "meeting_date", "created_at", "title", "meeting_number")
        for order in ("asc", "desc")
    ),
    *(
        Case(f"one status sorted by status, {order}", f"{SHARED}&type=design&sort_by=status&sort_order={order}")
        for order in ("asc", "desc")
    ),
    Case("only the direction is given", SHARED + "&sort_order=asc", check=first("meeting 4", 50)),
    Case("sorted by nothing", SHARED + "&sort_by=", check=first("meeting 4", 50)),
    Case("sorted by an unknown name", SHARED + "&sort_by=nothing", by="python"),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "sort_order=up", "search=" + "x" * 201)
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case("one meeting", LIST + FULL, check=lambda body: body["document_ids"] == [DOCUMENT]),
    Case(
        "a meeting of nulls",
        LIST + NULLS,
        check=lambda body: body["attendees"] == [] and body["chairperson_id"] is None and body["series_id"] == "",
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
        check=lambda body: [row["description"] for row in body[:3]] == ["Смета prüfen", "", "a"],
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
            ({"folder_template": " Prot/Öz ", "a": 1}, {"folder_template": "Prot/Öz"}, "rust"),
            ({"distribute_on_issue": False, "create_transmittal": True},) * 2 + ("rust",),
            ({"distribute_on_issue": "no"}, {"distribute_on_issue": False}, "python"),
            ({"folder_template": " ", "create_transmittal": True}, {}, "python"),
            ([], {}, "python"),
        )
    ),
    Case("minutes with an empty project record", COMPANY, who="lead", before=choose("{}")),
    Case(
        "a document id in capitals",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_odd(document_ids=json.dumps([DOCUMENT.replace("7c", "7C")])),
    ),
    Case("a meeting with a document id in capitals", LIST + ODD, who="lead", by="python"),
]
CASES += RECORD_CASES
