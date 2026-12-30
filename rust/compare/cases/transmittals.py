"""One transmittal with recipients and items, one bare one and one of a foreign project; the writes on drafts."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

PREFIX = "oe_transmittals_"
TABLES = [PREFIX + "item", PREFIX + "recipient", PREFIX + "transmittal"]
ROOT = "/api/v1/transmittals/"
MAIN, RECIPIENT, ITEMS = TABLES[2], TABLES[1], TABLES[0]
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7a2e0000-0000-4000-800c-0000000000{:02}"
FULL, BARE, FOREIGN, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 99))
WRITTEN = "7a400000-0000-4000-8000-0000000000{:02}"
DRAFT, ISSUED, THEIRS, COMPANY, DOCUMENT, THERE, LOCKED = (WRITTEN.format(i) for i in (1, 2, 3, 4, 5, 10, 11))


async def seed(world: World) -> None:
    for key, project, number in ((FULL, "shared", "TM-001"), (BARE, "shared", "TM-002"), (FOREIGN, "foreign", "X-1")):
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
            created_at=START,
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


async def drafts(world: World) -> None:
    """What the writes work on."""
    for id, project, locked in (
        (DRAFT, "mine", False),
        (ISSUED, "mine", True),
        (THEIRS, "foreign", False),
        (COMPANY, "company", False),
    ):
        await world.fill(
            MAIN, id=id, project_id=world.projects[project], transmittal_number=f"TR-{id[-2:]}", subject="W",
            purpose_code="for_information", status="draft", is_locked=locked, metadata="{}",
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

RECIPIENTS = ROOT + "{transmittal_id}/recipients/"
ONE_RECIPIENT = ROOT + "{transmittal_id}/recipients/{recipient_id}"
ONE = ROOT + "{transmittal_id}"
BASE = {
    "POST " + RECIPIENTS: f"{ROOT}{DRAFT}/recipients/",
    "DELETE " + ONE_RECIPIENT: f"{ROOT}{DRAFT}/recipients/{THERE}",
    "DELETE " + ONE: ROOT + DRAFT,
    "PATCH " + ONE: ROOT + DRAFT,
}
BODY = {"POST " + RECIPIENTS: {"recipient_name": "New"}, "PATCH " + ONE: {"subject": "New"}}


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
    edit("no recipients and no items", {"recipients": [], "items": []}, leaves={
        f"DELETE {RECIPIENT}": 1, f"DELETE {ITEMS}": 1,
    }),  # fmt: skip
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
