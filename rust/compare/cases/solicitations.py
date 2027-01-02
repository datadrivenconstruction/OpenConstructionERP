"""Solicitations. A record filed under a project is refused before the permission is looked at."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

(
    EVENT,
    REQUIREMENT,
    ESTIMATE_LINE,
    ESTIMATE,
    FACILITY,
    LINE,
    AWARD,
    DOCUMENT,
    BOND,
    OFFER,
    PROGRAM,
    PURSUIT,
) = TABLES = [
    "oe_solicitation_event",
    "oe_solicitation_requirement",
    "oe_solicitation_estimate_line",
    "oe_solicitation_estimate",
    "oe_guarantees_facility",
    "oe_solicitation_offer_line",
    "oe_solicitation_award",
    "oe_solicitation_document",
    "oe_pursuit_bond",
    "oe_solicitation_offer",
    "oe_surety_program",
    "oe_solicitation",
]
ROOT = "/api/v1/solicitations/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800a-0000000000{:02}"
LOOSE, SHARED, FOREIGN, ORPHAN = (ID.format(i) for i in range(4))
OFFER_LOOSE, OFFER_FOREIGN, BOND_LOOSE, BOND_FOREIGN, BOND_SHARED = (
    ID.format(i) for i in range(10, 15)
)
UNKNOWN = ID.format(99)
BONDS, PROGRAMS = ROOT + "bonds/", ROOT + "surety-programs/"
ESTIMATES, ESTIMATE_LINES = ROOT + "estimates/", ROOT + "estimate-lines/"
REQUIREMENTS = ROOT + "requirements/"
FACILITY_EUR = ID.format(30)
EST_CLOSED, EST_OPEN, EST_SHARED, EST_FOREIGN = (ID.format(i) for i in range(31, 35))
FULL, PRICED, BARE, LINE_CLOSED, LINE_SHARED, LINE_FOREIGN = (
    ID.format(i) for i in range(35, 41)
)
ITEM_LOOSE, ITEM_SHARED, ITEM_FOREIGN = (ID.format(i) for i in range(41, 44))


def lines(offer: str) -> str:
    return f"{ROOT}offers/{offer}/lines/"


async def base_rows(world: World) -> None:
    async def add(table: str, at: int, **values: Any) -> None:
        await world.add(
            table,
            created_at=START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        )

    async def pursuit(at: int, row_id: str, project: str | None, **values: Any) -> None:
        row = {
            "id": row_id,
            "title": f"pursuit {at}",
            "project_id": project,
            "sources": "[]",
            **values,
        }
        await add(PURSUIT, at, **row)

    await pursuit(
        1,
        LOOSE,
        None,
        title="Ausschreibung – Süd",
        reference="R-1",
        owner_name="Stadtwerke",
        country="DE",
        currency="EUR",
        bid_due_date=date(2026, 6, 1),
        bid_validity_until=date(2026, 9, 1),
        bond_required_pct=Decimal("5.5000"),
        bond_notice_days=14,
        opportunity_id=UNKNOWN,
        tender_id=UNKNOWN,
        sources=json.dumps([{"url": "x", "page": 2}]),
        notes="n\nn",
        assigned_to=world.people["ben"],
        estimating_approved_at=date(2026, 5, 2),
        estimating_approved_by=world.people["manager"],
        bid_decision="bid",
        bid_decided_at=date(2026, 5, 3),
    )
    await pursuit(2, SHARED, world.projects["shared"], status="lost", our_result="lost")
    await pursuit(3, FOREIGN, world.projects["foreign"])
    await pursuit(4, ORPHAN, UNKNOWN)

    for at, row_id, parent in (
        (1, OFFER_LOOSE, LOOSE),
        (2, ID.format(20), LOOSE),
        (3, OFFER_FOREIGN, FOREIGN),
    ):
        await add(
            OFFER, at, id=row_id, solicitation_id=parent, proponent_name=f"firm {at}"
        )
    await add(
        OFFER,
        4,
        solicitation_id=LOOSE,
        parent_offer_id=OFFER_LOOSE,
        proponent_name="Müller",
        is_ours=True,
        revision_label="B",
        currency="CHF",
        amount=Decimal("1234567.0500"),
        amount_status="known",
        published_rank=1,
        source_record_id=UNKNOWN,
        source_page=3,
    )
    for at, parent in ((1, LOOSE), (2, LOOSE), (3, FOREIGN)):
        await add(DOCUMENT, at, solicitation_id=parent, kind="bid_tab", title=f"d{at}")
        await add(AWARD, at, solicitation_id=parent, lot_code=f"LOT {4 - at}")
    await add(
        DOCUMENT,
        4,
        solicitation_id=LOOSE,
        offer_id=OFFER_LOOSE,
        kind="offer",
        published_on=date(2026, 5, 4),
    )
    await add(
        AWARD,
        5,
        solicitation_id=LOOSE,
        lot_code="",
        offer_id=OFFER_LOOSE,
        awardee_name="Zoë",
        amount=Decimal("0.0001"),
        currency="EUR",
        awarded_on=date(2026, 7, 1),
    )
    for at, parent in ((1, OFFER_LOOSE), (2, OFFER_LOOSE), (3, OFFER_FOREIGN)):
        await add(LINE, at, offer_id=parent, item_code=f"i{at}")
    await add(
        LINE,
        4,
        offer_id=OFFER_LOOSE,
        unit="m²",
        quantity=Decimal("3.5"),
        unit_price=Decimal("10"),
        amount=Decimal("35"),
        currency="EUR",
        price_kind="awarded",
        source_record_id=UNKNOWN,
        source_page=1,
        verification="verified",
    )

    async def bond(at: int, row_id: str, parent: str, **values: Any) -> None:
        row = {
            "id": row_id,
            "solicitation_id": parent,
            "reference": f"B-{at}",
            "currency": "EUR",
            "extensions": "[]",
            "awarded_guarantee_ids": "[]",
            **values,
        }
        await add(BOND, at, **row)

    past, later = date(2020, 1, 1), date(2099, 1, 1)
    await bond(
        1,
        BOND_LOOSE,
        LOOSE,
        bid_validity_until=past,
        next_followup_date=past,
        expiry_date=date(2019, 1, 1),
    )
    await bond(2, BOND_SHARED, SHARED, expiry_date=later, bid_validity_until=later)
    await bond(
        3,
        BOND_FOREIGN,
        FOREIGN,
        outcome="lost",
        release_status="released_confirmed",
        expiry_date=past,
    )
    await bond(
        4,
        ID.format(21),
        LOOSE,
        outcome="no_award",
        bid_amount=Decimal("100"),
        face_amount=Decimal("5.5"),
        premium=Decimal("0"),
        premium_covers_payment_performance=True,
        reserved_amount=Decimal("5.5000"),
        extensions=json.dumps([{"until": "2027-01-01"}]),
        awarded_guarantee_ids=json.dumps([UNKNOWN]),
        release_confirmed_on=past,
        last_owner_followup=past,
    )

    await add(PROGRAM, 1, surety_name="b surety", currency="EUR")
    await add(
        PROGRAM,
        2,
        surety_name="Ärgo",
        program_name="p",
        currency="USD",
        aggregate_limit=Decimal("1000000"),
        single_job_limit=Decimal("250000.5"),
        capacity_confirmed_on=past,
        facility_id=UNKNOWN,
    )
    await for_writes(world)
    await held_programme(world)


async def for_writes(world: World) -> None:
    await world.fill(FACILITY, id=FACILITY_EUR, currency="EUR")
    for at, row_id, parent, number, status in (
        (1, EST_CLOSED, LOOSE, 1, "approved"),
        (2, EST_OPEN, LOOSE, 2, "draft"),
        (3, EST_SHARED, SHARED, 1, "submitted"),
        (4, EST_FOREIGN, FOREIGN, 1, "draft"),
    ):
        await world.fill(
            ESTIMATE,
            id=row_id,
            solicitation_id=parent,
            revision_no=number,
            status=status,
            currency="EUR",
        )
    third, half = Decimal("0.3333"), Decimal("1.5")
    for row_id, parent, number, values in (
        (
            FULL,
            EST_OPEN,
            1,
            {"kind": "labor", "quantity": third, "unit_cost": half, "description": "d"},
        ),
        (PRICED, EST_OPEN, 2, {"kind": "material", "amount": Decimal("12.5")}),
        (BARE, EST_OPEN, 3, {"kind": "other", "quantity": half}),
        (LINE_CLOSED, EST_CLOSED, 1, {"kind": "labor", "amount": Decimal("1")}),
        (LINE_SHARED, EST_SHARED, 1, {"kind": "labor", "amount": Decimal("2")}),
        (LINE_FOREIGN, EST_FOREIGN, 1, {"kind": "labor", "amount": Decimal("3")}),
    ):
        await world.fill(
            ESTIMATE_LINE,
            id=row_id,
            estimate_id=parent,
            line_no=number,
            attachments="[]",
            **values,
        )
    for row_id, parent in (
        (ITEM_LOOSE, LOOSE),
        (ITEM_SHARED, SHARED),
        (ITEM_FOREIGN, FOREIGN),
    ):
        await world.fill(
            REQUIREMENT,
            id=row_id,
            solicitation_id=parent,
            title="Nachweis Ü",
            status="done",
        )


def write(
    method: str, name: str, path: str, body=None, expect: int = 200, leaves=None, **how
) -> Case:  # noqa: ANN001
    """One write. A refusal leaves nothing behind, whoever gives it."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(
        name, path, method=method, body=body, expect=expect, leaves=leaves, **how
    )


