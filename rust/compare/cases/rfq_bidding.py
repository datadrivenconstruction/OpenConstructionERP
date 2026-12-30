"""Requests for quotation with their lines and quotes, and the award of one."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

RFQ = "oe_rfq_rfq"
LINE = "oe_rfq_line"
BID = "oe_rfq_bid"
BID_LINE = "oe_rfq_bid_line"
ADJUSTMENT = "oe_rfq_bid_adjustment"
AWARD = "oe_rfq_award"
TABLES = [AWARD, ADJUSTMENT, BID_LINE, BID, LINE, RFQ]
ROOT = "/api/v1/rfq-bidding/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8017-0000000000{:02}"
FULL, BARE, FOREIGN = (ID.format(i) for i in (1, 2, 3))
BID_ONE, BID_TWO, BID_FOREIGN = (ID.format(i) for i in (11, 12, 13))
LINE_ONE, LINE_TWO = (ID.format(i) for i in (21, 22))
UNKNOWN = ID.format(99)
LIST = ROOT + "?project_id={shared}"
BIDS = ROOT + "bids/?rfq_id=" + FULL


async def seed(world: World) -> None:
    def at(minutes: int) -> datetime:
        return START + timedelta(minutes=minutes, microseconds=1200)

    async def rfq(row_id: str, minutes: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "rfq_number": f"RFQ-{minutes:03}",
            "title": "Trockenbau – Süd",
            "currency_code": "EUR",
            "status": "draft",
            "issued_to_contacts": "[]",
            "cost_line_ids": "[]",
            "metadata": "{}",
            "evaluation_method": "lowest_price",
            "technical_weight": Decimal("0"),
            "require_full_scope": True,
            "created_at": at(minutes),
            **values,
        }
        await world.add(RFQ, **row)

    await rfq(
        FULL,
        1,
        status="issued",
        description="Zwei Lose",
        scope_of_work="Wände und Decken",
        submission_deadline="2031-01-31",
        issued_to_contacts=json.dumps([UNKNOWN, "Müller"]),
        metadata=json.dumps({"z": 1, "a": {"ü": None}}),
        evaluation_method="best_value",
        technical_weight=Decimal("0.4"),
        created_by=UNKNOWN,
    )
    await rfq(BARE, 2, require_full_scope=False)
    await rfq(FOREIGN, 3, "foreign", status="issued")
    # A record in every project the project cases open.
    for minutes, project in ((4, "own"), (5, "company"), (6, "archived")):
        await rfq(ID.format(minutes), minutes, project)

    for row_id, number, quantity in ((LINE_TWO, 2, "2.5"), (LINE_ONE, 1, "1200")):
        await world.add(
            LINE,
            id=row_id,
            rfq_id=FULL,
            line_no=number,
            code=f"0{number}.010",
            description="Gipskarton F90",
            unit="m2",
            quantity=Decimal(quantity),
            is_optional=number == 2,
            metadata="{}",
            created_at=at(number),
        )

    async def bid(row_id: str, rfq_id: str, minutes: int, **values: Any) -> None:
        row = {
            "id": row_id,
            "rfq_id": rfq_id,
            "bidder_contact_id": UNKNOWN,
            "bid_amount": "12500.50",
            "currency_code": "EUR",
            "validity_days": 30,
            "is_awarded": False,
            "status": "received",
            "is_late": False,
            "metadata": "{}",
            "created_at": at(minutes),
            **values,
        }
        await world.add(BID, **row)

    await bid(
        BID_ONE,
        FULL,
        1,
        submitted_at="2026-05-06T07:08:09+00:00",
        technical_score="7.5",
        notes="Angebot gültig",
        is_awarded=True,
        metadata=json.dumps({"kanal": "Post"}),
        exchange_rate=Decimal("0.00000125"),
        exchange_rate_date="2026-05-06",
        exchange_rate_source="ECB",
    )
    await bid(
        BID_TWO,
        FULL,
        2,
        currency_code="CHF",
        is_late=True,
        admitted_by=UNKNOWN,
        admitted_at="2026-05-07",
        admission_reason="Poststempel",
        late_reason="Post",
    )
    await bid(BID_FOREIGN, FOREIGN, 3)
    for number, rfq_line in ((1, LINE_ONE), (2, None)):
        await world.add(
            BID_LINE,
            bid_id=BID_ONE,
            rfq_line_id=rfq_line,
            description="Position",
            unit="m2",
            quantity=Decimal("1200"),
            unit_rate=Decimal("10.4"),
            amount=Decimal("12480"),
            unit_conversion_factor=Decimal("1.5") if number == 2 else None,
            is_excluded=number == 2,
            created_at=at(number),
        )
    await world.add(
        ADJUSTMENT,
        bid_id=BID_ONE,
        kind="delivery",
        description="Fracht",
        amount=Decimal("350"),
        currency_code="EUR",
        included_in_bid=False,
        source="buyer",
        created_at=at(1),
    )
    for rfq_id, bid_id in ((FULL, BID_ONE), (FOREIGN, BID_FOREIGN)):
        await world.add(
            AWARD,
            rfq_id=rfq_id,
            bid_id=bid_id,
            awarded_by=UNKNOWN,
            awarded_at="2026-06-01T10:00:00+00:00",
            method="best_value",
            reason="Günstigstes Angebot",
            is_override=False,
            awarded_amount=Decimal("12850.50"),
            awarded_currency="EUR",
            basis=json.dumps({"basis_currency": "EUR", "ranked": [{"bid_id": bid_id, "total": "12850.50"}]}),
            created_at=at(1),
        )


CASES = [
    Case("requests in order", LIST, check=lambda body: body["total"] == 2 and len(body["items"][1]["bids"]) == 2),
    Case("requests, issued only", LIST + "&status=issued", check=lambda body: body["total"] == 1),
    Case("requests, no such status", LIST + "&status=nothing", check=lambda body: body["total"] == 0),
    Case("requests, the second page", LIST + "&offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("requests past the end", LIST + "&offset=20", check=lambda body: body["items"] == []),
    Case("requests, too many at once", LIST + "&limit=101", expect=422, by="python"),
    Case("requests of no project", ROOT, expect=422, by="python"),
    Case("requests of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("requests, a role without the permission", LIST, who="nobody", expect=403),
    Case("requests, no sign-in", LIST, who=None, expect=401),
    Case("a request", ROOT + FULL, check=lambda body: [row["line_no"] for row in body["lines"]] == [1, 2]),
    Case("a request with nothing", ROOT + BARE, check=lambda body: body["bids"] == []),
    Case("a request for the administrator", ROOT + FOREIGN, who="admin"),
    Case("a request of another project", ROOT + FOREIGN, who="stranger", expect=404),
    Case("a request, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a request, an id that is none", ROOT + "nothing", expect=400, by="python"),
    Case("a request, no sign-in", ROOT + FULL, who=None, expect=401),
    Case("a request, a role without the permission", ROOT + FULL, who="nobody", expect=403),
    Case("quotes in order", BIDS, check=lambda body: body["total"] == 2),
    Case("quotes, the second page", BIDS + "&offset=1&limit=1", check=lambda body: len(body["items"]) == 1),
    Case("quotes of nothing", ROOT + "bids/?rfq_id=" + BARE, check=lambda body: body["items"] == []),
    Case("quotes of another project", ROOT + "bids/?rfq_id=" + FOREIGN, who="stranger", expect=404),
    Case("quotes of an unknown request", ROOT + "bids/?rfq_id=" + UNKNOWN, expect=404, by="python"),
    Case("quotes without a request", ROOT + "bids/", expect=422, by="python"),
    Case("quotes, no sign-in", BIDS, who=None, expect=401),
    Case("a quote", ROOT + "bids/" + BID_ONE, check=lambda body: body["exchange_rate"] == "0.00000125"),
    Case("a late quote", ROOT + "bids/" + BID_TWO, check=lambda body: body["lines"] == []),
    Case("a quote of another project", ROOT + "bids/" + BID_FOREIGN, who="stranger", expect=404),
    Case("a quote, unknown", ROOT + "bids/" + UNKNOWN, expect=404, by="python"),
    Case("a quote, a role without the permission", ROOT + "bids/" + BID_ONE, who="nobody", expect=403),
    Case("scope lines", ROOT + FULL + "/lines/", check=lambda body: body["total"] == 2),
    Case("scope lines of nothing", ROOT + BARE + "/lines/", check=lambda body: body["total"] == 0),
    Case("scope lines of another project", ROOT + FOREIGN + "/lines/", who="stranger", expect=404),
    Case("scope lines, unknown", ROOT + UNKNOWN + "/lines/", expect=404, by="python"),
    Case("an award", ROOT + FULL + "/award/", check=lambda body: body["awarded_amount"] == "12850.50"),
    Case("no award yet", ROOT + BARE + "/award/", expect=404, by="python"),
    Case("an award of another project", ROOT + FOREIGN + "/award/", who="stranger", expect=404),
]
EMPTY = []
LARGE = []
