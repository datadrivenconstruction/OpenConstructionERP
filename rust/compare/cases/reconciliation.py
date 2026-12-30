"""Cases for the thread of an event and for the decisions on its links."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

ID = "3f5a0000-0000-4000-8000-{:012}"
APART = ID.format(900)
API = "/api/v1/reconciliation/projects/{shared}"
LINKS = f"{API}/record-links"

LETTER, ORDER, NOTICE, REQUEST, VARIATION, MOC = (
    "oe_correspondence_correspondence", "oe_changeorders_order", "oe_variations_notice", "oe_variations_request",
    "oe_variations_order", "oe_moc_entry",
)  # fmt: skip

TABLES = ["oe_record_link"]

START = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)


def thread(event: str) -> str:
    return f"{API}/events/{event}/thread"


async def link(
    world: World, at: int, left: tuple[str, int], right: tuple[str, int], status: str, **values: Any
) -> None:
    row = {
        "project_id": APART, "left_type": left[0], "left_id": ID.format(left[1]), "right_type": right[0],
        "right_id": ID.format(right[1]), "relation": "same_event", "confidence": Decimal("0.9000"), "status": status,
        "metadata": "{}", "created_at": START + timedelta(minutes=at), **values,
    }  # fmt: skip
    await world.fill("oe_record_link", id=ID.format(at), **row)


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def arrive(world: World) -> None:
    await world.project_apart(APART)

    async def record(table: str, at: int, title: str, text: str = "", **values: Any) -> None:
        names = ("subject", "notes") if table == LETTER else ("title", "description")
        row = {names[0]: title, names[1]: text, **values}
        if table == VARIATION:
            del row["description"]
        await world.fill(table, id=ID.format(at), project_id=APART, **row)

    # One event under several names of the same code.
    await record(
        LETTER, 1, "Re: Fwd: Delay of  slab", "see CO 014 and rfi_7", from_contact_id=" Acme ", date_sent="2026-05-01",
        reference_number="COR-001", linked_rfi_id="",
    )  # fmt: skip
    await record(
        ORDER, 2, "delay of slab", "Задержка (CO-14)", ball_in_court="", submitted_by="ACME", submitted_at="2026-05-01",
        code="CO-014",
    )  # fmt: skip
    await record(NOTICE, 3, "Notice", "about MoC_3", ball_in_court="acme", raised_at="2026-05-16T00:00:00", code="VN-1")
    await record(MOC, 4, "Other pump", "", proposed_by="acme", proposed_at="2026-05-16T00:00:00Z", code="MoC-3")
    await record(REQUEST, 5, "Lift", "RFI-0007.", requested_at="2026-05-01T10:30:00.250000+02:00", code="VR-9")
    await record(VARIATION, 6, "Order", code="VO-2", agreed_at="", signed_by="x")
    # The subject alone is not enough, with the same party at the same time it is.
    await record(NOTICE, 7, "RE: Order", raised_by=" X ", raised_at="soon", code="VN-7")
    await record(MOC, 8, "Lonely", proposed_by="x", proposed_at="2026-06-01", code="MoC-88")
    await record(LETTER, 9, "Aw:lonely", from_contact_id="X", date_received="2026-06-01", reference_number="L-9")
    await record(LETTER, 10, "LONELY", from_contact_id="X", date_received="2026-06-02", reference_number="L-10")
    # Not a code: another word, letters behind the number, no number.
    await record(REQUEST, 11, "xCO-14 CO-14a CO- 14 ISO 14 éRFI-7", code="none")
    # The capital of the Turkish i is another letter in a code, the small one is not.
    await record(REQUEST, 12, "RFİ-7", code="T-1")
    await record(REQUEST, 13, "rfı 07", code="T-2")

    await link(world, 101, ("change_order", 2), ("correspondence", 1), "confirmed", created_by=world.people["ann"])
    await link(world, 102, ("moc", 4), ("notice", 3), "rejected", confidence=Decimal("0.6"))
    await link(world, 103, ("variation_request", 5), ("correspondence", 1), "suggested", confidence=Decimal(0))
    await link(world, 104, ("change_order", 99), ("notice", 7), "rejected", relation="", confidence=Decimal(1))


def records(*wanted: int) -> Callable[[Any], bool]:
    return lambda body: [row["record_id"] for row in body["records"]] == [ID.format(at) for at in wanted]


def counts(confirmed: int, rejected: int, links: int) -> Callable[[Any], bool]:
    return lambda body: (body["confirmed_count"], body["rejected_count"], len(body["links"])) == (
        confirmed, rejected, links,
    )  # fmt: skip


def both(*checks: Callable[[Any], bool]) -> Callable[[Any], bool]:
    return lambda body: all(check(body) for check in checks)


def then(*steps: tuple[str, Any]) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        for sql, value in steps:
            await world.db.execute(sql, value)

    return change


async def leave(world: World) -> None:
    await world.clear_apart(APART, "oe_record_link", LETTER, ORDER, NOTICE, REQUEST, VARIATION, MOC)


MOVE = "UPDATE oe_moc_entry SET proposed_at = $1 WHERE id = '" + ID.format(8) + "'"
DECIDE = "UPDATE oe_record_link SET status = $1 WHERE id = '" + ID.format(102) + "'"

EMPTY = [
    Case("no decisions", LINKS, check=lambda body: body == []),
    Case("nothing to join", thread("nothing"), check=lambda body: body["records"] == []),
]

CASES = [
    Case(
        "the decisions",
        LINKS,
        check=lambda body: (
            [row["id"] for row in body] == [ID.format(at) for at in (101, 102, 103, 104)]
            and body[0]["right_subject"] == "Re: Fwd: Delay of  slab"
            and body[3]["left_subject"] is None
            and body[3]["relation"] == "same_event"
        ),
    ),
    Case(
        "from one record",
        thread(f"change_order:{ID.format(2)}"),
        check=both(records(2, 1, 5, 13), counts(1, 0, 4), lambda body: body["seed_type"] == "change_order"),
    ),
    Case(
        "the same code, subject, party and day",
        thread(f"correspondence:{ID.format(1)}"),
        check=lambda body: (body["links"][0]["confidence"], len(body["links"][0]["reasons"])) == (1.0, 3),
    ),
    Case("a rejected link", thread(f"notice:{ID.format(3)}"), check=both(records(3), counts(0, 0, 0))),
    Case(
        "a day without an offset and one with it",
        thread(f"notice:{ID.format(3)}"),
        before=then((DECIDE, "confirmed")),
        check=both(records(3, 4), counts(1, 0, 1), lambda body: body["links"][0]["confidence"] == 0.6),
    ),
    Case("a link rejected on both sides", thread("notice"), before=then((DECIDE, "rejected")), check=records(3)),
    Case("by subject", thread("lonely"), check=both(records(9, 8, 10), counts(0, 0, 1))),
    Case("by a subject with a prefix", thread("re:lonely"), check=records(9, 8, 10)),
    Case(
        "nearly the same day",
        thread(f"moc:{ID.format(8)}"),
        before=then((MOVE, "2026-06-01T00:00:01")),
        check=both(records(9, 8), counts(0, 0, 1)),
    ),
    Case(
        "half a day later",
        thread(f"moc:{ID.format(8)}"),
        before=then((MOVE, "2026-06-01T12:00:00")),
        check=both(records(8), counts(0, 0, 0)),
    ),
    Case("undated", thread("order"), check=records(7, 6)),
    Case("a dotted capital", thread(f"variation_request:{ID.format(12)}"), check=records(12)),
    Case("no code at all", thread(f"variation_request:{ID.format(11)}"), check=records(11)),
    Case("an unknown record", thread(f"moc:{ID.format(77)}"), check=both(records(), counts(0, 0, 0))),
    Case("an unknown subject", thread("nothing"), check=records()),
    Case("an escaped subject", thread("other%20pump"), by="python", check=records(4)),
    Case("an escaped colon", thread(f"moc%3A{ID.format(4)}"), by="python", check=records(4)),
    Case("a day in another form", thread("lonely"), by="python", before=then((MOVE, "20260601"))),
    Case(
        "decisions of one moment",
        LINKS,
        by="python",
        before=then((MOVE, "2026-06-01"), ("UPDATE oe_record_link SET created_at = $1", START)),
    ),
    Case("for a stranger", LINKS, who="stranger", expect=404),
]
