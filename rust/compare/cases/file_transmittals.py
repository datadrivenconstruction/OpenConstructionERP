"""Cases for the list of file transmittals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, Reader, World

API = "/api/v1/file-transmittals/"
ID = "f70a0000-0000-4000-8000-{:012}"
LIST = f"{API}?project_id={{shared}}"
START = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

TABLES = ["oe_file_transmittal_recipient", "oe_file_transmittal_item", "oe_file_transmittal"]


async def seed(world: World) -> None:
    for at, subject in enumerate(("Pläne «A»", "Empty")):
        await world.add(
            "oe_file_transmittal", id=ID.format(at), project_id=world.projects["shared"], number=f"FT-{at}",
            subject=subject, reason_code="for_information", sender_id=None if at else world.people["ann"],
            sent_at=START, status="sent", notes="", created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    for at in range(2):
        await world.add(
            "oe_file_transmittal_item", transmittal_id=ID.format(0), file_kind="document", file_id=ID.format(10 + at),
            sort_order=at, canonical_name_snapshot="a.pdf",
        )  # fmt: skip
    for at, ack in enumerate((START, None, None)):
        await world.add(
            "oe_file_transmittal_recipient", transmittal_id=ID.format(0), email=f"r{at}@example.com",
            display_name="R", role="to", acknowledged_at=ack,
        )  # fmt: skip


EMPTY = [Case("no transmittals", LIST, check=lambda body: body == [])]

CASES = [
    Case("transmittals", LIST, check=lambda body: [row["item_count"] for row in body] == [0, 2]),
    Case("counts", LIST, check=lambda body: body[1]["recipient_count"] == 3 and body[1]["acknowledged_count"] == 1),
    Case("someone else's", f"{API}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", LIST, who=None, expect=401),
]


# -- add_recipient, remove_item ------------------------------------------------------------------

DRAFT, SENT, ELSEWHERE, ITEM, SENT_ITEM = (ID.format(i) for i in range(30, 35))
ROW = "oe_file_transmittal_recipient"
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for id, project, status in ((DRAFT, "mine", "draft"), (SENT, "mine", "sent"), (ELSEWHERE, "foreign", "draft")):
        await world.add(
            "oe_file_transmittal", id=id, project_id=world.projects[project], number=f"FT-{id[-2:]}",
            subject="W", reason_code="for_information", sent_at=START, status=status, notes="",
        )  # fmt: skip
    for id, transmittal in ((ITEM, DRAFT), (SENT_ITEM, SENT)):
        await world.add(
            "oe_file_transmittal_item", id=id, transmittal_id=transmittal, file_kind="document",
            file_id=id, sort_order=0, canonical_name_snapshot="a.pdf",
        )  # fmt: skip
    await world.add(ROW, transmittal_id=DRAFT, email="there@example.com", role="to")


RECIPIENTS = API + "{transmittal_id}/recipients/"
ITEMS = API + "{transmittal_id}/items/{item_id}/"
BASE = {"POST " + RECIPIENTS: f"{API}{DRAFT}/recipients/", "DELETE " + ITEMS: f"{API}{DRAFT}/items/{ITEM}/"}
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=404, by="rust"))
BODY = {"POST " + RECIPIENTS: {"email": "new@example.com"}}
ADDED, GONE = {f"INSERT {ROW}": 1}, {"DELETE oe_file_transmittal_item": 1}


def add(name: str, id: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", ADDED if expect == 201 else {})
    return Case(name, f"{API}{id}/recipients/", method="POST", body=body, expect=expect, **how)


def remove(name: str, id: str, item: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", GONE if expect == 204 else {})
    return Case(name, f"{API}{id}/items/{item}/", method="DELETE", expect=expect, **how)


CASES = [
    *CASES,
    add("a recipient", DRAFT, {"email": " New.One@Example.COM ", "display_name": " Ü ", "role": "cc"}),
    add("an address alone", DRAFT, {"email": "a@example.com"}),
    add("one who is there", DRAFT, {"email": "THERE@example.com", "role": "cc"}, leaves={}),
    add("no address", DRAFT, {"email": "nobody"}, 422, by="python"),
    add("a recipient after sending", SENT, {"email": "a@example.com"}, 409, by="python"),
    add("a recipient on a foreign one", ELSEWHERE, {"email": "a@example.com"}, 404),
    add("a recipient on no transmittal", ID.format(99), {"email": "a@example.com"}, 404, by="python"),
    add("added twice", DRAFT, {"email": "a@example.com"}, again=201),
    add("added at once", DRAFT, {"email": "there@example.com"}, together=4, leaves={}),
    remove("an item", DRAFT, ITEM),
    remove("an item after sending", SENT, SENT_ITEM, 409, by="python"),
    remove("an item of another transmittal", DRAFT, SENT_ITEM, 404, by="python"),
    remove("an item of a foreign one", ELSEWHERE, ITEM, 404),
    remove("removed twice", DRAFT, ITEM, again=404),
    remove("removed at once", DRAFT, ITEM, 0, together=4, statuses=(204, 404), leaves=GONE),
]
