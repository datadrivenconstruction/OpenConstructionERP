"""Correspondence: the register, one entry, a new one and its changes."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

from app.core.storage import module_uploads_dir

TABLES = ["oe_correspondence_correspondence"]
LIST = "/api/v1/correspondence/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "8d3f0000-0000-4000-8000-00000000000{}"
FULL, FOREIGN, FRACTION, ODD_DATE = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(9)
ENTRY = LIST + "{correspondence_id}"
RECORDS = {ENTRY: True}
# Python words in the language of the reader that there is nothing to remove.
MISSING = {"DELETE " + ENTRY: "python"}
NEW = {"project_id": "{mine}", "direction": "outgoing", "subject": "New", "correspondence_type": "letter"}
BODY = {"POST " + LIST: NEW | {"project_id": "{project_id}"}, "PATCH " + ENTRY: {"subject": "Changed"}}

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
    # To change, one in each project. In `shared` it is older than the entries above.
    for project in ("shared", "own", "foreign", "mine", "company", "archived"):
        world.objects[f"correspondence_id_{project}"] = await entry(
            -1,
            project,
            reference_number="COR-012",
            direction="outgoing",
            date_sent="2026-03-01",
            date_received="2026-03-03",
            response_required_by="2026-03-17",
            metadata=json.dumps({"b": 1, "a": None}),
        )
    await stored(world)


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

# ── Writes, with the rules of the module ──

GERMAN = {"Accept-Language": "de"}
MINE = LIST + "{correspondence_id_mine}"
CHANGED = {"UPDATE oe_correspondence_correspondence": 1}


def heard(rows: dict[str, int], times: int = 1, updates: int | None = None) -> dict[str, int]:
    """The rows of a change, and the event of it that the webhook is sent."""
    updates = times if updates is None else updates
    told = {"INSERT oe_integrations_delivery": times}
    return rows | told | ({"UPDATE oe_integrations_delivery": updates} if updates else {})


FILED = heard({"INSERT oe_correspondence_correspondence": 1})


def filed(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect:
        how.setdefault("leaves", FILED if expect == 201 else {})
    sent = NEW | body if isinstance(body, dict) else body
    return Case(f"new entry: {name}", LIST, method="POST", body=sent, expect=expect, **how)


def edited(name: str, body: Any, expect: int = 200, path: str = MINE, **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(f"entry: {name}", path, method="PATCH", body=body, expect=expect, **how)


def refused(rule: str) -> Callable[[Any], bool]:
    return lambda body: body["detail"]["code"] == f"correspondence.{rule}"


EARLY, LATE = "received_not_before_sent", "response_deadline_after_notice"
DATES = {"date_sent": "2026-03-01", "date_received": "2026-03-03"}
CASES += [
    filed("the next number", {}, check=lambda body: body["reference_number"] == "COR-013"),
    filed(
        "every field",
        {
            **DATES,
            "direction": "incoming",
            "subject": "  T\u00fcr\r\nBcc: x\t S\u00fcd  ",
            "from_contact_id": " c-1 ",
            "to_contact_ids": ["c-3", " c-2 "],
            "correspondence_type": "notice",
            "linked_document_ids": ["d-1"],
            "linked_transmittal_id": "t",
            "linked_rfi_id": "",
            "status": "awaiting_response",
            "response_required_by": "2026-03-03",
            "contract_clause_ref": "NEC\r\ncl. 61.3",
            "notes": "a\nb",
            "metadata": {"b": [1, None], "a": {"z": "\u00fc"}},
        },
        check=lambda body: (
            body["subject"] == "T\u00fcrBcc: x S\u00fcd"
            and body["contract_clause_ref"] == "NEC cl. 61.3"
            and body["to_contact_ids"] == ["c-3", "c-2"]
            and body["is_overdue"]
        ),
    ),
    filed("a notice without a clause", {"correspondence_type": "notice", "contract_clause_ref": " "}),
    filed("received too early", {**DATES, "date_received": "2026-02-20"}, 422, check=refused(EARLY)),
    filed("received too early, German", DATES | {"date_received": "2026-02-20"}, 422, headers=GERMAN),
    filed(
        "a deadline before it arrived",
        {**DATES, "direction": "incoming", "response_required_by": "2026-03-02"},
        422,
        check=refused(LATE),
    ),
    filed("a deadline after it left", {**DATES, "response_required_by": "2026-03-02"}),
    filed(
        "a deadline before it left, German",
        {**DATES, "response_required_by": "2026-02-28"},
        422,
        headers=GERMAN,
        check=refused(LATE),
    ),
    filed("a day that no month has", {"date_sent": "2026-02-30"}, by="python"),
    filed("a day written in another way", {"date_sent": "1.3.2026"}, 422, by="python"),
    filed("a subject of control characters", {"subject": "\u0001"}, 422, by="python"),
    filed("a type that is none", {"correspondence_type": "fax"}, 422, by="python"),
    filed("a fraction in the metadata", {"metadata": {"share": 0.5}}, by="python"),
    filed("no body", "[]", 422, by="python"),
    filed("by a viewer", {}, 403, who="viewer"),
    filed("in a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    filed("in no project", {"project_id": UNKNOWN}, 404),
    filed("sent again", {}, again=201, leaves=heard({"INSERT oe_correspondence_correspondence": 2}, 2)),
    filed("at once", {}, together=3, leaves=heard({"INSERT oe_correspondence_correspondence": 3}, 3, 0)),
    edited(
        "every field",
        {
            "direction": "incoming",
            "subject": " Neu\n",
            "from_contact_id": "c-9",
            "to_contact_ids": [],
            "date_sent": "2026-03-02",
            "date_received": None,
            "correspondence_type": "memo",
            "linked_document_ids": ["d-2", "\u00fc"],
            "linked_transmittal_id": None,
            "linked_rfi_id": "r",
            "status": "closed",
            "response_required_by": "2026-04-01",
            "contract_clause_ref": "",
            "notes": None,
            "metadata": {"a": 2, "c": []},
        },
        check=lambda body: body["metadata"] == {"b": 1, "a": 2, "c": []} and body["contract_clause_ref"] is None,
    ),
    edited("nothing sent", {}, leaves={}),
    edited("the same words", {"subject": "letter -1"}),
    edited("a deadline before the letter", {"response_required_by": "2026-02-28"}, 422, check=refused(LATE)),
    edited("a deadline before the letter, German", {"response_required_by": "2026-02-28"}, 422, headers=GERMAN),
    edited("received too early", {"date_received": "2026-02-01"}, 422, check=refused(EARLY)),
    edited("made a notice", {"correspondence_type": "notice"}),
    edited("a null for the subject", {"subject": None}, 0, by="python"),
    edited("a status that is none", {"status": "lost"}, 422, by="python"),
    edited("by a viewer", {"subject": "x"}, 403, who="viewer", path=LIST + FULL),
    edited("of a foreign project", {"subject": "x"}, 404, who="stranger", path=LIST + FOREIGN),
    edited("of no project", {"subject": "x"}, 404, path=LIST + UNKNOWN),
    edited("twice", {"subject": "x"}, again=200, leaves=heard({"UPDATE oe_correspondence_correspondence": 2}, 2)),
    edited("at once", {"subject": "x"}, together=3, leaves=heard(CHANGED, 3, 0)),
]


def removed(name: str, expect: int = 204, path: str = LIST + "{correspondence_id_shared}", **how: Any) -> Case:
    how.setdefault("leaves", heard({f"DELETE {TABLES[0]}": 1}) if expect == 204 else {})
    return Case(f"entry removed: {name}", path, method="DELETE", expect=expect, **how)


CASES += [
    removed("by a manager", who="manager"),
    removed("by an editor", 403),
    removed("no such one", 404, LIST + UNKNOWN, who="manager", by="python"),
    removed("a foreign one", 404, LIST + FOREIGN, who="lead"),
    removed("twice", who="manager", again=404),
    removed("at once", 0, who="manager", together=4, statuses=(204, 404), python_repeats=True,
            leaves=heard({f"DELETE {TABLES[0]}": 1}, 1, 0)),
]

# ── Attachments ──

ATTACHED = MINE + "/attachments/"
FILE = LIST + "{correspondence_id_shared}/attachments/{}"
PDF = "%PDF-1.7 compare " + "x" * 2000
STORED = "8d3f0000-0000-4000-8000-000000000001_0a1b2c3d__Plan.pdf"
RANDOM = r"(?<=_)[0-9a-f]{8}(?=__)"


async def stored(world: World) -> None:
    """The files of the entry in `shared`: one that is there, one that is not, one outside."""
    folder = module_uploads_dir("correspondence", "attachments")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / STORED).write_bytes(PDF.encode())
    names = [f"correspondence/attachments/{STORED}", "correspondence/attachments/gone.pdf", "../outside.pdf"]
    await world.db.execute(
        "UPDATE oe_correspondence_correspondence SET attachments = $1::text::json WHERE id = $2",
        json.dumps(names),
        world.objects["correspondence_id_shared"],
    )


def got(name: str, index: str = "0", expect: int = 200, **how: Any) -> Case:
    path = LIST + "{correspondence_id_shared}/attachments/" + index
    return Case(f"attachment: {name}", path, expect=expect, before=stored, **how)


def sent(name: str, content: str = PDF, filename: str = "Plan.pdf", expect: int = 200, **how: Any) -> Case:
    body = (
        f'--compare\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/pdf\r\n\r\n{content}\r\n--compare--\r\n"
    )
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    how.setdefault("path", ATTACHED)
    how["headers"] = {"Content-Type": "multipart/form-data; boundary=compare"} | how.get("headers", {})
    return Case(f"attach: {name}", method="POST", body=body, expect=expect, random=RANDOM, **how)


CASES += [
    got("the whole file"),
    got("the first bytes", headers={"Range": "bytes=0-9"}, expect=206),
    got("the end", headers={"Range": "bytes=-7"}, expect=206),
    got("a range after the end", headers={"Range": "bytes=999999-"}, expect=416, by="python"),
    got("no file on disk", "1", expect=404, by="python"),
    got("a path that leaves the uploads", "2", expect=403, by="python"),
    got("no such index", "3", expect=404),
    got("a negative index", "-1", expect=404, by="python"),
    got("a foreign person", who="stranger", expect=404),
    got("no sign-in", who=None, expect=401),
    Case("attachment of an unknown entry", LIST + UNKNOWN + "/attachments/0", expect=404),
    sent("a PDF"),
    sent("a name with a folder and marks", filename="a/b/S\u00fcd <1>?.pdf"),
    sent("an empty file", "", expect=400, by="python"),
    sent("a text", "plain text", expect=415, by="python"),
    sent("unknown entry", path=LIST + UNKNOWN + "/attachments/", expect=404),
    sent("a foreign person", who="stranger", expect=404),
    sent("a viewer", who="viewer", expect=403, by="python"),
]
