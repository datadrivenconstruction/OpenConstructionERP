"""Correspondence: the register and one entry."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_correspondence_correspondence"]
LIST = "/api/v1/correspondence/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "8d3f0000-0000-4000-8000-00000000000{}"
FULL, FOREIGN, FRACTION, ODD_DATE = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)

_MANY = """
    INSERT INTO oe_correspondence_correspondence (id, created_at, updated_at, project_id, reference_number, direction,
                                                  subject, correspondence_type, status, response_required_by, notes)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i,
           CASE WHEN i % 2 = 0 THEN 'incoming' ELSE 'outgoing' END, 'compare ' || i, 'letter',
           CASE WHEN i % 3 = 0 THEN 'closed' ELSE 'open' END, '2026-01-31', repeat('x', 200)
      FROM generate_series(1, $3::int) AS i"""


def day(ahead: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=ahead)).isoformat()


PLAIN = {
    "reference_number": "COR-900",
    "direction": "outgoing",
    "subject": "letter",
    "correspondence_type": "email",
}


def add_entry(project: str, **values: Any) -> Callable[[World], Awaitable[None]]:
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def change(world: World) -> None:
        table = "oe_correspondence_correspondence"
        await world.add(table, **PLAIN, project_id=world.projects[project], **values)

    return change


async def seed(world: World) -> None:
    async def entry(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "reference_number": f"COR-{at:03}",
            "subject": f"letter {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add("oe_correspondence_correspondence", **row)

    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000))
    await entry(
        1,
        id=FULL,
        direction="incoming",
        subject="Tür Süd \u2013 Behinderungsanzeige",
        from_contact_id="c-1",
        to_contact_ids=json.dumps(["c-3", "c-2"]),
        date_sent="2026-05-01",
        date_received="2026-05-02",
        correspondence_type="notice",
        linked_document_ids=json.dumps(["d-1"]),
        linked_transmittal_id="t",
        linked_rfi_id="r",
        status="awaiting_response",
        response_required_by=day(-3),
        contract_clause_ref="§ 6 Abs. 1",
        notes='Смета «Б» "quoted"\n',
        created_by=world.people["ann"],
        attachments=json.dumps(["uploads/a.pdf"]),
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
    )
    for at, (status, due) in enumerate(
        (("open", day(0)), ("open", day(5)), ("responded", day(-5)), ("", day(-1)), ("open", ""), ("open", "soon")),
        start=2,
    ):
        await entry(at, status=status, response_required_by=due, to_contact_ids="null")
    await entry(1, "foreign", id=FOREIGN)


def subjects(*wanted: str):  # noqa: ANN201
    return lambda body: [item["subject"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


FIRST = "Tür Süd \u2013 Behinderungsanzeige"
SHARED = LIST + "?project_id={shared}"
EMPTY = [Case("no entries", SHARED, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50})]
CASES = [
    Case(
        "newest first",
        SHARED,
        check=lambda body: [item["days_until_due"] for item in body["items"][:7]] == [None, None, -1, -5, 5, 0, -3],
    ),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", SHARED + "&limit=100"),
    Case("a page after the end", SHARED + "&offset=1000000", check=lambda body: body["items"] == []),
    Case("by direction", SHARED + "&direction=incoming&limit=5"),
    Case("by type", SHARED + "&type=notice", check=subjects(FIRST)),
    Case("by an empty type", SHARED + "&type=", check=subjects()),
    *(Case(f"status {s}", f"{SHARED}&status={s}") for s in ("open", "awaiting_response", "responded", "closed")),
    Case("all filters", SHARED + "&direction=incoming&type=notice&status=awaiting_response", check=subjects(FIRST)),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "status=bogus", "status=")
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case("a bad status of a foreign project", LIST + "?project_id={foreign}&status=x", expect=422, by="python"),
    Case("one entry", LIST + FULL, check=lambda body: (body["is_overdue"], body["days_until_due"]) == (True, -3)),
    Case("entry of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("entry of the default company", LIST + FOREIGN, who="clerk"),
    Case("entry of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown entry", LIST + UNKNOWN, expect=404),
    Case("entry id that is none", LIST + "nothing", expect=400, by="python"),
    Case("entry id in capitals", LIST + FULL.upper(), by="python"),
    Case(
        "a fraction in the metadata",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_entry("own", id=FRACTION, metadata='{"share": 0.5}'),
    ),
    Case("an entry with a fraction", LIST + FRACTION, who="lead", by="python"),
    Case(
        "a deadline with a time",
        LIST + "?project_id={company}",
        who="lead",
        by="python",
        before=add_entry("company", id=ODD_DATE, response_required_by="2026-01-31T10:00:00"),
    ),
    Case("an entry whose deadline has a time", LIST + ODD_DATE, who="lead", by="python"),
]
