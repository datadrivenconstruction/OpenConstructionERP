"""One transmittal with recipients and items, one bare one and one of a foreign project; the writes on drafts."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

PREFIX = "oe_transmittals_"
TABLES = [
    PREFIX + "item",
    PREFIX + "recipient",
    PREFIX + "transmittal",
    "oe_cde_project_org",
]
ROOT = "/api/v1/transmittals/"
MAIN, RECIPIENT, ITEMS = TABLES[2], TABLES[1], TABLES[0]
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7a2e0000-0000-4000-800c-0000000000{:02}"
FULL, BARE, FOREIGN, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 99))
WRITTEN = "7a400000-0000-4000-8000-0000000000{:02}"
DRAFT, ISSUED, THEIRS, COMPANY, DOCUMENT, THERE, LOCKED = (WRITTEN.format(i) for i in (1, 2, 3, 4, 5, 10, 11))


async def seed(world: World) -> None:
    for second, (key, project, number) in enumerate(
        ((FULL, "shared", "TM-001"), (BARE, "shared", "TM-002"), (FOREIGN, "foreign", "X-1"))
    ):
        await world.add(
            PREFIX + "transmittal",
            id=key,
            project_id=world.projects[project],
            transmittal_number=number,
            subject="Pläne – Rohbau",
            purpose_code="for_approval",
            issued_date="2026-05-06" if key == FULL else None,
            is_locked=key == FULL,
            status="issued" if key == FULL else "draft",
            sender_org_id=UNKNOWN if key == FULL else None,
            created_by=world.people["ann"] if key == FULL else None,
            metadata=json.dumps({"z": 1.5, "a": "Ü"}) if key == FULL else "{}",
            created_at=START + timedelta(seconds=second),
            updated_at=START + timedelta(days=1, microseconds=10),
        )
    for name, acknowledged in (("Büro Süd", START + timedelta(hours=2, microseconds=300)), (None, None)):
        await world.add(
            PREFIX + "recipient",
            transmittal_id=FULL,
            recipient_name=name,
            recipient_email="site@example.com" if name else None,
            recipient_user_id=None if name else world.people["ben"],
            acknowledged_at=acknowledged,
            responded_at=acknowledged,
            response="ok" if name else None,
            created_at=START,
        )
    for number in (1, 2):
        await world.add(
            PREFIX + "item",
            transmittal_id=FULL,
            item_number=number,
            document_id=UNKNOWN if number == 1 else None,
            description=f"Blatt {number}",
            created_at=START + timedelta(seconds=number),
        )
    await drafts(world)


READY, NOBODY, VAGUE, REVISED, ORGANISATION = (WRITTEN.format(i) for i in range(30, 35))


async def to_issue(world: World) -> None:
    """Drafts to issue, and the organisation a user drafts for."""
    for id, due in ((READY, "2026-06-01"), (NOBODY, None), (VAGUE, None), (REVISED, None)):
        await world.fill(
            MAIN, id=id, project_id=world.projects["mine"], transmittal_number=f"TR-{id[-2:]}", subject="Pl\u00e4ne",
            purpose_code="for_review", status="draft", metadata="{}", response_due_date=due,
            created_by=world.people["lead"] if id == READY else None,
        )  # fmt: skip
    for user in ("ben", "ann"):
        await world.fill(RECIPIENT, transmittal_id=READY, recipient_user_id=world.people[user], created_at=START)
    await world.fill(RECIPIENT, transmittal_id=READY, recipient_name="Site", action_required="Check")
    await world.fill(RECIPIENT, transmittal_id=VAGUE, recipient_name=" ", action_required="Check")
    await world.fill(RECIPIENT, transmittal_id=REVISED, recipient_name="Site", action_required="Check")
    await world.fill(ITEMS, transmittal_id=READY, item_number=1, description="Plan")
    await world.fill(ITEMS, transmittal_id=VAGUE, item_number=4, description=" ")
    await world.fill(ITEMS, transmittal_id=REVISED, item_number=1, revision_id=UNKNOWN)
    project = world.projects["company"]
    team = await world.fill("oe_teams_team", project_id=project, name="Planner", metadata="{}")
    await world.fill("oe_teams_membership", team_id=team, user_id=world.people["lead"])
    await world.fill(
        "oe_cde_project_org", id=ORGANISATION, project_id=project, team_id=team, code="PLA", name="Planner \u00dc",
        status="active", metadata="{}",
    )  # fmt: skip


async def drafts(world: World) -> None:
    """What the writes work on."""
    await to_issue(world)
    await answering(world)
    for id, project, locked in (
        (DRAFT, "shared", False),
        (ISSUED, "shared", True),
        (THEIRS, "foreign", False),
        (COMPANY, "company", False),
    ):
        await world.fill(
            MAIN, id=id, project_id=world.projects[project], transmittal_number=f"TR-{id[-2:]}", subject="W",
            purpose_code="for_information", status="draft", is_locked=locked, metadata="{}",
            created_at=START - timedelta(days=1),
        )  # fmt: skip
    for id, transmittal in ((THERE, DRAFT), (LOCKED, ISSUED)):
        await world.fill(RECIPIENT, id=id, transmittal_id=transmittal, recipient_name="R")
    await world.fill(ITEMS, transmittal_id=DRAFT, item_number=1)
    await world.fill("oe_documents_document", id=DOCUMENT, project_id=world.projects["company"], name="Plan")


EMPTY = []

CASES = [
    Case("a transmittal", ROOT + FULL, check=lambda body: len(body["items"]) == 2 and len(body["recipients"]) == 2),
    Case("a bare transmittal", ROOT + BARE, check=lambda body: body["items"] == []),
    Case("a transmittal of a foreign project", ROOT + FOREIGN, expect=404),
    Case("a transmittal, an outsider", ROOT + FULL, who="stranger", expect=404),
    Case("a transmittal, no sign-in", ROOT + FULL, who=None, expect=401),
    Case("a transmittal, a role without the permission", ROOT + FULL, who="nobody", expect=403),
    Case("a transmittal, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a transmittal, an id that is none", ROOT + "nothing", expect=400, by="python"),
]

SHARED = ROOT + "?project_id={shared}"
CASES += [
    Case("the transmittals", SHARED, check=lambda body: body["total"] == 4 and len(body["items"][1]["items"]) == 2),
    Case("the transmittals issued", SHARED + "&status=issued", check=lambda body: body["total"] == 1),
    Case("the transmittals of no such status", SHARED + "&status=gone", check=lambda body: body["items"] == []),
    Case("the transmittals, a second page", SHARED + "&offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("the transmittals, too many asked", SHARED + "&limit=101", expect=422, by="python"),
    Case("the transmittals of a foreign project", ROOT + "?project_id={foreign}", expect=404),
    Case("the transmittals, an outsider", SHARED, who="stranger", expect=404),
    Case("the transmittals, a role without the permission", SHARED, who="nobody", expect=403),
    Case("the transmittals, no sign-in", SHARED, who=None, expect=401),
]

RECIPIENTS = ROOT + "{transmittal_id}/recipients/"
ONE_RECIPIENT = ROOT + "{transmittal_id}/recipients/{recipient_id}"
ONE = ROOT + "{transmittal_id}"
BASE = {
    "POST " + RECIPIENTS: f"{ROOT}{DRAFT}/recipients/",
    "DELETE " + ONE_RECIPIENT: f"{ROOT}{DRAFT}/recipients/{THERE}",
    "DELETE " + ONE: ROOT + DRAFT,
    "PATCH " + ONE: ROOT + DRAFT,
    "POST " + ONE + "/issue/": f"{ROOT}{READY}/issue/",
}
FIRST = {"subject": "New", "purpose_code": "for_review"}
BODY = {
    "POST " + RECIPIENTS: {"recipient_name": "New"},
    "PATCH " + ONE: {"subject": "New"},
    "POST " + ROOT: {"project_id": "{project_id}", **FIRST},
}


def case(name: str, method: str, path: str, expect: int, **how: Any) -> Case:
    if expect not in (200, 201, 204, 0):
        how.setdefault("leaves", {})
    return Case(name, ROOT + path, method=method, expect=expect, **how)


def add(name: str, id: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return case(name, "POST", f"{id}/recipients/", expect, body=body, **how)


GONE = {f"DELETE {MAIN}": 1, f"DELETE {RECIPIENT}": 1, f"DELETE {ITEMS}": 1}
EVERY = {
    "recipient_org_id": WRITTEN.format(20), "recipient_user_id": WRITTEN.format(21), "recipient_name": " Büro Ü ",
    "recipient_email": "a@example.com", "action_required": "  ",
}  # fmt: skip
CASES += [
    add("a recipient with every field", DRAFT, EVERY, leaves={f"INSERT {RECIPIENT}": 1}),
    add("a bare recipient", DRAFT, {}, leaves={f"INSERT {RECIPIENT}": 1}),
    add("a name with a line break", DRAFT, {"recipient_name": "a\nb"}, by="python"),
    add("a recipient once issued", ISSUED, {}, 409, by="python"),
    add("a recipient on a foreign one", THEIRS, {}, 404),
    add("a recipient on none", UNKNOWN, {}, 404, by="python"),
    add("added twice", DRAFT, {"recipient_name": "x"}, again=201),
    add("added at once", DRAFT, {"recipient_name": "x"}, together=4, leaves={f"INSERT {RECIPIENT}": 4}),
    case("a recipient removed", "DELETE", f"{DRAFT}/recipients/{THERE}", 204, leaves={f"DELETE {RECIPIENT}": 1}),
    case("removed once issued", "DELETE", f"{ISSUED}/recipients/{LOCKED}", 409, by="python"),
    case("a recipient of another one", "DELETE", f"{DRAFT}/recipients/{LOCKED}", 404, by="python"),
    case("removed from a foreign one", "DELETE", f"{THEIRS}/recipients/{THERE}", 404),
    case("removed twice", "DELETE", f"{DRAFT}/recipients/{THERE}", 204, again=404),
    case("removed at once", "DELETE", f"{DRAFT}/recipients/{THERE}", 0, together=4, statuses=(204, 404)),
    case("a transmittal deleted", "DELETE", DRAFT, 204, who="manager", leaves=GONE),
    case("an issued one deleted", "DELETE", ISSUED, 409, who="manager", by="python"),
    case("deleted by an editor", "DELETE", DRAFT, 403),
    case("a foreign one deleted", "DELETE", THEIRS, 404, who="lead"),
    case("none deleted", "DELETE", UNKNOWN, 404, who="manager", by="python"),
    case("deleted twice", "DELETE", DRAFT, 204, who="manager", again=404),
    case("deleted at once", "DELETE", DRAFT, 0, who="manager", together=4, statuses=(204, 404), leaves=GONE),
]

# ── A draft changed, with the rules of the module ──


def edit(name: str, body: Any, expect: int = 200, id: str = DRAFT, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {MAIN}": 1})
    return case(f"draft: {name}", "PATCH", id, expect, body=body, **how)


GERMAN = {"Accept-Language": "de"}
SENT_TWICE = {"items": [{"item_number": number} for number in (10, 2, 10, 2, 1)]}
CASES += [
    edit(
        "every field",
        {
            "subject": " Pl\u00e4ne ",
            "sender_org_id": WRITTEN.format(20),
            "purpose_code": "for_tender",
            "issued_date": "2026-05-06",
            "response_due_date": "2026-05-06",
            "cover_note": "",
            "metadata": {"a": [1, None], "b": 0.5},
            "recipients": [EVERY, {}],
            "items": [{"item_number": 2, "description": " x ", "notes": "a\nb"}, {"item_number": 1}],
        },
        leaves={
            f"UPDATE {MAIN}": 1,
            f"DELETE {RECIPIENT}": 1,
            f"INSERT {RECIPIENT}": 2,
            f"DELETE {ITEMS}": 1,
            f"INSERT {ITEMS}": 2,
        },
        check=lambda body: (
            [line["item_number"] for line in body["items"]] == [2, 1]
            and [one["recipient_name"] for one in body["recipients"]] == ["B\u00fcro \u00dc", None]
        ),
    ),
    edit("nothing", {}, leaves={}),
    edit(
        "no recipients and no items",
        {"recipients": [], "items": []},
        leaves={
            f"DELETE {RECIPIENT}": 1,
            f"DELETE {ITEMS}": 1,
        },
    ),  # fmt: skip
    edit("a null for the lists", {"recipients": None, "items": None}, leaves={}),
    edit("a day taken away", {"issued_date": None, "sender_org_id": None}),
    edit(
        "a number twice",
        SENT_TWICE,
        422,
        check=lambda body: body["detail"]["errors"][0]["params"] == {"numbers": "10, 2"},
    ),
    edit("a number twice, German", SENT_TWICE, 422, headers=GERMAN),
    edit(
        "a document of the project",
        {"items": [{"item_number": 1, "document_id": DOCUMENT}]},
        id=COMPANY,
        who="lead",
        leaves={f"INSERT {ITEMS}": 1},
    ),
    edit("a document of another project", {"items": [{"item_number": 1, "document_id": DOCUMENT}]}, 422, by="python"),
    edit("a revision nobody has", {"items": [{"item_number": 1, "revision_id": UNKNOWN}]}, 422, by="python"),
    edit("due before it is sent", {"issued_date": "2026-05-06", "response_due_date": "2026-05-05"}, 422, by="python"),
    edit("an item without a number", {"items": [{}]}, 422, by="python"),
    edit("a purpose that is none", {"purpose_code": "for_fun"}, 422, by="python"),
    edit("a null for the subject", {"subject": None}, 0, by="python"),
    edit("once issued", {"subject": "x"}, 409, id=ISSUED, by="python"),
    edit("a foreign one", {"subject": "x"}, 404, id=THEIRS),
    edit("no such one", {"subject": "x"}, 404, id=UNKNOWN, by="python"),
    edit("by a viewer", {"subject": "x"}, 403, id=BARE, who="viewer"),
    edit("twice", {"subject": "x"}, again=200, leaves={f"UPDATE {MAIN}": 2}),
    edit("at once", {"subject": "x"}, together=3),
]


def draft(name: str, body: dict[str, Any], expect: int = 201, project: str = "{mine}", **how: Any) -> Case:
    if expect == 201 and "again" not in how and "together" not in how:
        lines = {RECIPIENT: len(body.get("recipients", [])), ITEMS: len(body.get("items", []))}
        how.setdefault("leaves", {f"INSERT {MAIN}": 1} | {f"INSERT {table}": n for table, n in lines.items() if n})
    return case(f"new: {name}", "POST", "", expect, body={"project_id": project, **FIRST, **body}, **how)


def numbered(number: str):  # noqa: ANN201
    return lambda body: body["transmittal_number"] == number


def issue(name: str, id: str, expect: int = 200, **how: Any) -> Case:
    return case(f"issue: {name}", "POST", f"{id}/issue/", expect, **how)


WEEK = {"issued_date": "2026-02-25", "metadata": {"response_period_days": 7}}
CASES += [
    draft("the least", {}, check=numbered("TR-034")),
    draft(
        "every field",
        {
            "subject": " Pl\u00e4ne ",
            "sender_org_id": UNKNOWN,
            "purpose_code": "for_tender",
            "issued_date": "2026-05-06",
            "response_due_date": "2026-05-06",
            "cover_note": " a\nb ",
            "metadata": {"numbering_prefix": " P1 ", "numbering_pad": 5, "z": [1.5]},
            "recipients": [EVERY, {}],
            "items": [{"item_number": 2, "description": " x "}, {"item_number": 1}],
        },
        check=numbered("P1-00001"),
    ),  # fmt: skip
    draft("due a week later", WEEK, check=lambda body: body["response_due_date"] == "2026-03-04"),
    draft("due in less than no time", {**WEEK, "metadata": {"response_period_days": -1}}, 422, by="python"),
    draft("a period without a day", {"metadata": {"response_period_days": 7}}),
    draft(
        "for an organisation",
        {"items": [{"item_number": 1, "document_id": DOCUMENT}], "metadata": {"a": 1}},
        project="{company}",
        who="lead",
        check=lambda body: body["sender_org_id"] == ORGANISATION and body["metadata"]["originator_code"] == "PLA",
    ),
    draft("a document of others", {"items": [{"item_number": 1, "document_id": DOCUMENT}]}, 422, by="python"),
    draft("a number twice", SENT_TWICE, 422),
    draft("a number twice, German", SENT_TWICE, 422, headers=GERMAN),
    draft("due before it is sent", {"issued_date": "2026-05-06", "response_due_date": "2026-05-05"}, 422, by="python"),
    draft("no subject", {"subject": " "}, 422, by="python"),
    draft("no purpose", {"purpose_code": None}, 422, by="python"),
    draft("a null for the items", {"items": None}, 422, by="python"),
    draft("a foreign project", {}, 404, project="{foreign}", who="stranger"),
    draft("by a viewer", {}, 403, who="viewer"),
    draft("twice", {}, again=201, leaves={f"INSERT {MAIN}": 2}),
    issue("a good one", READY, check=lambda body: body["status"] == "issued" and body["is_locked"]),
    issue("nothing in it", NOBODY, 422, by="python"),
    issue("a vague one", VAGUE, 422),
    issue("a vague one, German", VAGUE, 422, headers=GERMAN),
    issue("a revision others look at", REVISED, 0, by="python"),
    issue("once issued", ISSUED, 409, by="python"),
    issue("a foreign one", THEIRS, 404),
    issue("no such one", UNKNOWN, 404, by="python"),
    issue("by a viewer", BARE, 403, who="viewer"),
    issue("twice", READY, again=409),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "new: the least", "metadata"),
]


# ── A recipient answers ──

SENT_OUT, ALREADY, ONE_LEFT = (WRITTEN.format(i) for i in (50, 51, 52))


async def answering(world: World) -> None:
    await world.fill(
        MAIN, id=SENT_OUT, project_id=world.projects["mine"], transmittal_number="ANSWERED", subject="Pl\u00e4ne",
        purpose_code="for_review", status="issued", is_locked=True, metadata="{}", created_by=world.people["lead"],
    )  # fmt: skip
    await world.fill(RECIPIENT, id=ONE_LEFT, transmittal_id=SENT_OUT, recipient_user_id=world.people["ben"])
    await world.fill(
        RECIPIENT, id=ALREADY, transmittal_id=SENT_OUT, recipient_name="Done", acknowledged_at=START,
        responded_at=START, response="ok",
    )  # fmt: skip


ANSWER = ROOT + "{transmittal_id}/recipients/{recipient_id}/"
BASE["POST " + ANSWER + "acknowledge/"] = f"{ROOT}{SENT_OUT}/recipients/{ONE_LEFT}/acknowledge/"
BASE["POST " + ANSWER + "respond/"] = f"{ROOT}{SENT_OUT}/recipients/{ONE_LEFT}/respond/"
BODY["POST " + ANSWER + "acknowledge/"] = {}
BODY["POST " + ANSWER + "respond/"] = {"response": "Gesehen"}


def answer(name: str, what: str, recipient: str, expect: int = 200, id: str = SENT_OUT, **how: Any) -> Case:
    how.setdefault("body", {} if what == "acknowledge" else {"response": " Gesehen \u00dc "})
    return case(f"{what}: {name}", "POST", f"{id}/recipients/{recipient}/{what}/", expect, **how)


CASES += [
    answer("a good one", "acknowledge", ONE_LEFT),
    answer("twice", "acknowledge", ONE_LEFT, again=409),
    answer("done already", "acknowledge", ALREADY, 409, by="python"),
    answer("a draft", "acknowledge", THERE, 400, id=DRAFT, by="python"),
    answer("a recipient of another one", "acknowledge", THERE, 404, by="python"),
    answer("a foreign one", "acknowledge", ONE_LEFT, 404, id=THEIRS),
    answer("no such one", "acknowledge", ONE_LEFT, 404, id=UNKNOWN, by="python"),
    answer("by a viewer", "acknowledge", ONE_LEFT, 403, who="viewer"),
    answer("the last answer closes", "respond", ONE_LEFT),
    answer("a long one", "respond", ONE_LEFT, body={"response": "\u00fc" * 300}),
    answer("twice", "respond", ONE_LEFT, again=409),
    answer("done already", "respond", ALREADY, 409, by="python"),
    answer("nothing said", "respond", ONE_LEFT, 422, body={"response": "  "}, by="python"),
    answer("a draft", "respond", THERE, 400, id=DRAFT, by="python"),
    answer("a foreign one", "respond", ONE_LEFT, 404, id=THEIRS),
    answer("by a viewer", "respond", ONE_LEFT, 403, who="viewer"),
]