def program_writes() -> list[Case]:
    least = {"surety_name": "S", "currency": "eur"}
    every = {
        "surety_name": " Bürge ",
        "program_name": "p",
        "currency": "EUR",
        "aggregate_limit": "1000000.50",
        "single_job_limit": 250000,
        "capacity_confirmed_on": "2020-01-01",
        "facility_id": FACILITY_EUR,
        "notes": "n\nn",
    }
    made = {"INSERT " + PROGRAM: 1}

    def new(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
        return write(
            "POST",
            "new programme" + name,
            PROGRAMS,
            body,
            expect,
            made if expect == 201 else None,
            **how,
        )

    return [
        new("", least),
        new(": every field", every),
        new(": twice", least, again=409),
        new(": no sign-in", least, 401, who=None),
        new(": a viewer", least, 403, by="python", who="viewer"),
        new(": no name", {"currency": "EUR"}, 422, by="python"),
        new(": two letters", {**least, "currency": "EU"}, 422, by="python"),
        new(": a negative limit", {**least, "aggregate_limit": "-1"}, 422, by="python"),
        new(
            ": confirmed in the future",
            {**least, "capacity_confirmed_on": "2099-01-01"},
            422,
            by="python",
        ),
        new(": five places", {**least, "aggregate_limit": "1.00001"}, 422, by="python"),
        new(
            ": no such credit line", {**least, "facility_id": UNKNOWN}, 404, by="python"
        ),
        new(
            ": another currency than its line",
            {**every, "currency": "USD"},
            422,
            by="python",
        ),
    ]


def bond_writes() -> list[Case]:
    ask, confirm = "/request-release/", "/confirm-release/"
    loose, shared, foreign = (
        BONDS + row for row in (BOND_LOOSE, BOND_SHARED, BOND_FOREIGN)
    )
    moved = {"UPDATE " + BOND: 1}
    cases = [
        write("POST", "release asked", loose + ask, leaves=moved),
        write("POST", "release asked: twice", loose + ask, again=200),
        write("POST", "release asked: at once", loose + ask, together=2),
        write(
            "POST",
            "release asked: of a released bond",
            foreign + ask,
            leaves={},
            who="admin",
        ),
        write(
            "POST",
            "release confirmed",
            loose + confirm,
            {},
            leaves=moved,
            who="manager",
        ),
        write(
            "POST",
            "release confirmed: on a day",
            loose + confirm,
            {"on": "2026-02-01"},
            who="manager",
        ),
        write(
            "POST",
            "release confirmed: twice",
            loose + confirm,
            {},
            who="manager",
            again=200,
        ),
        write(
            "POST",
            "release confirmed: at once",
            loose + confirm,
            {},
            who="manager",
            together=2,
        ),
        write(
            "POST",
            "release confirmed: already",
            foreign + confirm,
            {},
            leaves={},
            who="admin",
        ),
        write(
            "POST",
            "release confirmed: in the future",
            loose + confirm,
            {"on": "2099-01-01"},
            422,
            by="python",
            who="manager",
        ),
        write(
            "POST",
            "release confirmed: an editor",
            loose + confirm,
            {},
            403,
            by="python",
        ),
    ]
    for tail, body in ((ask, None), (confirm, {})):
        name = "release " + tail.strip("/")
        cases += [
            write("POST", name + ": no sign-in", loose + tail, body, 401, who=None),
            write(
                "POST",
                name + ": a viewer",
                loose + tail,
                body,
                403,
                by="python",
                who="viewer",
            ),
            write("POST", name + ": outside", shared + tail, body, 404, who="stranger"),
            write(
                "POST",
                name + ": somebody else's",
                foreign + tail,
                body,
                404,
                who="manager",
            ),
            write(
                "POST",
                name + ": unknown",
                BONDS + UNKNOWN + tail,
                body,
                404,
                by="python",
                who="manager",
            ),
        ]
    return cases


def new_bond_writes() -> list[Case]:
    least = {"solicitation_id": LOOSE, "reference": "B-9", "currency": "eur"}
    every = least | {
        "issuer": "Bank",
        "obligee": "Stadt",
        "currency": "EUR",
        "bid_amount": "100000.5",
        "face_amount": "5000",
        "premium": "12.25",
        "premium_covers_payment_performance": True,
        "reserved_amount": "0",
        "bid_validity_until": "2026-01-01",
        "expiry_date": "2025-12-01",
        "notes": "Ü",
    }
    made = {"INSERT " + BOND: 1}

    def new(name: str, body: dict, expect: int = 201, **how: Any) -> Case:
        return write("POST", "new bond" + name, BONDS, body, expect, **how)

    return [
        new("", every, leaves=made),
        new(": least, the validity of the pursuit", least, leaves=made),
        new(
            ": face from the share of the bid",
            least | {"bid_amount": "1000.10"},
            leaves=made,
        ),
        new(": twice the same reference", least, again=409, leaves=made),
        new(": at once", least, together=2, statuses=(201, 409), leaves=made),
        new(": under a programme", least | {"program_id": UNKNOWN}, 404, by="python"),
        new(": no reference", least | {"reference": ""}, 422, by="python"),
        new(
            ": an amount with five places",
            least | {"face_amount": "1.00001"},
            422,
            by="python",
        ),
        new(": a negative amount", least | {"bid_amount": "-1"}, 422, by="python"),
        new(
            ": unknown pursuit", least | {"solicitation_id": UNKNOWN}, 404, by="python"
        ),
        new(
            ": a foreign pursuit",
            least | {"solicitation_id": FOREIGN},
            404,
            who="stranger",
        ),
        new(": a viewer", least, 403, by="python", who="viewer"),
        new(": no sign-in", least, 401, who=None),
    ]


def record_writes() -> list[Case]:
    """Documents and checklist items."""
    loose, shared, foreign = (
        under("documents", row) for row in (LOOSE, SHARED, FOREIGN)
    )
    least = {"kind": "bid_tab"}
    every = {
        "offer_id": OFFER_LOOSE,
        "kind": "offer",
        "title": "Angebot ß",
        "file_ref": "f",
        "published_on": "2026-05-04",
        "notes": "n",
    }
    made = {"INSERT " + DOCUMENT: 1}
    dropped = {"DELETE " + REQUIREMENT: 1, "INSERT " + EVENT: 1}
    item = REQUIREMENTS + ITEM_LOOSE + "/"

    def document(name: str, path: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
        leaves = how.pop("leaves", made if expect == 201 else None)
        return write("POST", "new document" + name, path, body, expect, leaves, **how)

    def drop(name: str, row: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
        how.setdefault("who", "manager")
        leaves = dropped if expect == 204 else None
        return write(
            "DELETE",
            "drop item" + name,
            REQUIREMENTS + row + "/",
            None,
            expect,
            leaves,
            **how,
        )

    return [
        document("", loose, least),
        document(": every field", loose, every),
        document(": twice", loose, least, again=201, leaves={"INSERT " + DOCUMENT: 2}),
        document(
            ": at once",
            loose,
            least,
            together=2,
            statuses=(201,),
            leaves={"INSERT " + DOCUMENT: 2},
        ),
        document(": no kind", loose, {}, 422, by="python"),
        document(
            ": an offer of another pursuit",
            loose,
            {**least, "offer_id": OFFER_FOREIGN},
            404,
            by="python",
        ),
        document(": a viewer", loose, least, 403, by="python", who="viewer"),
        document(": outside", shared, least, 404, who="stranger"),
        document(": somebody else's", foreign, least, 404),
        document(": unknown", under("documents", UNKNOWN), least, 404, by="python"),
        drop("", ITEM_LOOSE),
        drop(": of a project", ITEM_SHARED),
        write("DELETE", "drop item: twice", item, expect=204, who="manager", again=404),
        drop(": an editor", ITEM_LOOSE, 403, by="python", who="ann"),
        drop(": outside", ITEM_SHARED, 404, who="stranger"),
        drop(": somebody else's", ITEM_FOREIGN, 404),
        drop(": unknown", UNKNOWN, 404, by="python"),
    ]


def estimate_writes() -> list[Case]:
    loose, shared, foreign = (
        under("estimates", row) for row in (LOOSE, SHARED, FOREIGN)
    )
    one, closed = ESTIMATES + EST_OPEN + "/", ESTIMATES + EST_CLOSED + "/"
    changed = {"UPDATE " + ESTIMATE: 1}

    def change(
        name: str, path: str, body: dict, expect: int = 200, leaves=None, **how
    ) -> Case:  # noqa: ANN001, ANN003
        return write(
            "PATCH", "change estimate" + name, path, body, expect, leaves, **how
        )

    def new(name: str, path: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
        return write("POST", "new estimate" + name, path, body, expect, **how)

    return [
        new(": copied", loose, {}),
        new(
            ": every field",
            loose,
            {"method": "top_down", "currency": "jpy", "assumptions": "a", "notes": "n"},
        ),
        new(": empty", loose, {"copy_previous": False}),
        new(": no method such", loose, {"method": "guess"}, 422, by="python"),
        new(": before the go-ahead", shared, {}, 409, by="python"),
        new(": a viewer", loose, {}, 403, by="python", who="viewer"),
        new(": outside", shared, {}, 404, who="stranger"),
        new(": somebody else's", foreign, {}, 404),
        new(": unknown", under("estimates", UNKNOWN), {}, 404, by="python"),
        change("", one, {"method": "bottom_up", "notes": "n"}, leaves=changed),
        change(": nothing new", one, {}, leaves={}),
        change(": nulls", one, {"method": None, "notes": None}, leaves={}),
        change(
            ": of a project",
            ESTIMATES + EST_SHARED + "/",
            {"assumptions": "a"},
            leaves=changed,
        ),
        change(": twice", one, {"notes": "n"}, again=200),
        change(": at once", one, {"notes": "n"}, together=2),
        change(": closed", closed, {"notes": "n"}, 409, by="python"),
        change(": a viewer", one, {"notes": "n"}, 403, by="python", who="viewer"),
        change(
            ": outside",
            ESTIMATES + EST_SHARED + "/",
            {"notes": "n"},
            404,
            who="stranger",
        ),
        change(": somebody else's", ESTIMATES + EST_FOREIGN + "/", {"notes": "n"}, 404),
        change(
            ": unknown", ESTIMATES + UNKNOWN + "/", {"notes": "n"}, 404, by="python"
        ),
    ]


def line_writes() -> list[Case]:
    full = ESTIMATE_LINES + FULL + "/"
    changed = {"UPDATE " + ESTIMATE_LINE: 1}
    every = {
        "kind": "equipment",
        "description": "Kran Ö",
        "unit": "h",
        "quantity": "3",
        "unit_cost": "12.3450",
        "amount": 40,
        "assumptions": "a",
        "attachments": [{"name": "a", "size": 3}],
        "wbs_code": "1.2",
        "schedule_ref": "s",
        "baseline_ref": "b",
    }

    def change(
        name: str, path: str, body: dict, expect: int = 200, leaves=None, **how
    ) -> Case:  # noqa: ANN001, ANN003
        return write("PATCH", "change line" + name, path, body, expect, leaves, **how)

    def drop(name: str, row: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
        how.setdefault("who", "manager")
        leaves = {"DELETE " + ESTIMATE_LINE: 1} if expect == 204 else None
        return write(
            "DELETE",
            "drop line" + name,
            ESTIMATE_LINES + row + "/",
            None,
            expect,
            leaves,
            **how,
        )

    return [
        change("", full, every, leaves=changed),
        change(
            ": the same numbers",
            full,
            {"quantity": "0.33330", "unit_cost": 1.5},
            leaves={},
        ),
        change(
            ": numbers emptied",
            full,
            {"quantity": None, "unit_cost": None},
            leaves=changed,
        ),
        change(": null text", full, {"description": None, "kind": None}, leaves={}),
        change(": twice", full, every, again=200),
        change(": at once", full, every, together=2),
        change(": no kind such", full, {"kind": "x"}, 422, by="python"),
        change(": negative", full, {"amount": -1}, 422, by="python"),
        change(": five places", full, {"quantity": "1.00001"}, 422, by="python"),
        change(
            ": closed",
            ESTIMATE_LINES + LINE_CLOSED + "/",
            {"unit": "m"},
            409,
            by="python",
        ),
        change(": a viewer", full, {"unit": "m"}, 403, by="python", who="viewer"),
        change(
            ": outside",
            ESTIMATE_LINES + LINE_SHARED + "/",
            {"unit": "m"},
            404,
            who="stranger",
        ),
        change(
            ": somebody else's", ESTIMATE_LINES + LINE_FOREIGN + "/", {"unit": "m"}, 404
        ),
        change(
            ": unknown", ESTIMATE_LINES + UNKNOWN + "/", {"unit": "m"}, 404, by="python"
        ),
        drop("", FULL),
        drop(": of a project", LINE_SHARED),
        write("DELETE", "drop line: twice", full, expect=204, who="manager", again=404),
        drop(": closed", LINE_CLOSED, 409, by="python"),
        drop(": an editor", FULL, 403, by="python", who="ann"),
        drop(": outside", LINE_SHARED, 404, who="stranger"),
        drop(": somebody else's", LINE_FOREIGN, 404),
        drop(": unknown", UNKNOWN, 404, by="python"),
    ]


BODY = {
    "POST " + PROGRAMS: {"surety_name": "S", "currency": "EUR"},
    "POST " + BONDS + "{bond_id}/confirm-release/": {},
    "POST " + ROOT + "{solicitation_id}/documents/": {"kind": "bid_tab"},
    "POST " + ROOT + "{solicitation_id}/estimates/": {},
    "PATCH " + ESTIMATES + "{estimate_id}/": {"notes": "n"},
    "PATCH " + ESTIMATE_LINES + "{line_id}/": {"unit": "m"},
}


def total(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted


def flags(*wanted: str):  # noqa: ANN201
    return lambda body: body["review_flags"] == list(wanted)


def filed(
    what: str, loose: str, foreign: str, unknown: str, missing: int
) -> list[Case]:
    """The order of the two checks. `missing` is what an unknown record answers."""
    return [
        Case(f"{what}, filed under no project", loose),
        Case(f"{what}, German", loose, headers={"Accept-Language": "de"}),
        Case(f"{what}, no sign-in", loose, who=None, expect=401),
        Case(f"{what}, no permission, no project", loose, who="nobody", expect=403),
        Case(f"{what}, foreign", foreign, who="stranger", expect=404),
        Case(
            f"{what}, foreign, no permission either", foreign, who="nobody", expect=404
        ),
        Case(f"{what}, foreign, administrator", foreign, who="admin"),
        Case(
            f"{what}, unknown",
            unknown,
            expect=missing,
            by="rust" if missing == 200 else "python",
        ),
        Case(f"{what}, unknown, no permission", unknown, who="nobody", expect=403),
    ]


def pages(what: str, path: str, count: int, most: int) -> list[Case]:
    return [
        Case(f"{what}, all", path, check=total(count)),
        Case(
            f"{what}, one by one",
            path + "?limit=1&offset=1",
            check=lambda body: len(body["items"]) == 1,
        ),
        Case(f"{what}, the largest page", path + f"?limit={most}"),
        Case(
            f"{what}, a page after the end",
            path + "?offset=1000000",
            check=lambda body: body["items"] == [],
        ),
        *(
            Case(f"{what} with {query}", f"{path}?{query}", expect=422, by="python")
            for query in ("limit=0", f"limit={most + 1}", "offset=-1", "limit=x")
        ),
    ]


def under(what: str, path: str) -> str:
    return ROOT + path + "/" + what + "/"


EMPTY = [
    Case("no pursuits", ROOT, check=total(0)),
    Case("no bonds", BONDS, check=total(0)),
    Case("no programmes", PROGRAMS, check=total(0)),
]
CASES = [
    *filed(
        "pursuit", ROOT + LOOSE + "/", ROOT + FOREIGN + "/", ROOT + UNKNOWN + "/", 404
    ),
    *(
        case
        for what, count in (("offers", 3), ("documents", 3), ("awards", 3))
        for case in (
            *filed(
                what,
                under(what, LOOSE),
                under(what, FOREIGN),
                under(what, UNKNOWN),
                200,
            ),
            *pages(what, under(what, LOOSE), count, 2000),
        )
    ),
    *filed("lines", lines(OFFER_LOOSE), lines(OFFER_FOREIGN), lines(UNKNOWN), 200),
    *pages("lines", lines(OFFER_LOOSE), 3, 5000),
    *(
        Case(
            f"the premium of a bond {name}",
            f"{BONDS}{bond_id}/estimating-cost/",
            who=who,
        )
        for name, bond_id, who in (
            ("with none", BOND_LOOSE, "ann"),
            ("that covers more", BOND_SHARED, "ann"),
            ("of an own pursuit", BOND_FOREIGN, "admin"),
        )
    ),
    *filed(
        "bond estimating cost",
        BONDS + BOND_LOOSE + "/estimating-cost/",
        BONDS + BOND_FOREIGN + "/estimating-cost/",
        BONDS + UNKNOWN + "/estimating-cost/",
        404,
    ),
    *filed(
        "bond",
        BONDS + BOND_LOOSE + "/",
        BONDS + BOND_FOREIGN + "/",
        BONDS + UNKNOWN + "/",
        404,
    ),
    Case("pursuit of a shared project", ROOT + SHARED + "/"),
    Case("pursuit of a project that is gone", ROOT + ORPHAN + "/", who="stranger"),
    Case(
        "documents of a proponent",
        under("documents", LOOSE) + f"?offer_id={OFFER_LOOSE}",
        check=total(1),
    ),
    Case(
        "documents of no proponent",
        under("documents", LOOSE) + "?offer_id=x",
        expect=422,
        by="python",
    ),
    Case("pursuits, a member", ROOT, check=total(3)),
    Case("pursuits, a stranger", ROOT, who="stranger"),
    Case("pursuits, a clerk", ROOT, who="clerk"),
    Case("pursuits, administrator", ROOT, who="admin", check=total(4)),
    Case("pursuits, no permission", ROOT, who="nobody", expect=403),
    Case("pursuits by status", ROOT + "?status=lost", check=total(1)),
    Case("pursuits by an empty status", ROOT + "?status=", check=total(3)),
    Case(
        "pursuits by a long status",
        ROOT + "?status=" + "x" * 21,
        expect=422,
        by="python",
    ),
    *pages("pursuits", ROOT, 3, 1000),
    Case("bonds, a member", BONDS, check=total(3)),
    Case("bonds, a stranger", BONDS, who="stranger"),
    Case("bonds, administrator", BONDS, who="admin", check=total(4)),
    Case("bonds, no permission", BONDS, who="nobody", expect=403),
    Case("bonds of a pursuit", BONDS + f"?solicitation_id={LOOSE}", check=total(2)),
    Case(
        "bonds of a foreign pursuit",
        BONDS + f"?solicitation_id={FOREIGN}",
        check=total(0),
    ),
    Case("bonds of no pursuit", BONDS + "?solicitation_id=x", expect=422, by="python"),
    *pages("bonds", BONDS, 3, 1000),
    Case(
        "a bond overdue",
        BONDS + BOND_LOOSE + "/",
        check=flags(
            "decision_overdue",
            "followup_overdue",
            "expired_not_released",
            "expiry_before_validity",
        ),
    ),
    Case(
        "a bond of a lost pursuit",
        BONDS + BOND_SHARED + "/",
        check=flags("release_review"),
    ),
    Case("a released bond", BONDS + BOND_FOREIGN + "/", who="admin", check=flags()),
    Case("programmes, by name", PROGRAMS, check=total(3)),
    Case("programmes, German", PROGRAMS, headers={"Accept-Language": "de"}),
    Case("programmes, no permission", PROGRAMS, who="nobody", expect=403),
    *pages("programmes", PROGRAMS, 2, 1000),
    *program_writes(),
    *bond_writes(),
    *new_bond_writes(),
    *record_writes(),
    *estimate_writes(),
    *line_writes(),
]
LARGE: list[str] = []

ITEM_TABLE, EVENT = "oe_solicitation_requirement", "oe_solicitation_event"
TABLES.extend([ITEM_TABLE, EVENT])
ITEM = ROOT + "requirements/{item_open}/"
APPROVE = f"{ROOT}{LOOSE}/approve-estimating/"
DECIDE = f"{ROOT}{LOOSE}/bid-decision/"
NEW_ITEM = f"{ROOT}{LOOSE}/requirements/"
EXTEND = f"{ROOT}bonds/{BOND_LOOSE}/extend/"
ADDED = {f"INSERT {ITEM_TABLE}": 1, f"INSERT {EVENT}": 1}
MADE = {f"INSERT {PURSUIT}": 1}
TOUCHED = {f"UPDATE {PURSUIT}": 1}


async def items(world: World) -> None:
    """Checklist items to change: open with a past deadline, checked on a file, and one filed away."""
    for name, parent, values in (
        (
            "open",
            LOOSE,
            {"due_at": START, "mandatory": True, "status": "open", "file_ref": ""},
        ),
        (
            "checked",
            LOOSE,
            {"status": "checked", "file_ref": "a.pdf", "mandatory": False},
        ),
        ("foreign", FOREIGN, {"status": "open", "file_ref": "", "mandatory": True}),
    ):
        world.objects[f"item_{name}"] = await world.add(
            ITEM_TABLE,
            solicitation_id=parent,
            title=f"Item {name}",
            kind="form",
            due_timezone="UTC",
            responsible="",
            reason="",
            created_at=START,
            **values,
        )


async def seed(world: World) -> None:
    await base_rows(world)
    await items(world)


def write(
    method: str,
    name: str,
    path: str,
    body: object = None,
    expect: int = 200,
    **how: Any,
) -> Case:
    how = {"who": "manager", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


async def not_approved(world: World) -> None:
    await world.db.execute(
        f"UPDATE {PURSUIT} SET estimating_approved_at = NULL, estimating_approved_by = NULL WHERE id = $1",
        LOOSE,
    )


def refused(
    method: str, name: str, path: str, body: object, expect: int, **how: Any
) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


CASES += [
    write(
        "POST",
        "new pursuit",
        ROOT,
        {"title": "Neu", "currency": "eur", "country": "de"},
        201,
        leaves=MADE,
    ),
    write(
        "POST",
        "new pursuit with a bond share",
        ROOT,
        {
            "title": "N",
            "bond_required_pct": "5.5",
            "sources": [{"url": "ü"}],
            "bid_due_date": "2027-01-01",
        },
        201,
        leaves=MADE,
    ),
    write(
        "POST",
        "new pursuits at once",
        ROOT,
        {"title": "N"},
        201,
        together=3,
        leaves={f"INSERT {PURSUIT}": 3},
    ),
    refused("POST", "a pursuit without a title", ROOT, {"title": ""}, 422),
    refused(
        "POST",
        "a share with five places",
        ROOT,
        {"title": "N", "bond_required_pct": "5.00001"},
        422,
    ),
    refused(
        "POST", "a currency that is none", ROOT, {"title": "N", "currency": "E1"}, 422
    ),
    refused(
        "POST",
        "validity before the due date",
        ROOT,
        {
            "title": "N",
            "bid_due_date": "2027-02-01",
            "bid_validity_until": "2027-01-01",
        },
        422,
    ),
    refused("POST", "new pursuit as viewer", ROOT, {"title": "N"}, 403, who="viewer"),
    write("POST", "approve what is approved", APPROVE, leaves=TOUCHED),
    write(
        "POST",
        "approve the estimate work",
        APPROVE,
        before=not_approved,
        leaves={f"INSERT {EVENT}": 1} | TOUCHED,
    ),
    write(
        "POST",
        "approve twice",
        APPROVE,
        before=not_approved,
        again=200,
        leaves={f"INSERT {EVENT}": 1} | TOUCHED,
    ),
    write(
        "POST",
        "approve at once",
        APPROVE,
        before=not_approved,
        together=3,
        leaves={f"INSERT {EVENT}": 1} | TOUCHED,
    ),
    refused("POST", "approve as viewer", APPROVE, None, 403, who="viewer"),
    refused(
        "POST",
        "approve a foreign pursuit",
        f"{ROOT}{FOREIGN}/approve-estimating/",
        None,
        404,
        who="stranger",
        by="rust",
    ),
    refused(
        "POST", "approve no pursuit", f"{ROOT}{UNKNOWN}/approve-estimating/", None, 404
    ),
    write(
        "PUT",
        "decide not to bid",
        DECIDE,
        {"decision": "no_bid", "reason": "full"},
        leaves={f"INSERT {EVENT}": 2} | TOUCHED,
    ),
    write("PUT", "the decision as it is", DECIDE, {"decision": "bid"}),
    refused("PUT", "a change without a reason", DECIDE, {"decision": "pending"}, 422),
    refused("PUT", "no bid without a reason", DECIDE, {"decision": "no_bid"}, 422),
    refused(
        "PUT",
        "a decision after the result",
        f"{ROOT}{SHARED}/bid-decision/",
        {"decision": "bid"},
        409,
    ),
    refused("PUT", "decide as viewer", DECIDE, {"decision": "bid"}, 403, who="viewer"),
    write(
        "POST",
        "new item",
        NEW_ITEM,
        {"title": " Bürgschaft ", "due_at": "2027-01-01T10:00:00Z"},
        201,
        leaves=ADDED,
    ),
    write(
        "POST",
        "new item twice",
        NEW_ITEM,
        {"title": "x"},
        201,
        again=201,
        leaves={f"INSERT {ITEM_TABLE}": 2, f"INSERT {EVENT}": 2},
    ),
    refused("POST", "an item without a title", NEW_ITEM, {"title": "  "}, 422),
    refused("POST", "new item as viewer", NEW_ITEM, {"title": "x"}, 403, who="viewer"),
    refused(
        "POST",
        "new item of no pursuit",
        f"{ROOT}{UNKNOWN}/requirements/",
        {"title": "x"},
        404,
    ),
    write(
        "PATCH",
        "check an item",
        ITEM,
        {"status": "checked"},
        leaves={f"UPDATE {ITEM_TABLE}": 1, f"INSERT {EVENT}": 1},
    ),
    write(
        "PATCH",
        "move the deadline",
        ITEM,
        {"due_at": "2027-03-01T00:00:00.5Z", "mandatory": False},
        leaves={f"UPDATE {ITEM_TABLE}": 1, f"INSERT {EVENT}": 2},
    ),
    write(
        "PATCH",
        "another file for a checked item",
        ROOT + "requirements/{item_checked}/",
        {"file_ref": "b.pdf"},
        leaves={f"UPDATE {ITEM_TABLE}": 1, f"INSERT {EVENT}": 1},
    ),
    write(
        "PATCH",
        "another file, the status of a checked item repeated",
        ROOT + "requirements/{item_checked}/",
        {"status": "checked", "file_ref": "c.pdf"},
        leaves={f"UPDATE {ITEM_TABLE}": 1, f"INSERT {EVENT}": 1},
    ),
    write("PATCH", "change nothing", ITEM, {"title": "Item open", "responsible": None}),
    refused(
        "PATCH",
        "not applicable without a reason",
        ITEM,
        {"status": "not_applicable"},
        422,
    ),
    refused(
        "PATCH",
        "change an item as viewer",
        ITEM,
        {"status": "ready"},
        403,
        who="viewer",
    ),
    refused(
        "PATCH",
        "change a foreign item",
        ROOT + "requirements/{item_foreign}/",
        {"status": "ready"},
        404,
        who="stranger",
        by="rust",
    ),
    refused(
        "PATCH",
        "change no item",
        f"{ROOT}requirements/{UNKNOWN}/",
        {"status": "ready"},
        404,
    ),
    write(
        "POST",
        "extend a bond",
        EXTEND,
        {"expiry_date": "2100-01-01", "bid_validity_until": "2099-01-01"},
        leaves={f"UPDATE {BOND}": 1},
    ),
    refused("POST", "extend no further", EXTEND, {"expiry_date": "2019-01-01"}, 422),
    refused(
        "POST",
        "extend a released bond",
        f"{ROOT}bonds/{BOND_FOREIGN}/extend/",
        {"expiry_date": "2100-01-01"},
        409,
        who="admin",
    ),
    refused(
        "POST",
        "extend as viewer",
        EXTEND,
        {"expiry_date": "2100-01-01"},
        403,
        who="viewer",
    ),
    refused(
        "POST",
        "extend no bond",
        f"{ROOT}bonds/{UNKNOWN}/extend/",
        {"expiry_date": "2100-01-01"},
        404,
    ),
]

# ── Reads that work something out ────────────────────────────────────────────

_BENCH = ROOT + "rate-benchmarks/?currency=eur&unit=m2"
CASES += [
    Case("estimate with its lines", ESTIMATES + EST_OPEN + "/"),
    Case("estimate without lines", ESTIMATES + EST_FOREIGN + "/", who="admin"),
    Case(
        "estimate of somebody else's",
        ESTIMATES + EST_FOREIGN + "/",
        who="stranger",
        expect=404,
    ),
    Case("no estimate", ESTIMATES + UNKNOWN + "/", expect=404, by="python"),
    Case(
        "estimates of a pursuit",
        f"{ROOT}{LOOSE}/estimates/",
        check=lambda body: body["total"] == 2,
    ),
    Case("estimates, the second page", f"{ROOT}{LOOSE}/estimates/?limit=1&offset=1"),
    Case(
        "benchmarks of nothing",
        _BENCH + "&description=nothing",
        check=lambda body: body["total"] == 0,
    ),
    Case(
        "benchmarks folded by other rules",
        _BENCH + "&description=Stra%C3%9Fe",
        by="python",
    ),
    Case("benchmarks without a text", _BENCH, expect=422, by="python"),
    Case("checklist", f"{ROOT}{LOOSE}/requirements/"),
    Case("checklist, one item a page", f"{ROOT}{LOOSE}/requirements/?limit=1&offset=1"),
    Case("history", f"{ROOT}{LOOSE}/history/"),
    Case("history of a shared pursuit", f"{ROOT}{SHARED}/history/"),
    Case("results", f"{ROOT}{LOOSE}/results/"),
    Case("results of a foreign pursuit", f"{ROOT}{FOREIGN}/results/", who="admin"),
    Case("findings", f"{ROOT}{LOOSE}/validation/"),
    Case("findings of a shared pursuit", f"{ROOT}{SHARED}/validation/"),
    Case(
        "findings of no pursuit",
        f"{ROOT}{UNKNOWN}/validation/",
        expect=404,
        by="python",
    ),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "new pursuit with a bond share", "sources"),
]


AWARD_GIVEN, AWARD_TAKEN = ID.format(80), ID.format(81)
GUARANTEE = "oe_guarantees_guarantee"
GONE = ID.format(82)


async def arrive(world: World) -> None:
    """Guarantees an award can be linked to: one we gave and one we hold."""
    for row_id, direction in ((AWARD_GIVEN, "given"), (AWARD_TAKEN, "received")):
        await world.fill(
            GUARANTEE,
            id=row_id,
            direction=direction,
            reference=direction,
            project_id=world.projects["shared"],
        )
    await world.fill("oe_solicitation_award", id=GONE, solicitation_id=SHARED)


async def leave(world: World) -> None:
    for row_id in (AWARD_GIVEN, AWARD_TAKEN):
        await world.db.execute(f"DELETE FROM {GUARANTEE} WHERE id = $1", row_id)
    await world.db.execute("DELETE FROM oe_solicitation_award WHERE id = $1", GONE)


CASES += [
    write(
        "POST",
        "award linked: a guarantee that is not there",
        BONDS + BOND_SHARED + "/link-award/",
        {"guarantee_ids": [UNKNOWN]},
        404,
        by="python",
    ),
    write(
        "POST",
        "award linked: no guarantee",
        BONDS + BOND_SHARED + "/link-award/",
        {"guarantee_ids": []},
        422,
        by="python",
    ),
    write(
        "POST",
        "award linked: an unknown bond",
        BONDS + UNKNOWN + "/link-award/",
        {"guarantee_ids": [UNKNOWN]},
        404,
        by="python",
    ),
    write(
        "DELETE",
        "award removed: none there",
        ROOT + SHARED + "/awards/" + UNKNOWN + "/",
        None,
        404,
        by="python",
    ),
    write(
        "POST",
        "award linked: a given guarantee",
        BONDS + BOND_SHARED + "/link-award/",
        {"guarantee_ids": [AWARD_GIVEN]},
        leaves={"UPDATE oe_pursuit_bond": 1, "UPDATE oe_solicitation": 1},
    ),
    write(
        "POST",
        "award linked: twice",
        BONDS + BOND_SHARED + "/link-award/",
        {"guarantee_ids": [AWARD_GIVEN]},
        leaves={"UPDATE oe_pursuit_bond": 1, "UPDATE oe_solicitation": 1},
        again=200,
    ),
    write(
        "POST",
        "award linked: a guarantee received",
        BONDS + BOND_SHARED + "/link-award/",
        {"guarantee_ids": [AWARD_TAKEN]},
        422,
        by="python",
    ),
    write(
        "DELETE",
        "award removed",
        ROOT + SHARED + "/awards/" + GONE + "/",
        None,
        204,
        leaves={"DELETE oe_solicitation_award": 1},
        again=404,
    ),
    write(
        "DELETE",
        "award removed: of another pursuit",
        ROOT + LOOSE + "/awards/" + GONE + "/",
        None,
        404,
        by="python",
    ),
]


# ── Changing a pursuit, its offers, awards, estimates, programmes and bonds ──────────────

PROGRAM_HELD = ID.format(2)
PROGRAMME = "7c2e0000-0000-4000-800a-000000000061"
CHANGE = f"{ROOT}{LOOSE}/"
OURS = f"{ROOT}{LOOSE}/our-result/"
OURS_SHARED = f"{ROOT}{SHARED}/our-result/"
OFFERS_OF = f"{ROOT}{LOOSE}/offers/"
OFFERS_BARE = f"{ROOT}{SHARED}/offers/"
AWARDS_OF = f"{ROOT}{LOOSE}/awards/"
AWARDS_BARE = f"{ROOT}{SHARED}/awards/"
OFFER_AT = f"{ROOT}offers/{OFFER_LOOSE}/"
PRICES = lines(OFFER_LOOSE)
APPROVE_EST = f"{ESTIMATES}{EST_OPEN}/approve/"
ADD_LINES = f"{ESTIMATES}{EST_OPEN}/lines/"
BOND_AT = f"{BONDS}{BOND_LOOSE}/"


def sent(
    method: str,
    name: str,
    path: str,
    body: object,
    expect: int = 200,
    leaves=None,
    **how: Any,
) -> Case:  # noqa: ANN001
    """One write; what is refused leaves nothing behind."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(
        name, path, method=method, body=body, expect=expect, leaves=leaves, **how
    )


async def held_programme(world: World) -> None:
    if await world.db.fetchval(f"SELECT 1 FROM {PROGRAM} WHERE id = $1", PROGRAMME):
        return
    await world.fill(
        PROGRAM,
        id=PROGRAMME,
        surety_name="held",
        currency="EUR",
        aggregate_limit=Decimal("500"),
    )


def pursuit_changes() -> list[Case]:
    changed = {f"UPDATE {PURSUIT}": 1}
    logged = changed | {f"INSERT {EVENT}": 1}
    every = {
        "title": "Neu ß",
        "reference": "R-2",
        "owner_name": "O",
        "country": "at",
        "currency": "chf",
        "bid_due_date": "2026-07-01",
        "bid_validity_until": None,
        "bond_required_pct": "7.50",
        "bond_notice_days": 30,
        "opportunity_id": None,
        "tender_id": None,
        "assigned_to": None,
        "sources": [{"url": "y", "page": 3}],
        "notes": "",
    }

    def change(
        name: str, body: dict, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        return sent(
            "PATCH", "change pursuit" + name, CHANGE, body, expect, leaves, **how
        )

    def result(
        name: str, path: str, body: dict, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        return sent("PUT", "our result" + name, path, body, expect, leaves, **how)

    return [
        change("", every, leaves=changed),
        change(
            ": the status, with its history", {"status": "submitted"}, leaves=logged
        ),
        change(
            ": what it holds already",
            {"title": None, "bond_required_pct": "5.5", "currency": "EUR"},
            leaves={},
        ),
        change(
            ": validity before the due date",
            {"bid_validity_until": "2026-01-01"},
            422,
            by="python",
        ),
        change(": no such status", {"status": "x"}, 422, by="python"),
        change(": two letters of a currency", {"currency": "EU"}, 422, by="python"),
        change(": a viewer", {"notes": "v"}, 403, by="python", who="viewer"),
        sent(
            "PATCH",
            "change pursuit: unknown",
            ROOT + UNKNOWN + "/",
            {"notes": "v"},
            404,
            by="python",
        ),
        result(
            ": of one that had a result",
            OURS_SHARED,
            {"our_result": "won", "our_result_reason": "r"},
            leaves=None,
        ),
        result(": withdrawn again", OURS_SHARED, {"our_result": "not_submitted"}),
        result(": the same", OURS_SHARED, {"our_result": "lost"}, leaves={}),
        result(
            ": we did not submit", OURS, {"our_result": "not_submitted"}, leaves=logged
        ),
        result(
            ": decided with our price",
            OURS,
            {"our_result": "won"},
            by="python",
            leaves=None,
        ),
        result(": no such result", OURS, {"our_result": "x"}, 422, by="python"),
        result(
            ": a viewer", OURS, {"our_result": "won"}, 403, by="python", who="viewer"
        ),
    ]


def offer_changes() -> list[Case]:
    made = {f"INSERT {OFFER}": 1}
    changed = {f"UPDATE {OFFER}": 1}
    every = {
        "proponent_name": "Bau AG",
        "is_ours": False,
        "parent_offer_id": OFFER_LOOSE,
        "revision_label": "C",
        "currency": "chf",
        "amount": "99.50",
        "published_rank": 2,
        "status": "rejected",
        "responsiveness": "responsive",
        "status_reason": "s",
        "source_record_id": UNKNOWN,
        "source_page": 4,
        "verification": "verified",
        "notes": "n",
    }

    def new(name: str, path: str, body: dict, expect: int = 201, **how: Any) -> Case:
        return sent(
            "POST",
            "new offer" + name,
            path,
            body,
            expect,
            made if expect == 201 else None,
            **how,
        )

    def change(
        name: str, body: dict, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        return sent(
            "PATCH", "change offer" + name, OFFER_AT, body, expect, leaves, **how
        )

    def priced(
        name: str, body: list, expect: int = 201, count: int = 0, **how: Any
    ) -> Case:
        leaves = ({f"INSERT {LINE}": count} if count else {}) if expect == 201 else None
        return sent("POST", "offer lines" + name, PRICES, body, expect, leaves, **how)

    return [
        new("", OFFERS_OF, every),
        new(": least, the currency of the pursuit", OFFERS_OF, {"proponent_name": "P"}),
        new(
            ": not published",
            OFFERS_BARE,
            {"proponent_name": "P", "amount_status": "not_published"},
        ),
        new(
            ": a state against the amount",
            OFFERS_OF,
            every | {"amount_status": "unknown"},
            422,
            by="python",
        ),
        new(
            ": parent of another pursuit",
            OFFERS_OF,
            every | {"parent_offer_id": OFFER_FOREIGN},
            404,
            by="python",
        ),
        new(": no name", OFFERS_OF, {}, 422, by="python"),
        new(
            ": a viewer",
            OFFERS_OF,
            {"proponent_name": "P"},
            403,
            by="python",
            who="viewer",
        ),
        change(
            "",
            {"proponent_name": "Q", "amount": "12.50", "published_rank": 3},
            leaves=changed,
        ),
        change(
            ": the amount taken back",
            {"amount": None, "amount_status": "not_published"},
            leaves=None,
        ),
        change(
            ": nothing new", {"proponent_name": None, "status": "submitted"}, leaves={}
        ),
        change(
            ": a published amount without one",
            {"amount_status": "published"},
            leaves=None,
        ),
        change(": five places", {"amount": "1.00001"}, 422, by="python"),
        sent(
            "PATCH",
            "change offer: unknown",
            ROOT + f"offers/{UNKNOWN}/",
            {"notes": "n"},
            404,
            by="python",
        ),
        priced(
            "",
            [
                {
                    "item_code": "01",
                    "unit": "m2",
                    "quantity": "2.50",
                    "unit_price": 10,
                    "amount": "25.00",
                },
                {
                    "lot_code": "L",
                    "currency": "chf",
                    "price_kind": "awarded",
                    "source_record_id": UNKNOWN,
                },
            ],
            count=2,
        ),
        priced(": none", [], count=0),
        priced(": a negative price", [{"unit_price": "-1"}], 422, by="python"),
        priced(": a viewer", [{}], 403, by="python", who="viewer"),
    ]


def awards() -> list[Case]:
    made = {f"INSERT {AWARD}": 1}
    changed = {f"UPDATE {AWARD}": 1}

    def award(
        name: str, path: str, body: dict, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        how.setdefault("who", "manager")
        return sent("PUT", "award" + name, path, body, expect, leaves, **how)

    new = {
        "awardee_name": " Nord GmbH ",
        "amount": "10.50",
        "awarded_on": "2026-06-01",
        "notes": "n",
    }
    return [
        award(
            ": of a lot not yet awarded",
            f"{ROOT}{FOREIGN}/awards/",
            new | {"lot_code": " lot  9 "},
            leaves=made,
            who="admin",
        ),
        award(
            ": of the whole, changed",
            AWARDS_OF,
            {"amount": "3.50", "notes": "x"},
            leaves=changed,
        ),
        award(
            ": no winner",
            f"{ROOT}{FOREIGN}/awards/",
            {"lot_code": "LOT 7"},
            422,
            by="python",
            who="admin",
        ),
        award(
            ": of a lot, changed",
            AWARDS_OF,
            {"lot_code": "lot 2", "amount": "7.00"},
            leaves=changed,
        ),
        award(
            ": an offer of another pursuit",
            AWARDS_OF,
            {"lot_code": "", "offer_id": OFFER_FOREIGN},
            404,
            by="python",
        ),
        award(": null name", AWARDS_BARE, {"awardee_name": None}, 422, by="python"),
        award(": an editor", AWARDS_BARE, new, 403, by="python", who="ann"),
        award(": somebody else's", f"{ROOT}{FOREIGN}/awards/", new, 404),
        award(": new", f"{ROOT}{ORPHAN}/awards/", new, leaves=made, who="admin"),
    ]


def estimate_writes() -> list[Case]:
    approved = {f"UPDATE {ESTIMATE}": 2, f"INSERT {EVENT}": 1}

    def approve(
        name: str, path: str, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        how.setdefault("who", "manager")
        return sent(
            "POST", "approve estimate" + name, path, None, expect, leaves, **how
        )

    def add(
        name: str, path: str, body: list, expect: int = 201, count: int = 0, **how: Any
    ) -> Case:
        leaves = (
            ({f"INSERT {ESTIMATE_LINE}": count} if count else {})
            if expect == 201
            else None
        )
        return sent("POST", "estimate lines" + name, path, body, expect, leaves, **how)

    every = {
        "kind": "labor",
        "description": "d",
        "unit": "h",
        "quantity": "3.50",
        "unit_cost": 40,
        "amount": None,
        "assumptions": "a",
        "attachments": [{"name": "f", "size": 2}],
        "wbs_code": "1.1",
        "schedule_ref": "s",
        "baseline_ref": "b",
    }
    return [
        approve("", APPROVE_EST, leaves=approved),
        approve(": approved already", f"{ESTIMATES}{EST_CLOSED}/approve/", leaves={}),
        approve(": at once", APPROVE_EST, together=2),
        approve(": an editor", APPROVE_EST, 403, by="python", who="ann"),
        approve(": unknown", f"{ESTIMATES}{UNKNOWN}/approve/", 404, by="python"),
        add("", ADD_LINES, [every, {}], count=2),
        add(": none", ADD_LINES, [], count=0),
        add(
            ": of an approved revision",
            f"{ESTIMATES}{EST_CLOSED}/lines/",
            [{}],
            409,
            by="python",
        ),
        add(": five places", ADD_LINES, [{"quantity": "1.00001"}], 422, by="python"),
        add(": a viewer", ADD_LINES, [{}], 403, by="python", who="viewer"),
        add(": somebody else's", f"{ESTIMATES}{EST_FOREIGN}/lines/", [{}], 404),
    ]


def programme_and_bond_changes() -> list[Case]:
    programme = f"{PROGRAMS}{PROGRAMME}/"
    changed = {f"UPDATE {PROGRAM}": 1}
    moved = {f"UPDATE {BOND}": 1}

    def held(name: str, body: dict, expect: int = 200, leaves=None, **how: Any) -> Case:  # noqa: ANN001
        return sent(
            "PATCH",
            "change programme" + name,
            programme,
            body,
            expect,
            leaves,
            **how,
        )

    def bond(
        name: str, path: str, body: dict, expect: int = 200, leaves=None, **how: Any
    ) -> Case:  # noqa: ANN001
        return sent("PATCH", "change bond" + name, path, body, expect, leaves, **how)

    every = {
        "surety_name": "S2",
        "program_name": "p",
        "aggregate_limit": "900.50",
        "single_job_limit": 100,
        "capacity_confirmed_on": "2020-02-02",
        "facility_id": FACILITY_EUR,
        "notes": "n",
        "confirm_over_limit": True,
    }
    terms = {
        "issuer": "B",
        "obligee": "O",
        "bid_amount": "1000.10",
        "premium": "3.50",
        "premium_covers_payment_performance": True,
        "reserved_amount": "1",
        "bid_validity_until": "2027-01-01",
        "outcome": "lost",
        "last_owner_followup": "2026-03-01",
        "next_followup_date": None,
        "notes": "n",
    }
    return [
        held("", every, leaves=changed),
        held(": nothing new", {"aggregate_limit": 500, "surety_name": None}, leaves={}),
        held(
            ": confirmed in the future",
            {"capacity_confirmed_on": "2099-01-01"},
            422,
            by="python",
        ),
        held(": no such credit line", {"facility_id": UNKNOWN}, 404, by="python"),
        held(": a viewer", {"notes": "v"}, 403, by="python", who="viewer"),
        sent(
            "PATCH",
            "change programme: unknown",
            f"{PROGRAMS}{UNKNOWN}/",
            {"notes": "n"},
            404,
            by="python",
        ),
        bond("", BOND_AT, terms, leaves=moved),
        bond(
            ": the face follows the bid",
            BOND_AT,
            {"bid_amount": "2000.00"},
            leaves=moved,
        ),
        bond(
            ": nothing new",
            BOND_AT,
            {"expiry_date": "2019-01-01", "issuer": None},
            leaves={},
        ),
        bond(
            ": another expiry", BOND_AT, {"expiry_date": "2030-01-01"}, 422, by="python"
        ),
        bond(
            ": of a released one",
            f"{BONDS}{BOND_FOREIGN}/",
            {"premium": 1},
            409,
            by="python",
            who="admin",
        ),
        bond(
            ": under no such programme",
            BOND_AT,
            {"program_id": UNKNOWN},
            404,
            by="python",
        ),
        bond(
            ": somebody else's",
            f"{BONDS}{BOND_FOREIGN}/",
            {"notes": "n"},
            404,
            who="manager",
        ),
        bond(": a viewer", BOND_AT, {"notes": "n"}, 403, by="python", who="viewer"),
    ]


BODY |= {
    "PATCH " + ROOT + "{solicitation_id}/": {"notes": "v"},
    "PUT " + ROOT + "{solicitation_id}/our-result/": {"our_result": "pending"},
    "POST " + ROOT + "{solicitation_id}/offers/": {"proponent_name": "P"},
    "PATCH " + ROOT + "offers/{offer_id}/": {"notes": "n"},
    "POST " + ROOT + "offers/{offer_id}/lines/": [{}],
    "PUT " + ROOT + "{solicitation_id}/awards/": {"awardee_name": "A"},
    "POST " + ESTIMATES + "{estimate_id}/lines/": [{}],
    "PATCH " + PROGRAMS + "{program_id}/": {"notes": "n"},
    "PATCH " + BONDS + "{bond_id}/": {"notes": "n"},
}
CASES += (
    pursuit_changes()
    + offer_changes()
    + awards()
    + estimate_writes()
    + programme_and_bond_changes()
)
