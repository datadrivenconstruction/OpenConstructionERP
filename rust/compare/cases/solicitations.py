"""Solicitations. A record filed under a project is refused before the permission is looked at."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

LINE, AWARD, DOCUMENT, BOND, OFFER, PROGRAM, PURSUIT = TABLES = [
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
OFFER_LOOSE, OFFER_FOREIGN, BOND_LOOSE, BOND_FOREIGN, BOND_SHARED = (ID.format(i) for i in range(10, 15))
UNKNOWN = ID.format(99)
BONDS, PROGRAMS = ROOT + "bonds/", ROOT + "surety-programs/"


def lines(offer: str) -> str:
    return f"{ROOT}offers/{offer}/lines/"


async def seed(world: World) -> None:
    async def add(table: str, at: int, **values: Any) -> None:
        await world.add(table, created_at=START + timedelta(minutes=at, microseconds=at % 3 * 1200), **values)

    async def pursuit(at: int, row_id: str, project: str | None, **values: Any) -> None:
        row = {"id": row_id, "title": f"pursuit {at}", "project_id": project, "sources": "[]", **values}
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

    for at, row_id, parent in ((1, OFFER_LOOSE, LOOSE), (2, ID.format(20), LOOSE), (3, OFFER_FOREIGN, FOREIGN)):
        await add(OFFER, at, id=row_id, solicitation_id=parent, proponent_name=f"firm {at}")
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
    await add(DOCUMENT, 4, solicitation_id=LOOSE, offer_id=OFFER_LOOSE, kind="offer", published_on=date(2026, 5, 4))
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
    await bond(1, BOND_LOOSE, LOOSE, bid_validity_until=past, next_followup_date=past, expiry_date=date(2019, 1, 1))
    await bond(2, BOND_SHARED, SHARED, expiry_date=later, bid_validity_until=later)
    await bond(3, BOND_FOREIGN, FOREIGN, outcome="lost", release_status="released_confirmed", expiry_date=past)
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


def total(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted


def flags(*wanted: str):  # noqa: ANN201
    return lambda body: body["review_flags"] == list(wanted)


def filed(what: str, loose: str, foreign: str, unknown: str, missing: int) -> list[Case]:
    """The order of the two checks. `missing` is what an unknown record answers."""
    return [
        Case(f"{what}, filed under no project", loose),
        Case(f"{what}, German", loose, headers={"Accept-Language": "de"}),
        Case(f"{what}, no sign-in", loose, who=None, expect=401),
        Case(f"{what}, no permission, no project", loose, who="nobody", expect=403),
        Case(f"{what}, foreign", foreign, who="stranger", expect=404),
        Case(f"{what}, foreign, no permission either", foreign, who="nobody", expect=404),
        Case(f"{what}, foreign, administrator", foreign, who="admin"),
        Case(f"{what}, unknown", unknown, expect=missing, by="rust" if missing == 200 else "python"),
        Case(f"{what}, unknown, no permission", unknown, who="nobody", expect=403),
    ]


def pages(what: str, path: str, count: int, most: int) -> list[Case]:
    return [
        Case(f"{what}, all", path, check=total(count)),
        Case(f"{what}, one by one", path + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
        Case(f"{what}, the largest page", path + f"?limit={most}"),
        Case(f"{what}, a page after the end", path + "?offset=1000000", check=lambda body: body["items"] == []),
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
    *filed("pursuit", ROOT + LOOSE + "/", ROOT + FOREIGN + "/", ROOT + UNKNOWN + "/", 404),
    *(
        case
        for what, count in (("offers", 3), ("documents", 3), ("awards", 3))
        for case in (
            *filed(what, under(what, LOOSE), under(what, FOREIGN), under(what, UNKNOWN), 200),
            *pages(what, under(what, LOOSE), count, 2000),
        )
    ),
    *filed("lines", lines(OFFER_LOOSE), lines(OFFER_FOREIGN), lines(UNKNOWN), 200),
    *pages("lines", lines(OFFER_LOOSE), 3, 5000),
    *(
        Case(f"the premium of a bond {name}", f"{BONDS}{bond_id}/estimating-cost/", who=who)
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
    *filed("bond", BONDS + BOND_LOOSE + "/", BONDS + BOND_FOREIGN + "/", BONDS + UNKNOWN + "/", 404),
    Case("pursuit of a shared project", ROOT + SHARED + "/"),
    Case("pursuit of a project that is gone", ROOT + ORPHAN + "/", who="stranger"),
    Case("documents of a proponent", under("documents", LOOSE) + f"?offer_id={OFFER_LOOSE}", check=total(1)),
    Case("documents of no proponent", under("documents", LOOSE) + "?offer_id=x", expect=422, by="python"),
    Case("pursuits, a member", ROOT, check=total(3)),
    Case("pursuits, a stranger", ROOT, who="stranger"),
    Case("pursuits, a clerk", ROOT, who="clerk"),
    Case("pursuits, administrator", ROOT, who="admin", check=total(4)),
    Case("pursuits, no permission", ROOT, who="nobody", expect=403),
    Case("pursuits by status", ROOT + "?status=lost", check=total(1)),
    Case("pursuits by an empty status", ROOT + "?status=", check=total(3)),
    Case("pursuits by a long status", ROOT + "?status=" + "x" * 21, expect=422, by="python"),
    *pages("pursuits", ROOT, 3, 1000),
    Case("bonds, a member", BONDS, check=total(3)),
    Case("bonds, a stranger", BONDS, who="stranger"),
    Case("bonds, administrator", BONDS, who="admin", check=total(4)),
    Case("bonds, no permission", BONDS, who="nobody", expect=403),
    Case("bonds of a pursuit", BONDS + f"?solicitation_id={LOOSE}", check=total(2)),
    Case("bonds of a foreign pursuit", BONDS + f"?solicitation_id={FOREIGN}", check=total(0)),
    Case("bonds of no pursuit", BONDS + "?solicitation_id=x", expect=422, by="python"),
    *pages("bonds", BONDS, 3, 1000),
    Case(
        "a bond overdue",
        BONDS + BOND_LOOSE + "/",
        check=flags("decision_overdue", "followup_overdue", "expired_not_released", "expiry_before_validity"),
    ),
    Case("a bond of a lost pursuit", BONDS + BOND_SHARED + "/", check=flags("release_review")),
    Case("a released bond", BONDS + BOND_FOREIGN + "/", who="admin", check=flags()),
    Case("programmes, by name", PROGRAMS, check=total(2)),
    Case("programmes, German", PROGRAMS, headers={"Accept-Language": "de"}),
    Case("programmes, no permission", PROGRAMS, who="nobody", expect=403),
    *pages("programmes", PROGRAMS, 2, 1000),
]
LARGE: list[str] = []
