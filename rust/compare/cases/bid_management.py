"""Bid management: packages, what hangs under them, and the comparison of their bids."""

import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_tender_legacy_map",
    *(
        f"oe_rfq_{name}"
        for name in ("award", "bid_adjustment", "bid_line", "bid", "line", "rfq")
    ),
    *(
        f"oe_bid_management_{name}"
        for name in (
            "award",
            "leveling_plug",
            "leveling",
            "comparison",
            "submission_line",
            "submission",
            "qa",
            "invitation",
            "bidder",
            "line_item",
            "package",
        )
    ),
]
API = "/api/v1/bid-management/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7b1d0000-0000-4000-8000-{:012d}"
OPEN, BEFORE, BARE, MIRROR, FOREIGN = (ID.format(i) for i in range(1, 6))
BIDDER_A, BIDDER_B, BIDDER_C, BIDDER_OUT, BIDDER_BEFORE = (
    ID.format(i) for i in range(11, 16)
)
LINE_1, LINE_2, LINE_3 = (ID.format(i) for i in range(21, 24))
INVITE_A, INVITE_B, INVITE_OUT, INVITE_BEFORE, INVITE_MIRROR = (
    ID.format(i) for i in range(31, 36)
)
SUB_A, SUB_B, SUB_OUT, SUB_BEFORE, SUB_MIRROR = (ID.format(i) for i in range(41, 46))
COMPARED, COMPARED_MIRROR, COMPARED_FOREIGN = (ID.format(i) for i in range(51, 54))
NONE = ID.format(999)
#: A package whose figures do not come out even: two currencies, a bid without one, an invalid one.
PRICED = ID.format(6)
RFQ_STRICT, RFQ_OPEN, RFQ_EMPTY, RFQ_FOREIGN = (ID.format(i) for i in range(61, 65))
QUOTE = {
    name: ID.format(70 + i)
    for i, name in enumerate(("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k"))
}


async def seed(world: World) -> None:
    at = [START]

    async def add(table: str, **values: Any) -> str:
        at[0] += timedelta(seconds=61, microseconds=1200)
        row = {"created_at": at[0], **values}
        return await world.add(f"oe_bid_management_{table}", **row)

    async def package(
        ident: str, code: str, project: str = "shared", **values: Any
    ) -> None:
        row = {
            "project_id": world.projects[project],
            "code": code,
            "title": f"package {code}",
            "scope_description": "",
            "instructions_to_bidders": "",
            "currency": "EUR",
            "total_budget_estimate": Decimal("0.00"),
            "status": "draft",
            "confidentiality_level": "limited",
            "package_type": "subcontract",
            "metadata": "{}",
            **values,
        }
        await add("package", id=ident, **row)

    await package(
        OPEN,
        "BP-1",
        title="Rohbau Süd \u2013 Los 1",
        scope_description='Смета «Б» "quoted"\n',
        total_budget_estimate=Decimal("1234567890123456.78"),
        status="closed",
        submission_deadline="2026-05-01T12:00:00+02:00",
        published_at="2026-04-01",
        closed_at="2026-05-02",
        created_by=world.people["ann"],
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
        boq_id=ID.format(901),
        legal_entity_id=ID.format(902),
        tender_id=ID.format(903),
        cost_line_ids=json.dumps([ID.format(904)]),
        evaluation_method="lowest",
        require_full_scope=False,
    )
    await package(BEFORE, "BP-2", status="published", cost_line_ids="null")
    await package(BARE, "BP-3", currency="JPY", package_type="supply")
    copied = json.dumps(
        {"legacy": {"source_id": OLD_TENDER, "table": "oe_tendering_package"}}
    )
    await package(
        MIRROR, "BP-4", legacy_source="tendering", status="published", metadata=copied
    )
    await package(FOREIGN, "BP-5", project="foreign")
    for table, old, new in (
        ("oe_tendering_package", OLD_TENDER, MIRROR),
        ("oe_rfq_rfq", OLD_RFQ, OPEN),
        ("oe_rfq_rfq", OLD_THEIRS, FOREIGN),
    ):
        await world.fill(
            "oe_tender_legacy_map", source_table=table, source_id=old, target_id=new, package_id=new,
            target_table="oe_bid_management_package",
        )  # fmt: skip
    for i in range(min(world.scale, 400)):
        await package(
            ID.format(1000 + i),
            f"BP-M{i}",
            project="mine",
            total_budget_estimate=Decimal(i),
        )

    async def bidder(
        ident: str, in_package: str, name: str, status: str = "active"
    ) -> None:
        row = {
            "company_name": name,
            "contact_name": "",
            "contact_email": "",
            "contact_phone": "",
            "country": "DE",
        }
        await add(
            "bidder", id=ident, package_id=in_package, status=status, notes="", **row
        )

    await bidder(BIDDER_A, OPEN, "Müller Bau")
    await bidder(BIDDER_B, OPEN, "Zweite GmbH")
    await bidder(BIDDER_C, OPEN, "No Bid Ltd")
    await bidder(BIDDER_OUT, OPEN, "Withdrawn AG", "withdrawn")
    await bidder(BIDDER_BEFORE, BEFORE, "Early Bird")

    async def line(ident: str, order: int, unit: str, quantity: str) -> None:
        row = {
            "package_id": OPEN,
            "code": f"0{order}",
            "description": f"line {order}",
            "unit": unit,
        }
        flags = {
            "order_index": order,
            "alternative_allowed": order == 2,
            "is_mandatory": order != 3,
        }
        await add("line_item", id=ident, quantity=Decimal(quantity), **row, **flags)

    await line(LINE_1, 1, "m2", "10.5000")
    await line(LINE_2, 2, "FT3", "0.0000")
    await line(LINE_3, 3, "pcs", "3.0000")

    async def invitation(
        ident: str, in_package: str, status: str, **values: Any
    ) -> None:
        row = {
            "invitee_email": f"{ident[-2:]}@bid.test",
            "invitee_company_name": "Firm",
            "status": status,
            **values,
        }
        await add("invitation", id=ident, package_id=in_package, **row)

    await invitation(
        INVITE_A,
        OPEN,
        "submitted",
        bidder_ref_id=BIDDER_A,
        sent_at="2026-04-02",
        token_hash="a" * 64,
    )
    await invitation(
        INVITE_B,
        OPEN,
        "submitted",
        bidder_ref_id=BIDDER_B,
        draft=json.dumps({"total": "1"}),
    )
    await invitation(
        INVITE_OUT,
        OPEN,
        "declined",
        declined_at="2026-04-03",
        decline_reason="keine Zeit",
    )
    await invitation(INVITE_BEFORE, BEFORE, "submitted", bidder_ref_id=BIDDER_BEFORE)
    await invitation(INVITE_MIRROR, MIRROR, "submitted")

    async def submission(
        ident: str, invite: str, by: str, total: str, **values: Any
    ) -> None:
        row = {
            "total_amount": Decimal(total),
            "currency": "EUR",
            "completeness_score": Decimal("66.70"),
            "notes_to_owner": "",
            "exclusions": "[]",
            "qualifications": "[]",
            "is_valid": True,
            "open_after_deadline": False,
            "envelope_payload": "{}",
            **values,
        }
        await add("submission", id=ident, invitation_id=invite, bidder_id=by, **row)

    await submission(
        SUB_A,
        INVITE_A,
        BIDDER_A,
        "1050.00",
        exclusions=json.dumps(["scaffold", {"n": 1}]),
        envelope_payload=json.dumps({"b": 2, "a": "x"}),
        validity_days=30,
        exchange_rate=Decimal("0.00000001"),
        exchange_rate_date="2026-05-01",
        exchange_rate_source="manual",
        admitted_by=world.people["ann"],
    )
    await submission(
        SUB_B,
        INVITE_B,
        BIDDER_B,
        "0.00",
        currency="CHF",
        exchange_rate=Decimal("1.05000000"),
    )
    await submission(
        SUB_OUT,
        INVITE_OUT,
        BIDDER_OUT,
        "5.00",
        is_valid=False,
        open_after_deadline=True,
    )
    await submission(SUB_BEFORE, INVITE_BEFORE, BIDDER_BEFORE, "777.77")
    await submission(SUB_MIRROR, INVITE_MIRROR, BIDDER_BEFORE, "888.88")

    async def price(
        sub: str, line_item: str | None, unit_price: str, total: str, **values: Any
    ) -> None:
        row = {
            "unit_price": Decimal(unit_price),
            "quantity_priced": Decimal("10.5000"),
            "total_price": Decimal(total),
            "alternative_offered": False,
            "alternative_description": "",
            "comment": "",
            "inclusion_status": "included",
            "prevailing_wage_applicable": False,
            **values,
        }
        await add("submission_line", submission_id=sub, line_item_id=line_item, **row)

    await price(
        SUB_A, LINE_1, "100.0000", "1050.00", unit_conversion_factor=Decimal("1.000000")
    )
    await price(
        SUB_B,
        LINE_1,
        "100.0000",
        "1050.00",
        inclusion_status="alternative",
        alternative_offered=True,
    )
    await price(
        SUB_A,
        LINE_2,
        "0.0001",
        "0.00",
        inclusion_status="excluded",
        comment="nicht enthalten",
    )
    await price(
        SUB_B, LINE_2, "5.5000", "57.75", inclusion_status="clarification_needed"
    )
    await price(
        SUB_A,
        LINE_3,
        "9.0000",
        "27.00",
        inclusion_status="noted",
        prevailing_wage_applicable=True,
    )
    await price(
        SUB_A,
        None,
        "1.0000",
        "1.00",
        description="extra",
        unit="h",
        inclusion_status="",
    )
    await price(SUB_BEFORE, None, "777.7700", "777.77")
    await price(SUB_MIRROR, None, "888.8800", "888.88")

    async def question(
        in_package: str, public: bool, by: str | None = None, **values: Any
    ) -> None:
        row = {
            "package_id": in_package,
            "bidder_id": by,
            "question": f"question {at[0].isoformat()}",
            "asked_by_email": "",
            "answer": "",
            "is_public": public,
            "visible_to_bidder_ids": "[]",
            **values,
        }
        await add("qa", **row)

    await question(
        OPEN,
        True,
        answer="yes",
        answered_at="2026-04-05",
        answered_by=world.people["ann"],
    )
    await question(OPEN, False, BIDDER_A, asked_at="2026-04-04")
    await question(OPEN, False, visible_to_bidder_ids=json.dumps([BIDDER_B]))
    await question(BEFORE, False, BIDDER_BEFORE)

    async def comparison(ident: str, in_package: str, **values: Any) -> None:
        row = {
            "package_id": in_package,
            "normalized_low": Decimal("1050.00"),
            "normalized_high": Decimal("1107.75"),
            "technical_scoring_rule": "{}",
            "commercial_weight_pct": 70,
            "technical_weight_pct": 30,
            "recommended_reason": "",
            **values,
        }
        await add("comparison", id=ident, **row)

    await comparison(
        COMPARED,
        OPEN,
        computed_at="2026-05-03",
        recommended_bidder_id=BIDDER_A,
        recommended_reason="lowest",
        technical_scoring_rule=json.dumps({"quality": 3}),
    )
    await comparison(COMPARED_MIRROR, MIRROR)
    await comparison(COMPARED_FOREIGN, FOREIGN)
    for rank, by, total in ((2, BIDDER_B, "1107.75"), (1, BIDDER_A, "1050.00")):
        money = {
            name: Decimal(total)
            for name in ("raw_total", "normalized_total", "plugged_total")
        }
        money |= {name: Decimal("0.00") for name in ("manual_adjustment", "plug_total")}
        scores = {
            name: Decimal("99.5000")
            for name in ("commercial_score", "technical_score", "total_score")
        }
        counts = {"rank": rank, "gap_lines": rank - 1, "unpriced_gap_lines": 0}
        await add(
            "leveling",
            comparison_id=COMPARED,
            bidder_id=by,
            manual_adjustment_reason="",
            **money,
            **scores,
            **counts,
        )
    for by, line_item, source in (
        (BIDDER_B, LINE_3, "median"),
        (BIDDER_A, LINE_2, "manual"),
    ):
        row = {
            "comparison_id": COMPARED,
            "bidder_id": by,
            "line_item_id": line_item,
            "source": source,
        }
        await add(
            "leveling_plug", amount=Decimal("27.00"), reason="missing", note="", **row
        )
    await add(
        "award",
        package_id=OPEN,
        awarded_bidder_id=BIDDER_A,
        awarded_amount=Decimal("1050.00"),
        currency="EUR",
        decision_summary="",
        contract_template_ref="",
    )

    await seed_figures(world, add, package)
    await seed_requests(world, at)


async def seed_figures(world: World, add: Any, package: Any) -> None:
    await package(PRICED, "BP-9", project="mine", status="closed")

    async def line(order: int, mandatory: bool = True) -> str:
        row = {
            "package_id": PRICED,
            "code": f"P{order}",
            "description": f"priced {order}",
            "unit": "m2",
        }
        flags = {
            "order_index": order,
            "alternative_allowed": False,
            "is_mandatory": mandatory,
        }
        return await add(
            "line_item",
            id=ID.format(100 + order),
            quantity=Decimal("3.0000"),
            **row,
            **flags,
        )

    lines = [await line(1), await line(2), await line(3), await line(4, False)]
    offers = (
        (
            "A",
            "1000.00",
            "EUR",
            True,
            "66.70",
            ("10.0000", "1.0000", "7.0000", "0.0000"),
        ),
        ("B", "1000.01", "eur ", True, "100.00", ("10.0000", "2.0000", None, "5.0000")),
        ("C", "5000.00", "EUR", True, "33.33", ("13.3333", "9.9999", "7.0000", None)),
        ("D", "990.00", "USD", True, "0.00", ("1.0000", "1.0000", "1.0000", "1.0000")),
        ("E", "1.00", "EUR", False, "100.00", ("1.0000", None, None, None)),
        ("F", "1234.56", "", True, "50.00", (None, "1.5000", "7.0001", "5.0000")),
    )
    for n, (letter, total, currency, valid, complete, units) in enumerate(offers):
        bidder, invite, sent = (
            ID.format(110 + n),
            ID.format(120 + n),
            ID.format(130 + n),
        )
        row = {
            "company_name": f"Firm {letter}",
            "contact_name": "",
            "contact_email": "",
            "contact_phone": "",
        }
        await add(
            "bidder",
            id=bidder,
            package_id=PRICED,
            status="active",
            country="DE",
            notes="",
            **row,
        )
        row = {
            "invitee_email": f"{letter}@bid.test",
            "invitee_company_name": "Firm",
            "status": "submitted",
        }
        await add(
            "invitation", id=invite, package_id=PRICED, bidder_ref_id=bidder, **row
        )
        row = {
            "notes_to_owner": "",
            "exclusions": "[]",
            "qualifications": "[]",
            "envelope_payload": "{}",
        }
        await add(
            "submission",
            id=sent,
            invitation_id=invite,
            bidder_id=bidder,
            total_amount=Decimal(total),
            currency=currency,
            completeness_score=Decimal(complete),
            is_valid=valid,
            open_after_deadline=letter in "CE",
            **row,
        )
        for line_item, unit in zip(lines, units, strict=True):
            if unit is None:
                continue
            row = {
                "alternative_offered": False,
                "alternative_description": "",
                "comment": "",
            }
            await add(
                "submission_line",
                submission_id=sent,
                line_item_id=line_item,
                unit_price=Decimal(unit),
                quantity_priced=Decimal("3.0000"),
                total_price=(Decimal(unit) * 3).quantize(Decimal("0.01")),
                inclusion_status="included",
                prevailing_wage_applicable=False,
                **row,
            )


async def seed_requests(world: World, at: list[datetime]) -> None:
    async def add(table: str, **values: Any) -> str:
        at[0] += timedelta(seconds=61, microseconds=1200)
        return await world.add(f"oe_rfq_{table}", **{"created_at": at[0], **values})

    async def request(
        ident: str, number: str, project: str = "shared", **values: Any
    ) -> None:
        row = {
            "project_id": world.projects[project],
            "rfq_number": number,
            "title": f"request {number}",
            "currency_code": "EUR",
            "status": "issued",
            "issued_to_contacts": "[]",
            "cost_line_ids": "[]",
            "metadata": "{}",
            **values,
        }
        await add("rfq", id=ident, **row)

    await request(
        RFQ_STRICT,
        "RFQ-1",
        title="Bewehrung \u2013 S\u00fcd",
        submission_deadline="2026-05-01",
        issued_to_contacts=json.dumps([ID.format(905), "x"]),
        created_by=world.people["ann"],
        metadata=json.dumps({"b": 1, "a": None}),
    )
    await request(
        RFQ_OPEN,
        "RFQ-2",
        require_full_scope=False,
        evaluation_method="best_value",
        technical_weight=30,
    )
    await request(RFQ_EMPTY, "RFQ-3", currency_code="", status="draft")
    await request(RFQ_FOREIGN, "RFQ-4", project="foreign")

    async def line(
        request_id: str, number: int, unit: str, quantity: str, **values: Any
    ) -> str:
        row = {
            "rfq_id": request_id,
            "line_no": number,
            "description": f"scope {number} " + "long " * number * 4,
        }
        row |= {
            "unit": unit,
            "quantity": Decimal(quantity),
            "is_optional": False,
            "metadata": "{}",
            **values,
        }
        return await add("line", **row)

    async def quote(
        name: str, request_id: str, total: str, prices: tuple = (), **values: Any
    ) -> None:
        row = {
            "rfq_id": request_id,
            "bidder_contact_id": f"contact-{name}",
            "bid_amount": total,
            "currency_code": "EUR",
            "validity_days": 30,
            "is_awarded": False,
            "status": "received",
            "is_late": False,
            "metadata": "{}",
            **values,
        }
        await add("bid", id=QUOTE[name], **row)
        for line_id, unit, amount, extra in prices:
            priced = {
                "bid_id": QUOTE[name],
                "rfq_line_id": line_id,
                "unit": unit,
                "quantity": Decimal("2.0000"),
            }
            priced |= {
                "unit_rate": Decimal(amount) / 2,
                "amount": Decimal(amount),
                "is_excluded": False,
                **extra,
            }
            await add("bid_line", **priced)

    async def adjust(
        name: str, kind: str, amount: str, currency: str, included: bool = False
    ) -> None:
        row = {
            "bid_id": QUOTE[name],
            "kind": kind,
            "amount": Decimal(amount),
            "currency_code": currency,
        }
        await add("bid_adjustment", included_in_bid=included, source="bidder", **row)

    one = await line(RFQ_STRICT, 1, "m2", "10.0000", code="01.01")
    two = await line(RFQ_STRICT, 2, "m3", "3.3333")
    extra = await line(
        RFQ_STRICT, 3, "t", "1.0000", is_optional=True, notes="if wanted"
    )
    full = ((one, "m2", "600.00", {}), (two, "M3", "400.00", {}))
    await quote(
        "a",
        RFQ_STRICT,
        "1000.00",
        full,
        submitted_at="2020-04-01T10:00:00Z",
        is_awarded=True,
    )
    await quote(
        "b",
        RFQ_STRICT,
        "900.00",
        ((one, "m2", "500.00", {}), (two, "m3", "400.00", {}), (None, "h", "5.00", {})),
        currency_code="CHF",
        exchange_rate=Decimal("1.05000001"),
        exchange_rate_date="2026-05-01",
        exchange_rate_source="manual",
    )
    await adjust("b", "delivery", "100.00", "EUR")
    await adjust("b", "discount", "-50.00", "CHF")
    await adjust("b", "tax", "7.00", "CHF", included=True)
    await quote("c", RFQ_STRICT, "800.00", full, currency_code="USD")
    await quote(
        "d", RFQ_STRICT, "700.00", full, is_late=True, status="late", late_reason="post"
    )
    await quote(
        "e",
        RFQ_STRICT,
        "600.00",
        full,
        status="withdrawn",
        withdrawn_reason="no capacity",
    )
    await quote(
        "f", RFQ_STRICT, "500.00", ((one, "kg", "500.00", {}), (extra, "t", "1.00", {}))
    )
    await add(
        "award",
        rfq_id=RFQ_STRICT,
        bid_id=QUOTE["a"],
        awarded_by=world.people["ann"],
        awarded_at="2026-05-04T00:00:00Z",
        method="lowest_price",
        recommended_bid_id=QUOTE["b"],
        is_override=True,
        reason="delivery date",
        awarded_amount=Decimal("1000.00"),
        awarded_currency="EUR",
        basis=json.dumps(
            {"ranked": [{"n": "1.00"}], "lines_required": 2, "require_full_scope": True}
        ),
    )

    rates = json.dumps({"estimate_rate": "33.335", "estimate_currency": "eur"})
    one = await line(RFQ_OPEN, 1, "m2", "10.0000")
    two = await line(RFQ_OPEN, 2, "m3", "3.0000")
    three = await line(RFQ_OPEN, 3, "pcs", "7.0000", metadata=rates)
    scored = {"technical_score": "77.7"}
    everything = (
        (one, "m2", "100.00", {}),
        (two, "m3", "33.33", {}),
        (three, "pcs", "200.00", {}),
    )
    await quote("g", RFQ_OPEN, "333.33", everything, **scored)
    await quote(
        "h", RFQ_OPEN, "90.00", ((one, "m2", "90.00", {}),), technical_score="99"
    )
    await quote(
        "i",
        RFQ_OPEN,
        "150.01",
        (
            (one, "ft2", "100.01", {"unit_conversion_factor": Decimal("0.092903")}),
            (two, "m3", "50.00", {}),
        ),
        **scored,
    )
    await quote(
        "j",
        RFQ_OPEN,
        "120.00",
        metadata=json.dumps({"scope_confirmed": False}),
        **scored,
    )
    await quote(
        "k",
        RFQ_OPEN,
        "500.00",
        ((two, "m3", "0.00", {"is_excluded": True}), (one, "m2", "95.00", {})),
    )


def count(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


PACKAGES = API + "bid-packages/"
LINES = API + "bid-package-line-items/?package_id="
BIDDERS = API + "bidders/?package_id="
INVITATIONS = API + "invitations/?package_id="
SUBMISSIONS = API + "submissions/?package_id="
PRICES = API + "submission-lines/?submission_id="
QUESTIONS = API + "q-and-a/?package_id="
COMPARISONS = API + "comparisons/"
SHARED = PACKAGES + "?project_id={shared}"
MINE = PACKAGES + "?project_id={mine}"


def under(name: str, path: str, **how: Any) -> list[Case]:
    """One list of a package: opened bids, unopened bids, nothing, and who may not see it."""
    return [
        Case(f"{name} of the package", path + OPEN, **how),
        Case(f"{name} before the opening", path + BEFORE),
        Case(f"{name} of an empty package", path + BARE, check=count(0)),
        Case(f"{name} of a copied package", path + MIRROR, expect=404),
        Case(f"{name} of an unknown package", path + NONE, expect=404),
        Case(
            f"{name}, somebody else's project", path + OPEN, who="stranger", expect=404
        ),
        Case(f"{name}, default company", path + FOREIGN, who="clerk"),
        Case(f"{name}, foreign package, administrator", path + FOREIGN, who="admin"),
        Case(f"{name} without a package", path.split("?")[0], expect=422, by="python"),
        Case(
            f"{name} of an id that is none", path + "nothing", expect=422, by="python"
        ),
    ]


def of_package(name: str, tail: str, **how: Any) -> list[Case]:
    """The same for a route with the package in its path."""
    return [
        Case(f"{name} of the package", PACKAGES + OPEN + tail, **how),
        Case(f"{name} before the opening", PACKAGES + BEFORE + tail),
        Case(f"{name} of an empty package", PACKAGES + BARE + tail),
        Case(f"{name} of a copied package", PACKAGES + MIRROR + tail, expect=404),
        Case(f"{name} of an unknown package", PACKAGES + NONE + tail, expect=404),
        Case(
            f"{name}, somebody else's project",
            PACKAGES + OPEN + tail,
            who="stranger",
            expect=404,
        ),
        Case(f"{name}, default company", PACKAGES + FOREIGN + tail, who="clerk"),
        Case(
            f"{name}, foreign package, administrator",
            PACKAGES + FOREIGN + tail,
            who="admin",
        ),
        Case(
            f"{name} of an id that is none",
            PACKAGES + "nothing" + tail,
            expect=400,
            by="python",
        ),
    ]


def of_comparison(name: str, tail: str, **how: Any) -> list[Case]:
    return [
        Case(f"{name} of the comparison", COMPARISONS + COMPARED + tail, **how),
        Case(
            f"{name} of a copied comparison",
            COMPARISONS + COMPARED_MIRROR + tail,
            expect=404,
        ),
        Case(f"{name} of an unknown comparison", COMPARISONS + NONE + tail, expect=404),
        Case(
            f"{name}, somebody else's project",
            COMPARISONS + COMPARED + tail,
            who="stranger",
            expect=404,
        ),
        Case(
            f"{name}, default company",
            COMPARISONS + COMPARED_FOREIGN + tail,
            who="clerk",
        ),
        Case(
            f"{name} of an id that is none",
            COMPARISONS + "nothing" + tail,
            expect=400,
            by="python",
        ),
    ]


RFQS = API + "tenders/rfq/"
RFQ_LIST = RFQS + "?project_id={shared}"
BIDS = RFQS + "bids/?rfq_id="


def of_request(name: str, tail: str, **how: Any) -> list[Case]:
    """A route with the request in its path."""
    return [
        Case(f"{name} of the request", RFQS + RFQ_STRICT + tail, **how),
        Case(
            f"{name} of a partial request",
            RFQS + RFQ_OPEN + tail,
            expect=404 if "award" in tail else 200,
        ),
        Case(
            f"{name} of an empty request",
            RFQS + RFQ_EMPTY + tail,
            expect=404 if "award" in tail else 200,
        ),
        Case(
            f"{name} of an unknown request", RFQS + NONE + tail, expect=404, by="python"
        ),
        Case(
            f"{name}, somebody else's project",
            RFQS + RFQ_STRICT + tail,
            who="stranger",
            expect=404,
        ),
        Case(
            f"{name} without the permission",
            RFQS + RFQ_STRICT + tail,
            who="field_worker",
            expect=403,
        ),
        Case(f"{name} by a viewer", RFQS + RFQ_STRICT + tail, who="viewer"),
        Case(
            f"{name}, foreign request, administrator",
            RFQS + RFQ_FOREIGN + tail,
            who="admin",
            expect=404 if "award" in tail else 200,
        ),
    ]


REQUESTS = [
    Case(
        "requests",
        RFQ_LIST,
        check=lambda body: body["total"] == 3 and len(body["items"][2]["bids"]) == 6,
    ),
    Case(
        "requests by status",
        RFQ_LIST + "&status=draft",
        check=lambda body: body["total"] == 1,
    ),
    Case(
        "a page of requests",
        RFQ_LIST + "&limit=1&offset=2",
        check=lambda body: len(body["items"]) == 1,
    ),
    Case("too many requests", RFQ_LIST + "&limit=101", expect=422, by="python"),
    Case("requests without a project", RFQS, expect=422, by="python"),
    Case("requests, somebody else's project", RFQ_LIST, who="stranger", expect=404),
    Case("requests without the permission", RFQ_LIST, who="field_worker", expect=403),
    *of_request("request", ""),
    *of_request("scope", "/lines/"),
    *of_request("ranking", "/comparison/"),
    *of_request("award", "/award/"),
    Case("quotes", BIDS + RFQ_STRICT, check=lambda body: body["total"] == 6),
    Case(
        "a page of quotes",
        BIDS + RFQ_STRICT + "&limit=2&offset=1",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("quotes of an unknown request", BIDS + NONE, expect=404, by="python"),
    Case(
        "quotes, somebody else's project", BIDS + RFQ_STRICT, who="stranger", expect=404
    ),
    Case("quotes without a request", RFQS + "bids/", expect=422, by="python"),
    Case(
        "one quote",
        RFQS + "bids/" + QUOTE["b"],
        check=lambda body: body["exchange_rate"] == "1.05000001",
    ),
    Case("an unknown quote", RFQS + "bids/" + NONE, expect=404, by="python"),
    Case(
        "a quote, somebody else's project",
        RFQS + "bids/" + QUOTE["b"],
        who="stranger",
        expect=404,
    ),
]

PARITY = PACKAGES + PRICED + "/parity-analytics"
FIGURES = [
    *of_package("summary", "/analytics"),
    *of_package("parity", "/parity-analytics"),
    Case(
        "summary of uneven bids",
        PACKAGES + PRICED + "/analytics",
        check=lambda body: (
            body["excluded_off_currency"] == 2 and body["std_dev_total"] is not None
        ),
    ),
    Case(
        "parity of uneven bids",
        PARITY,
        check=lambda body: len(body["lines"]) == 4 and body["mixed_currency"],
    ),
    Case(
        "parity with tight thresholds",
        PARITY + "?unit_price_threshold_pct=0&high_dispersion_cv_pct=0.50",
    ),
    Case("parity with a narrow band", PARITY + "?sigma_threshold=0.5&top_drivers=1"),
    Case("parity with no band", PARITY + "?sigma_threshold=0"),
    *(
        Case(f"parity with {query}", f"{PARITY}?{query}", expect=422, by="python")
        for query in (
            "unit_price_threshold_pct=-1",
            "sigma_threshold=x",
            "top_drivers=0",
            "top_drivers=101",
        )
    ),
]

OLD_TENDER, OLD_RFQ, OLD_THEIRS = (ID.format(i) for i in range(901, 904))
RESOLVE = API + "tenders/resolve/?source_table={}&source_id={}"

EMPTY = [Case("no packages", SHARED, check=count(0))]
CASES = [
    Case(
        "newest first",
        SHARED,
        check=lambda body: (
            [item["code"] for item in body] == ["BP-3", "BP-2", "BP-1"]
            and body[2]["total_budget_estimate"] == "1234567890123456.78"
        ),
    ),
    Case("a page", MINE + "&limit=3&offset=2", check=count(3)),
    Case("the default page", MINE),
    Case("the largest page", MINE + "&limit=500"),
    Case("a page after the end", MINE + "&offset=1000000", check=count(0)),
    Case("by status", SHARED + "&status=published", check=count(1)),
    Case("by an empty status", SHARED + "&status=", check=count(0)),
    Case("by an unknown status", SHARED + "&status=x", check=count(0)),
    Case("German", SHARED, headers={"Accept-Language": "de"}),
    *(
        Case(f"packages with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=501", "offset=-1", "limit=x")
    ),
    Case("no project", PACKAGES, expect=422, by="python"),
    Case("one package", PACKAGES + OPEN),
    Case(
        "a package before the opening",
        PACKAGES + BEFORE,
        check=lambda body: body["cost_line_ids"] is None,
    ),
    Case("a copied package", PACKAGES + MIRROR, expect=404),
    Case("an unknown package", PACKAGES + NONE, expect=404),
    Case("a package of somebody else", PACKAGES + OPEN, who="stranger", expect=404),
    Case("a package of the default company", PACKAGES + FOREIGN, who="clerk"),
    Case(
        "a package id in capitals",
        PACKAGES + "7B1D0000-0000-4000-8000-000000000001",
        by="python",
    ),
    *of_package(
        "dashboard",
        "/dashboard",
        check=lambda body: (
            (
                body["invitations_count"],
                body["submissions_count"],
                body["declined_count"],
            )
            == (3, 3, 1)
            and (body["open_questions_count"], body["answered_questions_count"])
            == (2, 1)
        ),
    ),
    *of_package("board", "/qa-board", check=lambda body: len(body["entries"]) == 3),
    *(
        Case(
            f"board of bidder {letter}",
            f"{PACKAGES}{OPEN}/qa-board?bidder_id={who}",
            check=check,
        )
        for letter, who, check in (
            ("A", BIDDER_A, lambda body: len(body["entries"]) == 2),
            ("B", BIDDER_B, lambda body: len(body["entries"]) == 2),
            ("C", BIDDER_C, lambda body: len(body["entries"]) == 1),
        )
    ),
    Case(
        "board of a bidder that is none",
        PACKAGES + OPEN + "/qa-board?bidder_id=x",
        expect=422,
        by="python",
    ),
    *of_package(
        "comparison",
        "/comparison",
        check=lambda body: body["normalized_high"] == "1107.75",
    ),
    *of_package(
        "matrix",
        "/leveling-matrix",
        check=lambda body: (
            len(body["rows"]) == 3
            and len(body["bidder_ids"]) == 3
            and [cell["is_low"] for cell in body["rows"][0]["cells"]]
            == [True, True, False]
            and body["rows"][0]["cells"][2]["total_price"] == "0"
            and body["rows"][1]["unit_label"] == "cu ft"
        ),
    ),
    *under("lines", LINES, check=count(3)),
    *under("bidders", BIDDERS, check=count(4)),
    *under(
        "invitations",
        INVITATIONS,
        check=lambda body: len(body) == 3 and "token_hash" not in body[0],
    ),
    Case(
        "invitations by status", INVITATIONS + OPEN + "&status=declined", check=count(1)
    ),
    Case(
        "invitations by an empty status",
        INVITATIONS + OPEN + "&status=",
        check=count(0),
    ),
    *under("submissions", SUBMISSIONS, check=count(3)),
    *under("questions", QUESTIONS, check=count(3)),
    Case("prices of a submission", PRICES + SUB_A, check=count(4)),
    Case("prices before the opening", PRICES + SUB_BEFORE, check=count(1)),
    Case("prices of a submission without lines", PRICES + SUB_OUT, check=count(0)),
    Case("prices of a copied submission", PRICES + SUB_MIRROR, expect=404, by="python"),
    Case("prices of an unknown submission", PRICES + NONE, expect=404, by="python"),
    Case("prices, somebody else's project", PRICES + SUB_A, who="stranger", expect=404),
    Case(
        "prices without a submission",
        API + "submission-lines/",
        expect=422,
        by="python",
    ),
    *of_comparison(
        "plugs",
        "/plugs",
        check=lambda body: body["total"] == 2 and body["limit"] == 1000,
    ),
    Case(
        "a page of plugs",
        COMPARISONS + COMPARED + "/plugs?offset=1&limit=1",
        check=lambda b: len(b["items"]) == 1,
    ),
    Case(
        "plugs after the end",
        COMPARISONS + COMPARED + "/plugs?offset=9",
        check=lambda body: body["items"] == [],
    ),
    Case(
        "plugs with a bad limit",
        COMPARISONS + COMPARED + "/plugs?limit=5001",
        expect=422,
        by="python",
    ),
    *of_comparison(
        "table",
        "/leveling-table",
        check=lambda body: [row["rank"] for row in body["rows"]] == [1, 2],
    ),
    *FIGURES,
    *REQUESTS,
    Case(
        "an old tender package",
        RESOLVE.format("oe_tendering_package", OLD_TENDER),
        check=lambda b: b["source"] == "tendering",
    ),
    Case(
        "an old request",
        RESOLVE.format("oe_rfq_rfq", OLD_RFQ),
        check=lambda b: b["source"] == "native",
    ),
    Case(
        "an old package of another owner",
        RESOLVE.format("oe_rfq_rfq", OLD_THEIRS),
        who="stranger",
        expect=404,
    ),
    Case(
        "an old id nothing was copied from",
        RESOLVE.format("oe_rfq_rfq", ID.format(999)),
        expect=404,
        by="python",
    ),
    Case(
        "an old id of the other table",
        RESOLVE.format("oe_rfq_rfq", OLD_TENDER),
        expect=404,
        by="python",
    ),
    Case(
        "an unknown old table",
        RESOLVE.format("oe_boq_boq", OLD_TENDER),
        expect=422,
        by="python",
    ),
    Case(
        "no old id",
        API + "tenders/resolve/?source_table=oe_rfq_rfq",
        expect=422,
        by="python",
    ),
]
LARGE = [MINE + "&limit=500"]


# The writes. Their records are made when the comparison reaches this module and taken away when it
# leaves, so that no list of another case counts them.

APART = ID.format(800)
RECORD_PROJECTS = ("shared", "own", "company", "foreign", "archived")
KINDS = (
    "package",
    "line",
    "bidder",
    "invitation",
    "qa",
    "comparison",
    "award",
    "rejection",
)
#: Packages of the shared project in the states a change asks for.
STATES = {
    "w_published": "published",
    "w_open": "open",
    "w_closed": "closed",
    "w_awarded": "awarded",
}
STATES |= {"w_cancelled": "cancelled", "w_blank": "draft"}
#: Invitations of the open package.
INVITED = ("pending", "opened", "declined", "expired")
#: What a name stood for before this module took it.
BEFORE_US: dict[str, str | None] = {}

FORWARDS_MISSING = True


async def one_of_each(
    world: World, names: dict[str, str], project: str, number: int, status: str
) -> None:
    """A package with one record of every kind under it. The invitation has gone out."""
    ids = {kind: ID.format(8000 + number * 20 + at) for at, kind in enumerate(KINDS)}
    package, bidder = ids["package"], ids["bidder"]

    async def add(table: str, ident: str, **values: Any) -> None:
        await world.add(f"oe_bid_management_{table}", id=ident, **values)

    await add(
        "package",
        package,
        project_id=project,
        code=f"W-{number}",
        title="written",
        scope_description="",
        instructions_to_bidders="",
        currency="" if names["package"] == "w_blank" else "EUR",
        total_budget_estimate=Decimal("10.00"),
        status=status,
        confidentiality_level="limited",
        package_type="subcontract",
        metadata=json.dumps({"b": 1, "a": "Süd"}),
    )
    row = {"package_id": package, "code": "01", "description": "line", "unit": "m2"}
    flags = {"order_index": 1, "alternative_allowed": False, "is_mandatory": True}
    await add("line_item", ids["line"], quantity=Decimal(1), **row, **flags)
    row = {
        "company_name": "Bau",
        "contact_name": "",
        "contact_email": "",
        "contact_phone": "",
        "country": "DE",
    }
    await add("bidder", bidder, package_id=package, status="active", notes="", **row)
    row = {
        "invitee_email": "a@bid.test",
        "invitee_company_name": "Firm",
        "status": "sent",
        "sent_at": "2026-04-01",
    }
    await add("invitation", ids["invitation"], package_id=package, **row)
    row = {"question": "when?", "asked_by_email": "", "answer": "", "is_public": False}
    await add(
        "qa",
        ids["qa"],
        package_id=package,
        visible_to_bidder_ids=json.dumps(["x"]),
        **row,
    )
    row = {
        "normalized_low": Decimal(0),
        "normalized_high": Decimal(0),
        "technical_scoring_rule": "{}",
    }
    weights = {
        "commercial_weight_pct": 70,
        "technical_weight_pct": 30,
        "recommended_reason": "",
    }
    await add("comparison", ids["comparison"], package_id=package, **row, **weights)
    row = {
        "awarded_amount": Decimal("5.00"),
        "currency": "EUR",
        "decision_summary": "",
        "contract_template_ref": "",
    }
    await add(
        "award", ids["award"], package_id=package, awarded_bidder_id=bidder, **row
    )
    row = {"rejection_code": "other", "rejection_reason": ""}
    await add(
        "rejection", ids["rejection"], package_id=package, bidder_id=bidder, **row
    )
    for kind, ident in ids.items():
        name = names[kind]
        BEFORE_US.setdefault(name, world.objects.get(name))
        world.objects[name] = ident


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects.pop("shared")
    for number, project in enumerate(RECORD_PROJECTS):
        names = {kind: f"{kind}_id_{project}" for kind in KINDS}
        of = APART if project == "shared" else world.projects[project]
        await one_of_each(world, names, of, number, "draft")
        names = {kind: f"open_{kind}_id_{project}" for kind in KINDS} | {
            "package": f"open_id_{project}"
        }
        await one_of_each(world, names, of, 40 + number, "open")
    for number, (state, status) in enumerate(STATES.items(), len(RECORD_PROJECTS)):
        names = {kind: f"{state}_{kind}" for kind in KINDS} | {"package": state}
        await one_of_each(world, names, APART, number, status)
    for number, status in enumerate(INVITED):
        ident = ID.format(8900 + number)
        row = {
            "invitee_email": "b@bid.test",
            "invitee_company_name": "",
            "status": status,
        }
        await world.add(
            "oe_bid_management_invitation",
            id=ident,
            package_id=world.objects["w_open"],
            **row,
        )
        world.objects[f"invitation_{status}"] = ident

    await one_bid(world, "id_shared", 8960, "draft")
    await one_bid(world, "w_awarded", 8970, "awarded")


async def one_bid(world: World, suffix: str, number: int, status: str) -> None:
    """A package of its own with a bid and one price, so no other case's rows hang on it."""
    package, bidder, line, invitation, bid, price = (
        ID.format(number + at) for at in range(6)
    )
    add = world.add
    await add(
        "oe_bid_management_package",
        id=package,
        project_id=APART,
        code=f"W-{number}",
        title="priced",
        scope_description="",
        instructions_to_bidders="",
        currency="EUR",
        total_budget_estimate=Decimal("10.00"),
        status=status,
        confidentiality_level="limited",
        package_type="subcontract",
        metadata="{}",
    )
    row = {
        "company_name": "Bau",
        "contact_name": "",
        "contact_email": "",
        "contact_phone": "",
        "country": "DE",
    }
    await add(
        "oe_bid_management_bidder",
        id=bidder,
        package_id=package,
        status="active",
        notes="",
        **row,
    )
    row = {
        "code": "01",
        "description": "line",
        "unit": "m2",
        "quantity": Decimal(1),
        "order_index": 1,
    }
    flags = {"alternative_allowed": False, "is_mandatory": True}
    await add(
        "oe_bid_management_line_item", id=line, package_id=package, **row, **flags
    )
    row = {
        "invitee_email": "c@bid.test",
        "invitee_company_name": "Firm",
        "status": "submitted",
    }
    await add("oe_bid_management_invitation", id=invitation, package_id=package, **row)
    await add(
        "oe_bid_management_submission",
        id=bid,
        invitation_id=invitation,
        bidder_id=bidder,
        total_amount=Decimal("20.00"),
        currency="EUR",
        notes_to_owner="",
        exclusions="[]",
        qualifications="[]",
        is_valid=True,
        envelope_payload=json.dumps({"b": 1, "a": "Süd"}),
    )
    await add(
        "oe_bid_management_submission_line",
        id=price,
        submission_id=bid,
        line_item_id=line,
        unit_price=Decimal("2.5"),
        quantity_priced=Decimal("1.5"),
        total_price=Decimal("3.75"),
        alternative_description="",
        comment="",
    )
    for kind, ident in (("bid", bid), ("price", price), ("bid_line", line)):
        name = f"{kind}_{suffix}"
        BEFORE_US.setdefault(name, world.objects.get(name))
        world.objects[name] = ident


async def leave(world: World) -> None:
    await world.db.execute(
        "DELETE FROM oe_bid_management_package WHERE id::text LIKE '7b1d0000-0000-4000-8000-00000000%' AND code LIKE 'W-%'"
    )
    await world.clear_apart(APART, "oe_bid_management_package")
    for name, value in BEFORE_US.items():
        if value is None:
            world.objects.pop(name, None)
        else:
            world.objects[name] = value
    BEFORE_US.clear()


ITEM = API + "bid-package-line-items/{line_id}"
BIDDER = API + "bidders/{bidder_id}"
INVITE = API + "invitations/{invitation_id}"
INVITING = API + "invitations/"
ASKING = API + "q-and-a/"
ASKED = ASKING + "{qa_id}"
WEIGHED = COMPARISONS + "{comparison_id}"
AWARDED = API + "awards/{award_id}"
REJECTED = API + "rejections/{rejection_id}"
ONE = PACKAGES + "{package_id}"

RECORDS = {
    f"{method} {path}": True
    for method, path in (
        ("DELETE", ONE),
        ("POST", ONE + "/publish"),
        ("POST", ONE + "/close"),
        ("POST", ONE + "/cancel"),
        ("DELETE", ITEM),
        ("DELETE", BIDDER),
        ("POST", INVITING),
        ("DELETE", INVITE),
        ("POST", INVITE + "/resend"),
        ("POST", INVITE + "/mark-opened"),
        ("POST", INVITE + "/decline"),
        ("POST", ASKING),
        ("PATCH", ASKED),
        ("DELETE", ASKED),
        ("POST", ASKED + "/answer"),
        ("PATCH", WEIGHED),
        ("DELETE", WEIGHED),
        ("PATCH", AWARDED),
        ("PATCH", REJECTED),
        ("DELETE", REJECTED),
    )
}
# Only an open package closes.
RECORDS[f"POST {ONE}/close"] = "open_id"
BODY = {
    f"POST {INVITING}": {"package_id": "{package_id}", "invitee_email": "new@bid.test"},
    f"POST {ASKING}": {"package_id": "{package_id}", "question": "Which concrete?"},
    f"PATCH {ASKED}": {"question": "Which steel?"},
    f"POST {ASKED}/answer": {"answer": "C30/37"},
    f"PATCH {WEIGHED}": {"commercial_weight_pct": 60, "technical_weight_pct": 40},
    f"PATCH {AWARDED}": {"decision_summary": "lowest"},
    f"PATCH {REJECTED}": {"rejection_code": "price"},
}


def at(path: str, ident: str) -> str:
    """The path of one seeded record."""
    return re.sub(r"{\w+}", "{" + ident + "}", path)


def send(name: str, method: str, path: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    if expect >= 400 or (expect == 0 and not how.get("together")):
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, **how)


def gone(name: str, path: str, record: str) -> list[Case]:
    """What every change of a record refuses. The body is the good one of the route."""
    method, _, route = name.partition(" ")
    body = BODY.get(f"{method} {path}")
    label = route
    mine = at(path, f"{record}_id_shared")
    return [
        send(
            f"{label}: unknown",
            method,
            at(path, "nowhere"),
            404,
            by="python",
            body=body,
        ),
        send(
            f"{label}: unknown, German",
            method,
            at(path, "nowhere"),
            404,
            by="python",
            body=body,
            headers={"Accept-Language": "de"},
        ),
        send(
            f"{label}: somebody else's",
            method,
            at(path, f"{record}_id_foreign"),
            404,
            who="stranger",
            body=body,
        ),
        send(f"{label}: without the right", method, mine, 403, who="viewer", body=body),
    ]


def taken(label: str, path: str, record: str, decided: bool = True) -> list[Case]:
    """A removal: once, twice, four at once and, where the package decides, after the decision."""
    mine = at(path, f"{record}_id_shared")
    cases = [
        send(f"{label}: removed", "DELETE", mine, 204),
        send(f"{label}: removed twice", "DELETE", mine, 204, again=404),
        send(
            f"{label}: removed four times at once",
            "DELETE",
            mine,
            0,
            together=4,
            statuses=(204, 404),
        ),
    ]
    if decided:
        for state in ("w_awarded", "w_cancelled"):
            where = at(path, f"{state}_{record}")
            cases.append(send(f"{label}: of a {state} package", "DELETE", where, 409))
        where = at(path, f"w_awarded_{record}")
        cases.append(
            send(
                f"{label}: decided, German",
                "DELETE",
                where,
                409,
                headers={"Accept-Language": "de"},
            )
        )
    return cases


def state_of(name: str) -> str:
    return PACKAGES + "{" + name + "}"


TWICE = {"UPDATE oe_bid_management_package": 2}
ONCE = {"UPDATE oe_bid_management_package": 1}
MINE_PACKAGE = state_of("package_id_shared")

PACKAGE_WRITES = [
    send(
        "close an open package",
        "POST",
        state_of("w_open") + "/close",
        leaves=TWICE,
        check=lambda body: (
            body["status"] == "closed" and body["closed_at"].endswith("+00:00")
        ),
    ),
    *(
        send(f"close from {state}", "POST", state_of(state) + "/close", 409)
        for state in (
            "w_published",
            "w_closed",
            "w_awarded",
            "w_cancelled",
            "package_id_shared",
        )
    ),
    send(
        "close from a draft, German",
        "POST",
        MINE_PACKAGE + "/close",
        409,
        headers={"Accept-Language": "de"},
    ),
    send(
        "close an unknown package",
        "POST",
        state_of("nowhere") + "/close",
        404,
        by="python",
    ),
    send(
        "close a copied package", "POST", PACKAGES + MIRROR + "/close", 404, by="python"
    ),
    send(
        "close, somebody else's",
        "POST",
        state_of("package_id_foreign") + "/close",
        404,
        who="stranger",
    ),
    send(
        "close without the right",
        "POST",
        state_of("w_open") + "/close",
        403,
        who="viewer",
    ),
    send("close twice", "POST", state_of("w_open") + "/close", again=409),
    send(
        "close four at once",
        "POST",
        state_of("w_open") + "/close",
        0,
        together=4,
        statuses=(200, 409),
    ),
    send(
        "publish",
        "POST",
        MINE_PACKAGE + "/publish",
        check=lambda body: body["status"] == "published" and body["published_at"],
    ),
    send("publish without a currency", "POST", state_of("w_blank") + "/publish", 409),
    send(
        "publish without a currency, German",
        "POST",
        state_of("w_blank") + "/publish",
        409,
        headers={"Accept-Language": "de"},
    ),
    send(
        "publish a published package", "POST", state_of("w_published") + "/publish", 409
    ),
    send("publish an awarded package", "POST", state_of("w_awarded") + "/publish", 409),
    send(
        "publish a copied package",
        "POST",
        PACKAGES + MIRROR + "/publish",
        404,
        by="python",
    ),
    send("publish twice", "POST", MINE_PACKAGE + "/publish", again=409),
    send(
        "publish four at once",
        "POST",
        MINE_PACKAGE + "/publish",
        0,
        together=4,
        statuses=(200, 409),
        python_repeats=True,
    ),
    send("cancel without a reason", "POST", MINE_PACKAGE + "/cancel", leaves=ONCE),
    send(
        "cancel with a reason",
        "POST",
        MINE_PACKAGE + "/cancel?reason=zu%20teuer%20%C3%BC",
        leaves=TWICE,
        check=lambda body: (
            body["metadata"] == {"b": 1, "a": "Süd", "cancel_reason": "zu teuer ü"}
        ),
    ),
    *(
        send(f"cancel a {state} package", "POST", state_of(state) + "/cancel?reason=x")
        for state in ("w_published", "w_open", "w_closed")
    ),
    send("cancel an awarded package", "POST", state_of("w_awarded") + "/cancel", 409),
    send(
        "cancel a cancelled package",
        "POST",
        state_of("w_cancelled") + "/cancel?reason=x",
        409,
    ),
    send("cancel twice", "POST", MINE_PACKAGE + "/cancel", again=409),
    send(
        "cancel four at once",
        "POST",
        MINE_PACKAGE + "/cancel",
        0,
        together=4,
        statuses=(200, 409),
    ),
    send("delete a package", "DELETE", MINE_PACKAGE, 204),
    send("delete a closed package", "DELETE", state_of("w_closed"), 204),
    send("delete an awarded package", "DELETE", state_of("w_awarded"), 409),
    send(
        "delete a cancelled package, German",
        "DELETE",
        state_of("w_cancelled"),
        409,
        headers={"Accept-Language": "de"},
    ),
    send("delete an unknown package", "DELETE", state_of("nowhere"), 404, by="python"),
    send("delete a copied package", "DELETE", PACKAGES + MIRROR, 404, by="python"),
    send(
        "delete, somebody else's",
        "DELETE",
        state_of("package_id_foreign"),
        404,
        who="stranger",
    ),
    send("delete without the right", "DELETE", MINE_PACKAGE, 403, who="ann"),
    send("delete a package twice", "DELETE", MINE_PACKAGE, 204, again=404),
    send(
        "delete a package four times",
        "DELETE",
        MINE_PACKAGE,
        0,
        together=4,
        statuses=(204, 404),
    ),
]

INVITE_MINE = at(INVITE, "invitation_id_shared")
INVITATION_WRITES = [
    send(
        "invite with every field",
        "POST",
        INVITING,
        201,
        body={
            "package_id": "{package_id_shared}",
            "bidder_ref_id": "{bidder_id_shared}",
            "invitee_email": "  ü@bid.test ",
            "invitee_company_name": " Müller Bau ",
            "status": "opened",
        },
        leaves={"INSERT oe_bid_management_invitation": 1},
    ),
    send(
        "invite with defaults",
        "POST",
        INVITING,
        201,
        body={
            "package_id": "{package_id_shared}",
            "invitee_email": "x",
            "bidder_ref_id": None,
        },
        check=lambda body: body["status"] == "pending" and body["sent_at"] is None,
    ),
    *(
        send(
            f"invite to a {state} package",
            "POST",
            INVITING,
            409,
            body={"package_id": "{" + state + "}", "invitee_email": "x@y"},
        )
        for state in ("w_awarded", "w_cancelled")
    ),
    send(
        "invite to a copied package",
        "POST",
        INVITING,
        404,
        by="python",
        body={"package_id": MIRROR, "invitee_email": "x@y"},
    ),
    send(
        "invite to an unknown package",
        "POST",
        INVITING,
        404,
        by="python",
        body={"package_id": NONE, "invitee_email": "x@y"},
    ),
    send(
        "invite to somebody else's",
        "POST",
        INVITING,
        404,
        who="stranger",
        body={"package_id": "{package_id_foreign}", "invitee_email": "x@y"},
    ),
    *(
        send(
            f"invite: {label}",
            "POST",
            INVITING,
            422,
            by="python",
            body={
                "package_id": "{package_id_shared}",
                "invitee_email": "x@y",
                **values,
            },
        )
        for label, values in {
            "no address": {"invitee_email": "   "},
            "a long address": {"invitee_email": "x" * 256},
            "no such state": {"status": "lost"},
            "a null state": {"status": None},
        }.items()
    ),
    send(
        "invite twice",
        "POST",
        INVITING,
        201,
        again=201,
        body={"package_id": "{package_id_shared}", "invitee_email": "x@y"},
    ),
    send(
        "invite four at once",
        "POST",
        INVITING,
        201,
        together=4,
        body={"package_id": "{package_id_shared}", "invitee_email": "x@y"},
    ),
    *taken("invitation", INVITE, "invitation"),
    *gone("DELETE invitation", INVITE, "invitation"),
    send(
        "remove a copied invitation",
        "DELETE",
        API + "invitations/" + INVITE_MIRROR,
        404,
        by="python",
    ),
    *(
        case
        for action in ("resend", "mark-opened", "decline")
        for case in (
            send(f"{action}: sent", "POST", f"{INVITE_MINE}/{action}"),
            send(
                f"{action}: unknown",
                "POST",
                at(INVITE, "nowhere") + f"/{action}",
                404,
                by="python",
            ),
            send(
                f"{action}: somebody else's",
                "POST",
                at(INVITE, "invitation_id_foreign") + f"/{action}",
                404,
                who="stranger",
            ),
            send(
                f"{action}: without the right",
                "POST",
                f"{INVITE_MINE}/{action}",
                403,
                who="viewer",
            ),
            send(
                f"{action}: copied",
                "POST",
                API + f"invitations/{INVITE_MIRROR}/{action}",
                404,
                by="python",
            ),
            send(
                f"{action}: four at once",
                "POST",
                f"{INVITE_MINE}/{action}",
                0,
                together=4,
                statuses=(200, 409),
            )
            if action == "decline"
            else send(
                f"{action}: four at once", "POST", f"{INVITE_MINE}/{action}", together=4
            ),
            send(
                f"{action}: of an awarded package",
                "POST",
                at(INVITE, "w_awarded_invitation") + f"/{action}",
            ),
        )
    ),
    *(
        send(
            f"resend: {state}",
            "POST",
            at(INVITE, f"invitation_{state}") + "/resend",
            check=lambda body, state=state: (
                body["status"] == ("sent" if state == "pending" else state)
            ),
        )
        for state in INVITED
    ),
    *(
        send(
            f"mark opened: {state}",
            "POST",
            at(INVITE, f"invitation_{state}") + "/mark-opened",
            leaves={},
        )
        for state in INVITED
    ),
    *(
        send(
            f"decline: {state}",
            "POST",
            at(INVITE, f"invitation_{state}") + "/decline",
            409,
        )
        for state in ("pending", "declined", "expired")
    ),
    send(
        "decline: opened, with a reason",
        "POST",
        at(INVITE, "invitation_opened") + "/decline?reason=keine%20Zeit%20%C3%BC",
        check=lambda body: body["decline_reason"] == "keine Zeit ü",
    ),
    send(
        "decline: pending, German",
        "POST",
        at(INVITE, "invitation_pending") + "/decline",
        409,
        headers={"Accept-Language": "de"},
    ),
    send("decline twice", "POST", f"{INVITE_MINE}/decline", again=409),
]

QA_MINE = at(ASKED, "qa_id_shared")


def ask_(
    name: str, expect: int = 201, of: str = "{package_id_shared}", **how: Any
) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    case = {key: how.pop(key) for key in keys if key in how}
    return send(
        name,
        "POST",
        ASKING,
        expect,
        body={"package_id": of, "question": "why?", **how},
        **case,
    )


def reword(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(name, "PATCH", QA_MINE, expect, body=body, **how)


def reply_(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(name, "POST", QA_MINE + "/answer", expect, body=body, **how)


CHANGED_QA = {"UPDATE oe_bid_management_qa": 1}
QA_WRITES = [
    ask_(
        "ask with every field",
        bidder_id="{bidder_id_shared}",
        question="  Wann? \u00a0",
        asked_at="2026-01-01",
        asked_by_email=" a@b ",
        is_public=True,
        visible_to_bidder_ids=[" {bidder_id_shared} ", "ü"],
        leaves={"INSERT oe_bid_management_qa": 1},
    ),
    ask_("ask with nulls", bidder_id=None, asked_at=None),
    ask_(
        "ask with an empty time",
        asked_at="",
        check=lambda body: body["asked_at"].endswith("+00:00"),
    ),
    ask_("ask for a bidder of another package", 404, bidder_id="{w_open_bidder}"),
    ask_("ask for an unknown bidder", 404, bidder_id=NONE),
    ask_(
        "ask for an unknown bidder, German",
        404,
        bidder_id=NONE,
        headers={"Accept-Language": "de"},
    ),
    ask_("ask on an awarded package", of="{w_awarded}"),
    ask_("ask on a copied package", 404, of=MIRROR, by="python"),
    ask_("ask on an unknown package", 404, of=NONE, by="python"),
    ask_("ask on somebody else's", 404, of="{package_id_foreign}", who="stranger"),
    ask_("ask without the right", 403, who="viewer"),
    ask_("ask nothing", 422, question="  ", by="python"),
    ask_("ask with a flag that is a word", 201, is_public="yes", by="python"),
    ask_("ask with a long time", 422, asked_at="x" * 41, by="python"),
    ask_("ask twice", again=201),
    ask_("ask four at once", together=4),
    reword(
        "reword every field",
        {
            "question": " q ",
            "answer": "a",
            "is_public": True,
            "visible_to_bidder_ids": ["1", "2"],
        },
        leaves=CHANGED_QA,
    ),
    reword("reword to the same", {"question": "when?"}, leaves=CHANGED_QA),
    reword("reword nothing", {}, leaves={}),
    reword("reword with a null answer", {"answer": None}, 0, by="python"),
    reword("reword with a number", {"question": 5}, 422, by="python"),
    reword("reworded twice", {"answer": "x"}, again=200),
    reword("reworded four at once", {"answer": "x"}, together=4),
    reply_(
        "answer",
        {"answer": " Ja "},
        leaves=CHANGED_QA,
        check=lambda body: body["answer"] == "Ja" and body["answered_by"] is None,
    ),
    reply_(
        "answer with every field",
        {
            "answer": "a",
            "answered_by": "QS",
            "is_public": True,
            "visible_to_bidder_ids": ["y"],
        },
    ),
    reply_(
        "answer with the same list", {"answer": "a", "visible_to_bidder_ids": ["x"]}
    ),
    reply_(
        "answer with nulls",
        {
            "answer": "a",
            "answered_by": None,
            "is_public": None,
            "visible_to_bidder_ids": None,
        },
    ),
    reply_("answer with nothing", {"answer": " "}, 422, by="python"),
    reply_(
        "answer with a long name",
        {"answer": "a", "answered_by": "x" * 37},
        422,
        by="python",
    ),
    reply_("answered twice", {"answer": "a"}, again=200),
    reply_("answered four at once", {"answer": "a"}, together=4),
    *gone("PATCH question", ASKED, "qa"),
    *gone("DELETE question", ASKED, "qa"),
    send(
        "answer an unknown question",
        "POST",
        at(ASKED, "nowhere") + "/answer",
        404,
        by="python",
        body={"answer": "a"},
    ),
    send(
        "answer, somebody else's",
        "POST",
        at(ASKED, "qa_id_foreign") + "/answer",
        404,
        who="stranger",
        body={"answer": "a"},
    ),
    *taken("question", ASKED, "qa", decided=False),
    send(
        "remove a question of an awarded package",
        "DELETE",
        at(ASKED, "w_awarded_qa"),
        204,
    ),
]


def weigh(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(
        name, "PATCH", at(WEIGHED, "comparison_id_shared"), expect, body=body, **how
    )


def award_(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(name, "PATCH", at(AWARDED, "award_id_shared"), expect, body=body, **how)


def refuse_(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(
        name, "PATCH", at(REJECTED, "rejection_id_shared"), expect, body=body, **how
    )


CHANGED_WEIGHTS = {"UPDATE oe_bid_management_comparison": 1}
CHANGED_AWARD = {"UPDATE oe_bid_management_award": 1}
CHANGED_REFUSAL = {"UPDATE oe_bid_management_rejection": 1}
OTHER_WRITES = [
    weigh(
        "weigh with every field",
        {
            "technical_scoring_rule": {"z": 1, "a": {"ü": [1.5, None]}},
            "commercial_weight_pct": 100,
            "technical_weight_pct": 0,
            "recommended_bidder_id": "{bidder_id_shared}",
            "recommended_reason": " best ",
        },
        leaves=CHANGED_WEIGHTS,
    ),
    weigh(
        "weigh one side that fits",
        {"commercial_weight_pct": 70},
        leaves=CHANGED_WEIGHTS,
    ),
    weigh("weigh one side that does not", {"commercial_weight_pct": 71}, 422),
    weigh(
        "weigh the other side, German",
        {"technical_weight_pct": 0},
        422,
        headers={"Accept-Language": "de"},
    ),
    weigh(
        "weigh two that do not add up",
        {"commercial_weight_pct": 1, "technical_weight_pct": 2},
        422,
        by="python",
    ),
    weigh("weigh out of range", {"commercial_weight_pct": 101}, 422, by="python"),
    weigh("weigh with a null", {"recommended_reason": None}, 0, by="python"),
    weigh("recommend nobody", {"recommended_bidder_id": None}),
    weigh(
        "recommend an unknown bidder", {"recommended_bidder_id": NONE}, 0, by="python"
    ),
    weigh("weigh nothing", {}, leaves={}),
    weigh("weighed twice", {"recommended_reason": "x"}, again=200),
    weigh("weighed four at once", {"recommended_reason": "x"}, together=4),
    *gone("PATCH comparison", WEIGHED, "comparison"),
    *gone("DELETE comparison", WEIGHED, "comparison"),
    send(
        "remove a copied comparison",
        "DELETE",
        COMPARISONS + COMPARED_MIRROR,
        404,
        by="python",
    ),
    *taken("comparison", WEIGHED, "comparison", decided=False),
    award_(
        "change every field of an award",
        {
            "awarded_amount": "1234567890123.455",
            "currency": " chf ",
            "decision_summary": "why",
            "decision_signed_by": "QS",
            "decision_signed_at": "2026-05-05",
            "contract_template_ref": "T-1",
            "notified_others_at": "2026-05-06",
        },
        leaves=CHANGED_AWARD,
    ),
    award_("an amount with more digits", {"awarded_amount": 0.005}),
    award_(
        "an amount as sent",
        {"awarded_amount": "7.1"},
        check=lambda body: body["awarded_amount"] == "7.10",
    ),
    award_("a negative amount", {"awarded_amount": -3}),
    award_(
        "an amount too large", {"awarded_amount": "10000000000000000"}, 422, by="python"
    ),
    award_("a null amount", {"awarded_amount": None}, 0, by="python"),
    award_(
        "an award with nulls",
        {
            "decision_signed_by": None,
            "decision_signed_at": None,
            "notified_others_at": None,
        },
    ),
    award_("a long currency", {"currency": "x" * 11}, 422, by="python"),
    award_("change nothing of an award", {}, leaves={}),
    award_("award changed twice", {"currency": "EUR"}, again=200),
    award_("award changed four at once", {"currency": "EUR"}, together=4),
    *gone("PATCH award", AWARDED, "award"),
    refuse_(
        "change every field of a rejection",
        {
            "rejection_code": "scope",
            "rejection_reason": " zu teuer ",
            "notified_at": "2026-05-05",
        },
        leaves=CHANGED_REFUSAL,
    ),
    refuse_("a rejection not yet told", {"notified_at": None}),
    refuse_("no such code", {"rejection_code": "luck"}, 422, by="python"),
    refuse_("a null reason", {"rejection_reason": None}, 0, by="python"),
    refuse_("change nothing of a rejection", {}, leaves={}),
    refuse_("rejection changed twice", {"rejection_reason": "x"}, again=200),
    refuse_("rejection changed four at once", {"rejection_reason": "x"}, together=4),
    *gone("PATCH rejection", REJECTED, "rejection"),
    *gone("DELETE rejection", REJECTED, "rejection"),
    *taken("rejection", REJECTED, "rejection", decided=False),
    *gone("DELETE line", ITEM, "line"),
    *taken("line", ITEM, "line"),
    *gone("DELETE bidder", BIDDER, "bidder"),
    *taken("bidder", BIDDER, "bidder"),
]

CASES += [*PACKAGE_WRITES, *INVITATION_WRITES, *QA_WRITES, *OTHER_WRITES]


# -- packages, lines, bidders, bids and the sheet ------------------------------

PACKAGED = "oe_bid_management_package"
LINED = "oe_bid_management_line_item"
FIRMS = "oe_bid_management_bidder"
INVITED_TO = "oe_bid_management_invitation"
BID_ROWS = "oe_bid_management_submission"
PRICE_ROWS = "oe_bid_management_submission_line"
SHEETS = "oe_bid_management_comparison"
LINES_URL = API + "bid-package-line-items/"
FIRMS_URL = API + "bidders/"
BID_ONE = API + "submissions/{bid_id_shared}"
PRICE_URL = API + "submission-lines/"
PRICE_ONE = PRICE_URL + "{price_id_shared}"
OF_MINE = "{package_id_shared}"


def made(table: str, count: int = 1) -> dict[str, int]:
    return {f"INSERT {table}": count}


def touched(table: str) -> dict[str, int]:
    return {f"UPDATE {table}": 1}


def post_(name: str, url: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return send(name, "POST", url, expect, body=body, **how)


def patch_(name: str, url: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return send(name, "PATCH", url, expect, body=body, **how)


def refusals(label: str, method: str, url: str, unknown: str, body: Any) -> list[Case]:
    return [
        send(f"{label}: unknown", method, unknown, 404, by="python", body=body),
        send(
            f"{label}: unknown, German",
            method,
            unknown,
            404,
            by="python",
            body=body,
            headers={"Accept-Language": "de"},
        ),
        send(f"{label}: by a stranger", method, url, 404, who="stranger", body=body),
        send(f"{label}: without the right", method, url, 403, who="viewer", body=body),
    ]


def package_cases() -> list[Case]:
    new = {"project_id": "{shared}", "code": " NEW-1 ", "currency": " eur "}
    full = new | {
        "title": "Los 2",
        "scope_description": "Ü",
        "instructions_to_bidders": "x",
        "submission_deadline": "2026-07-01",
        "decision_due_by": None,
        "total_budget_estimate": "12.5",
        "status": "published",
        "confidentiality_level": "public",
        "package_type": "supply",
        "metadata": {"z": 1, "a": [None]},
        "boq_id": NONE,
        "legal_entity_id": NONE,
        "cost_line_ids": [" a "],
        "evaluation_method": "best_value",
        "require_full_scope": True,
    }
    one = PACKAGES + OF_MINE
    change = {
        "title": " Neu ",
        "scope_description": "s",
        "currency": "chf",
        "total_budget_estimate": "0.005",
        "package_type": "supply",
        "metadata": {"c": 2, "a": "x"},
        "cost_line_ids": None,
        "status": "draft",
        "require_full_scope": None,
        "submission_deadline": "2026-08-01",
    }
    url = PACKAGES
    return [
        post_("new package, short", url, new, leaves=made(PACKAGED)),
        post_("new package, every field", url, full, leaves=made(PACKAGED)),
        post_("new package twice", url, new, again=409, leaves=made(PACKAGED)),
        post_(
            "new package four at once",
            url,
            new,
            together=4,
            statuses=(201, 409),
            leaves=made(PACKAGED),
        ),
        post_("new package, code taken", url, new | {"code": "W-0"}, 409, by="python"),
        post_(
            "new package, unknown tender",
            url,
            new | {"tender_id": NONE},
            404,
            by="python",
        ),
        post_(
            "new package, too many places",
            url,
            new | {"total_budget_estimate": "1.005"},
        ),
        post_(
            "new package, no currency",
            url,
            {"project_id": "{shared}", "code": "N"},
            422,
            by="python",
        ),
        post_(
            "new package, budget beyond the column",
            url,
            new | {"total_budget_estimate": "1e16"},
            422,
            by="python",
        ),
        post_("new package without the right", url, new, 403, who="viewer"),
        post_(
            "new package in a foreign project",
            url,
            new | {"project_id": "{foreign}"},
            404,
            who="stranger",
        ),
        patch_("change a package", one, change, leaves=touched(PACKAGED)),
        patch_("change a package twice", one, change, again=200),
        patch_("change a package four at once", one, change, together=4),
        patch_("change nothing of a package", one, {"status": "draft"}, leaves={}),
        patch_(
            "move a package by editing it", one, {"status": "open"}, 409, by="python"
        ),
        patch_("empty currency", one, {"currency": " "}, 422, by="python"),
        patch_("unknown tender", one, {"tender_id": NONE}, 404, by="python"),
        patch_(
            "another type after award",
            PACKAGES + "{w_awarded}",
            {"package_type": "supply"},
            409,
        ),
        patch_("a copied package", PACKAGES + MIRROR, {"title": "x"}, 404, by="python"),
        *refusals("change a package", "PATCH", one, PACKAGES + NONE, {"title": "x"}),
    ]


def line_cases() -> list[Case]:
    new = {
        "package_id": OF_MINE,
        "code": " 02 ",
        "description": "d",
        "unit": "m3",
        "quantity": "1.23456",
    }
    short = {"package_id": OF_MINE}
    bulk = PACKAGES + OF_MINE + "/lines/bulk"
    one = LINES_URL + "{line_id_shared}"
    items = {
        "items": [new | {"parent_line_id": "{line_id_shared}", "order_index": 5}, short]
    }
    change = {
        "code": "9",
        "description": " y ",
        "unit": "h",
        "quantity": "7",
        "alternative_allowed": True,
        "order_index": -1,
        "parent_line_id": None,
        "spec_attachment_url": " u ",
        "is_mandatory": False,
        "boq_position_id": None,
    }
    return [
        post_("new line", LINES_URL, new, leaves=made(LINED)),
        post_("new line, short", LINES_URL, short, leaves=made(LINED)),
        post_("new line twice", LINES_URL, new, again=201),
        post_("new line four at once", LINES_URL, new, together=4),
        post_(
            "new line of a bill position",
            LINES_URL,
            new | {"boq_position_id": NONE},
            400,
            by="python",
        ),
        post_("new line, awarded", LINES_URL, {"package_id": "{w_awarded}"}, 409),
        post_(
            "new line, unknown package",
            LINES_URL,
            {"package_id": NONE},
            404,
            by="python",
        ),
        post_("new line without the right", LINES_URL, new, 403, who="viewer"),
        post_("new line by a stranger", LINES_URL, new, 404, who="stranger"),
        post_("lines in bulk", bulk, items, 200, leaves=made(LINED, 2)),
        post_("no lines in bulk", bulk, {"items": []}, 200, leaves={}),
        post_("lines in bulk twice", bulk, items, 200, again=200),
        post_("lines in bulk four at once", bulk, items, 200, together=4),
        post_(
            "lines in bulk, cancelled",
            PACKAGES + "{w_cancelled}/lines/bulk",
            items,
            409,
        ),
        *refusals(
            "lines in bulk", "POST", bulk, PACKAGES + NONE + "/lines/bulk", items
        ),
        patch_("change a line", one, change, leaves=touched(LINED)),
        patch_("change a line twice", one, change, again=200),
        patch_("change a line four at once", one, change, together=4),
        patch_("change nothing of a line", one, {}, leaves={}),
        patch_(
            "a line of an awarded package",
            LINES_URL + "{w_awarded_line}",
            {"code": "x"},
            409,
        ),
        *refusals("change a line", "PATCH", one, LINES_URL + NONE, {"code": "x"}),
    ]


def firm_cases() -> list[Case]:
    new = {"package_id": OF_MINE, "company_name": " Neu AG "}
    full = new | {
        "contact_name": "A",
        "contact_email": "a@b.test",
        "contact_phone": "1",
        "country": "CH",
        "status": "withdrawn",
        "notes": "n",
        "subcontractor_id": None,
        "contact_id": None,
    }
    one = FIRMS_URL + "{bidder_id_shared}"
    change = {
        "company_name": "B",
        "notes": "",
        "disqualification_reason": None,
        "contact_id": None,
    }
    return [
        post_("new bidder", FIRMS_URL, new, leaves=made(FIRMS)),
        post_("new bidder, every field", FIRMS_URL, full, leaves=made(FIRMS)),
        post_("new bidder twice", FIRMS_URL, new, again=201),
        post_("new bidder four at once", FIRMS_URL, new, together=4),
        post_(
            "unknown subcontractor",
            FIRMS_URL,
            new | {"subcontractor_id": NONE},
            400,
            by="python",
        ),
        post_(
            "unknown contact", FIRMS_URL, new | {"contact_id": NONE}, 400, by="python"
        ),
        post_(
            "new bidder, awarded", FIRMS_URL, new | {"package_id": "{w_awarded}"}, 409
        ),
        post_("new bidder without the right", FIRMS_URL, new, 403, who="viewer"),
        post_("new bidder by a stranger", FIRMS_URL, new, 404, who="stranger"),
        patch_("change a bidder", one, change, leaves=touched(FIRMS)),
        patch_("change a bidder twice", one, change, again=200),
        patch_("change a bidder four at once", one, change, together=4),
        patch_("change nothing of a bidder", one, {}, leaves={}),
        patch_(
            "a bidder of an awarded package",
            FIRMS_URL + "{w_awarded_bidder}",
            {"notes": "x"},
            409,
        ),
        *refusals("change a bidder", "PATCH", one, FIRMS_URL + NONE, {"notes": "x"}),
    ]


def invited_cases() -> list[Case]:
    one = INVITING + "{invitation_id_shared}"
    change = {
        "invitee_email": "c@bid.test",
        "invitee_company_name": "",
        "status": "sent",
        "decline_reason": None,
    }
    return [
        patch_("change an invitation", one, change, leaves=touched(INVITED_TO)),
        patch_("change an invitation twice", one, change, again=200),
        patch_("change an invitation four at once", one, change, together=4),
        patch_("change nothing of an invitation", one, {}, leaves={}),
        patch_("move an invitation", one, {"status": "opened"}, by="python"),
        patch_("an illegal move", one, {"status": "pending"}, 409, by="python"),
        patch_(
            "an invitation of an awarded package",
            INVITING + "{w_awarded_invitation}",
            change,
            409,
        ),
        *refusals("change an invitation", "PATCH", one, INVITING + NONE, change),
    ]


def bid_cases() -> list[Case]:
    change = {
        "submitted_at": None,
        "total_amount": "99.999",
        "currency": "CHF",
        "notes_to_owner": "n",
        "exclusions": [" a "],
        "qualifications": [],
        "envelope_payload": {"k": True},
    }
    awarded = API + "submissions/{bid_w_awarded}"
    unknown = API + "submissions/" + NONE
    withdraw, gone_ = BID_ONE + "/withdraw", BID_ONE
    return [
        patch_("change a bid", BID_ONE, change, leaves=touched(BID_ROWS)),
        patch_("change a bid twice", BID_ONE, change, again=200),
        patch_("change a bid four at once", BID_ONE, change, together=4),
        patch_("change nothing of a bid", BID_ONE, {}, leaves={}),
        patch_("a bid of an awarded package", awarded, {"currency": "x"}, 409),
        *refusals("change a bid", "PATCH", BID_ONE, unknown, {"currency": "x"}),
        send(
            "withdraw a bid",
            "POST",
            withdraw,
            leaves=touched(BID_ROWS),
            check=lambda body: (
                body["is_valid"] is False
                and body["envelope_payload"]["withdrawn"] is True
            ),
        ),
        send("withdraw a bid twice", "POST", withdraw, again=200),
        send("withdraw a bid four at once", "POST", withdraw, together=4),
        send("withdraw a bid, awarded", "POST", awarded + "/withdraw", 409),
        *refusals("withdraw a bid", "POST", withdraw, unknown + "/withdraw", None),
        send(
            "delete a bid",
            "DELETE",
            gone_,
            204,
            leaves={f"DELETE {BID_ROWS}": 1, f"DELETE {PRICE_ROWS}": 1},
        ),
        send("delete a bid twice", "DELETE", gone_, 204, again=404),
        send(
            "delete a bid four at once",
            "DELETE",
            gone_,
            0,
            together=4,
            statuses=(204, 404),
        ),
        send("delete a bid, awarded", "DELETE", awarded, 409),
        *refusals("delete a bid", "DELETE", gone_, unknown, None),
    ]


def price_cases() -> list[Case]:
    new = {
        "submission_id": "{bid_id_shared}",
        "line_item_id": "{bid_line_id_shared}",
        "unit_price": "0.125",
        "quantity_priced": "1",
    }
    full = new | {
        "unit_price": 10.005,
        "quantity_priced": "3.33335",
        "alternative_offered": True,
        "alternative_description": "a",
        "comment": " c ",
        "inclusion_status": "noted",
        "prevailing_wage_applicable": True,
    }
    short = {"submission_id": "{bid_id_shared}", "line_item_id": "{bid_line_id_shared}"}
    bulk = BID_ONE + "/lines/bulk"
    items = {"items": [new, full, short]}
    change = {"unit_price": "0.005", "comment": "x", "inclusion_status": "excluded"}
    awarded = PRICE_URL + "{price_w_awarded}"
    return [
        post_("new price", PRICE_URL, new, leaves=made(PRICE_ROWS)),
        post_("new price, every field", PRICE_URL, full, leaves=made(PRICE_ROWS)),
        post_("new price, short", PRICE_URL, short, leaves=made(PRICE_ROWS)),
        post_("new price twice", PRICE_URL, new, again=201),
        post_("new price four at once", PRICE_URL, new, together=4),
        post_(
            "price of a line elsewhere",
            PRICE_URL,
            new | {"line_item_id": "{w_open_line}"},
            404,
            by="python",
        ),
        post_(
            "price beyond the column",
            PRICE_URL,
            new | {"unit_price": "1e14"},
            422,
            by="python",
        ),
        post_(
            "price of an unknown bid",
            PRICE_URL,
            new | {"submission_id": NONE},
            404,
            by="python",
        ),
        post_("new price without the right", PRICE_URL, new, 403, who="viewer"),
        post_("new price by a stranger", PRICE_URL, new, 404, who="stranger"),
        post_(
            "new price, awarded",
            PRICE_URL,
            {
                "submission_id": "{bid_w_awarded}",
                "line_item_id": "{bid_line_w_awarded}",
            },
            409,
        ),
        post_("prices in bulk", bulk, items, 200, leaves=made(PRICE_ROWS, 3)),
        post_("no prices in bulk", bulk, {"items": []}, 200, leaves={}),
        post_("prices in bulk twice", bulk, items, 200, again=200),
        post_("prices in bulk four at once", bulk, items, 200, together=4),
        post_(
            "prices in bulk, awarded",
            API + "submissions/{bid_w_awarded}/lines/bulk",
            items,
            409,
        ),
        *refusals(
            "prices in bulk",
            "POST",
            bulk,
            API + "submissions/" + NONE + "/lines/bulk",
            items,
        ),
        patch_("change a price", PRICE_ONE, change, leaves=touched(PRICE_ROWS)),
        patch_("change a price twice", PRICE_ONE, change, again=200),
        patch_("change a price four at once", PRICE_ONE, change, together=4),
        patch_("change nothing of a price", PRICE_ONE, {}, leaves={}),
        patch_("a price of an awarded package", awarded, change, 409),
        *refusals("change a price", "PATCH", PRICE_ONE, PRICE_URL + NONE, change),
        send(
            "delete a price",
            "DELETE",
            PRICE_ONE,
            204,
            leaves={f"DELETE {PRICE_ROWS}": 1},
        ),
        send("delete a price twice", "DELETE", PRICE_ONE, 204, again=404),
        send(
            "delete a price four at once",
            "DELETE",
            PRICE_ONE,
            0,
            together=4,
            statuses=(204, 404),
        ),
        send("delete a price, awarded", "DELETE", awarded, 409),
        *refusals("delete a price", "DELETE", PRICE_ONE, PRICE_URL + NONE, None),
    ]


def sheet_cases() -> list[Case]:
    plain, either = COMPARISONS, COMPARISONS + "get-or-create"
    there = {"package_id": OF_MINE}
    bare = {"package_id": BARE}
    full = bare | {
        "technical_scoring_rule": {"a": 1},
        "commercial_weight_pct": 60,
        "technical_weight_pct": 40,
    }
    return [
        post_("new sheet", plain, full, leaves=made(SHEETS)),
        post_("new sheet twice", plain, bare, again=409, leaves=made(SHEETS)),
        post_(
            "new sheet four at once",
            plain,
            bare,
            together=4,
            statuses=(201, 409),
            leaves=made(SHEETS),
        ),
        post_("a sheet that is there", plain, there, 409, by="python"),
        post_(
            "weights that miss",
            plain,
            bare | {"commercial_weight_pct": 10},
            422,
            by="python",
        ),
        post_("sheet, got or made", either, full, 200, leaves=made(SHEETS)),
        post_("sheet, got", either, there, 200, leaves={}),
        # Python finds no sheet and then breaks the unique key, which it answers with 409.
        post_(
            "sheet, got or made four at once",
            either,
            bare,
            0,
            together=4,
            statuses=(200, 409),
            leaves=made(SHEETS),
        ),
        *[
            case
            for url in (plain, either)
            for case in (
                post_(f"{url}: without the right", url, there, 403, who="viewer"),
                post_(f"{url}: by a stranger", url, there, 404, who="stranger"),
                post_(
                    f"{url}: unknown package",
                    url,
                    {"package_id": NONE},
                    404,
                    by="python",
                ),
            )
        ],
    ]


CASES += [
    *package_cases(),
    *line_cases(),
    *firm_cases(),
    *invited_cases(),
    *bid_cases(),
    *price_cases(),
    *sheet_cases(),
]
TENDERS = API + "tenders/"


def shows(*numbers: int, **values: Any):  # noqa: ANN201
    """The tenders of these cases, and some values of the first."""

    def same(body: dict[str, Any]) -> bool:
        found = [row for row in body["items"] if row["id"][:8] == ID[:8]]
        return [row["id"] for row in found] == [ID.format(n) for n in numbers] and all(
            found[0][name] == value for name, value in values.items()
        )

    return same


ALL = TENDERS + "?project_id={shared}"
EMPTY.append(
    Case(
        "no tenders",
        ALL,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 100},
    )
)
CASES += [
    Case(
        "tenders, copies too",
        ALL,
        check=shows(4, 3, 2, 1, source="tendering", lowest_total="888.88", bid_count=1),
    ),
    Case("tenders, German", ALL, headers={"Accept-Language": "de"}),
    Case(
        "a tender with an award",
        ALL + "&source=native&status=closed",
        check=shows(
            1,
            lowest_total="1050.00",
            lowest_total_lines=3,
            awarded_bidder="Müller Bau",
            bid_count=3,
        ),
    ),
    Case(
        "tenders of one module",
        ALL + "&source=tendering",
        check=shows(4, source_id=OLD_TENDER),
    ),
    Case("tenders of a module without any", ALL + "&source=rfq_bidding", check=shows()),
    Case(
        "tenders for goods",
        ALL + "&kind=supply",
        check=shows(3, lowest_total=None, lowest_complete=True),
    ),
    Case("tenders for work", ALL + "&kind=subcontract", check=shows(4, 2, 1)),
    Case("tenders of any status", ALL + "&status=", check=shows(4, 3, 2, 1)),
    Case(
        "a page of tenders",
        ALL + "&offset=1&limit=2",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("a page after the last tender", ALL + "&offset=5000", check=shows()),
    Case("many tenders", TENDERS + "?project_id={mine}&limit=500"),
    Case(
        "bids in two currencies",
        TENDERS + "?project_id={mine}&status=closed",
        check=shows(6, lowest_total="990.00"),
    ),
    Case(
        "tenders of a foreign project",
        TENDERS + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("tenders of no project", TENDERS, expect=422, by="python"),
    Case("tenders of an unknown kind", ALL + "&kind=lease", expect=422, by="python"),
    Case(
        "tenders of an unknown module", ALL + "&source=other", expect=422, by="python"
    ),
    Case("too many tenders", ALL + "&limit=501", expect=422, by="python"),
    Case(
        "a tender",
        TENDERS + OPEN,
        check=lambda b: (b["question_count"], len(b["submission_lines"])) == (3, 6),
    ),
    Case(
        "a copied tender",
        TENDERS + MIRROR,
        check=lambda b: b["read_only"] and b["source_id"] == OLD_TENDER,
    ),
    Case(
        "a bare tender",
        TENDERS + BARE,
        check=lambda b: b["award"] is None and b["comparison"] is None,
    ),
    Case("a tender with many prices", TENDERS + PRICED),
    Case("a tender, administrator", TENDERS + FOREIGN, who="admin"),
    Case("a foreign tender", TENDERS + FOREIGN, who="stranger", expect=404),
    Case("an unknown tender", TENDERS + NONE, expect=404, by="python"),
    Case("a tender id that is none", TENDERS + "nothing", expect=0, by="python"),
]

# The copies of the older modules against their source. Only the requests are seeded, two of them with a copy.
RECONCILE = TENDERS + "reconcile/"


async def odd_bid(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_rfq_bid SET bid_amount = '6e2' WHERE id = $1", QUOTE["e"]
    )


async def even_bid(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_rfq_bid SET bid_amount = '600.00' WHERE id = $1", QUOTE["e"]
    )


async def worded_bid(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_rfq_bid SET bid_amount = ' 1,600.005 ' WHERE id = $1", QUOTE["e"]
    )


def reports(*parts: str):  # noqa: ANN201
    return lambda body: (
        not body["ok"]
        and all(any(part in line for line in body["mismatched"]) for part in parts)
    )


EMPTY.append(
    Case(
        "no older packages",
        RECONCILE,
        who="manager",
        check=lambda b: b == {"ok": True, "packages": 0, "mismatched": []},
    )
)
CASES += [
    Case(
        "copies against their source",
        RECONCILE,
        who="manager",
        check=reports(
            f"MISMATCH missing    oe_rfq_rfq:{RFQ_STRICT} -> - bids 6/0 total 4500.00/0.00"
        ),
    ),
    Case(
        "copies against their source, administrator",
        RECONCILE,
        who="admin",
        headers={"Accept-Language": "de"},
    ),
    Case("copies, a role without the permission", RECONCILE, who="viewer", expect=403),
    Case("copies, no sign-in", RECONCILE, who=None, expect=401),
    Case(
        "copies, an amount as typed",
        RECONCILE,
        who="manager",
        check=reports("total 5500.01/"),
        before=worded_bid,
    ),
    Case(
        "copies, an amount with an exponent",
        RECONCILE,
        who="manager",
        by="python",
        before=odd_bid,
    ),
    Case(
        "copies, as it was",
        RECONCILE,
        who="manager",
        check=reports("total 4500.00/"),
        before=even_bid,
    ),
]


# ── Opening bids, a new bid, decisions about bidders and awards ─────────────────────────

SUBMITTING = API + "submissions/"
REJECTING = API + "rejections/"
NOTIFY = REJECTED + "/notify"
DISQUALIFY = BIDDER + "/disqualify"
SCORE = ONE + "/scorecards"
OPENING = ONE + "/open-bids"


async def published_late(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_bid_management_package SET status = 'published', submission_deadline = '2026-05-01' "
        "WHERE id::text = $1 AND status = 'draft'",
        ID.format(8960),
    )


def opening_cases() -> list[Case]:
    package = "oe_bid_management_package"
    bid = "oe_bid_management_submission"
    return [
        send(
            "open bids of a published package",
            "POST",
            state_of("w_published") + "/open-bids",
            leaves=touched(package),
        ),
        send(
            "open bids of an open package",
            "POST",
            state_of("w_open") + "/open-bids",
            leaves={},
        ),
        send(
            "open bids of a draft",
            "POST",
            state_of("package_id_shared") + "/open-bids",
            409,
        ),
        send(
            "open bids, and one of them",
            "POST",
            API + "bid-packages/" + ID.format(8960) + "/open-bids",
            before=published_late,
            leaves=touched(package) | touched(bid),
        ),
        send(
            "open bids of a closed package",
            "POST",
            state_of("w_closed") + "/open-bids",
            409,
        ),
        send(
            "open bids without a currency",
            "POST",
            state_of("w_blank") + "/open-bids",
            409,
        ),
        *refusals(
            "open bids",
            "POST",
            at(OPENING, "w_published"),
            at(OPENING, "nowhere"),
            None,
        ),
    ]


def scorecard_cases() -> list[Case]:
    url = state_of("w_awarded") + "/scorecards"
    body = {
        "bidder_id": "{w_awarded_bidder}",
        "on_time_score": "88.125",
        "quality_score": 150,
        "safety_score": 0,
        "commercial_score": "70.0050",
        "notes": " gut ",
    }
    least = {"bidder_id": "{w_awarded_bidder}"}
    once = touched("oe_bid_management_package")
    return [
        send("scorecard", "POST", url, 201, body=body, leaves=once),
        send("scorecard: nothing scored", "POST", url, 201, body=least, leaves=once),
        send(
            "scorecard: a second one",
            "POST",
            url,
            201,
            body=least,
            again=201,
            leaves=once,
        ),
        send(
            "scorecard: below nothing",
            "POST",
            url,
            422,
            body=least | {"quality_score": -1},
            by="python",
        ),
        send(
            "scorecard: another bidder",
            "POST",
            url,
            404,
            body={"bidder_id": BIDDER_A},
            by="python",
        ),
        send(
            "scorecard: by an editor",
            "POST",
            url,
            403,
            body=least,
            who="ann",
            by="python",
        ),
        *refusals("scorecard", "POST", url, at(SCORE, "nowhere"), least),
    ]


def disqualify_cases() -> list[Case]:
    url = at(DISQUALIFY, "w_open_bidder")
    body = {"reason": " late "}
    once = touched("oe_bid_management_bidder")
    return [
        send("disqualify", "POST", url, body=body, leaves=once),
        send("disqualify: twice", "POST", url, body=body, again=200, leaves=once),
        send(
            "disqualify: decided",
            "POST",
            at(DISQUALIFY, "w_awarded_bidder"),
            409,
            body=body,
        ),
        send(
            "disqualify: no reason",
            "POST",
            url,
            422,
            body={"reason": "  "},
            by="python",
        ),
        send(
            "disqualify: by an editor",
            "POST",
            url,
            403,
            body=body,
            who="ann",
            by="python",
        ),
        *refusals("disqualify", "POST", url, at(DISQUALIFY, "nowhere"), body),
    ]


def new_bid_cases() -> list[Case]:
    body = {
        "invitation_id": "{open_invitation_id_shared}",
        "bidder_id": "{open_bidder_id_shared}",
    }
    every = body | {
        "submitted_at": " 2026-05-03T10:00:00+00:00 ",
        "total_amount": "1234.50",
        "currency": " EUR ",
        "notes_to_owner": "n",
        "exclusions": [" x "],
        "qualifications": ["ü"],
        "envelope_payload": {"b": 1, "a": "z"},
    }
    leaves = made("oe_bid_management_submission") | touched(
        "oe_bid_management_invitation"
    )
    draft = {
        "invitation_id": "{invitation_id_shared}",
        "bidder_id": "{bidder_id_shared}",
    }
    return [
        post_("bid: every field", SUBMITTING, every, leaves=leaves),
        post_("bid: least", SUBMITTING, body, leaves=leaves),
        post_("bid: twice", SUBMITTING, body, again=409, leaves=leaves),
        post_("bid: on a draft", SUBMITTING, draft, 409, by="python"),
        post_(
            "bid: another bidder",
            SUBMITTING,
            body | {"bidder_id": BIDDER_A},
            404,
            by="python",
        ),
        post_(
            "bid: three places",
            SUBMITTING,
            body | {"total_amount": "1.001"},
            422,
            by="python",
        ),
        post_(
            "bid: unknown invitation",
            SUBMITTING,
            body | {"invitation_id": NONE},
            404,
            by="python",
        ),
        post_("bid: by a stranger", SUBMITTING, body, 404, who="stranger"),
        post_("bid: a viewer", SUBMITTING, body, 403, who="viewer"),
    ]


def rejection_and_award_cases() -> list[Case]:
    body = {"package_id": "{package_id_shared}", "bidder_id": "{bidder_id_shared}"}
    new = made("oe_bid_management_rejection")
    notify = at(NOTIFY, "rejection_id_shared")
    award = at(AWARDED, "award_id_shared")
    gone_award = {"DELETE oe_bid_management_award": 1}
    return [
        post_("rejection", REJECTING, body, leaves=new),
        post_(
            "rejection: worded",
            REJECTING,
            body | {"rejection_code": "scope", "rejection_reason": " r "},
            leaves=new,
        ),
        post_(
            "rejection: no such code",
            REJECTING,
            body | {"rejection_code": "x"},
            422,
            by="python",
        ),
        post_(
            "rejection: another bidder",
            REJECTING,
            body | {"bidder_id": BIDDER_A},
            404,
            by="python",
        ),
        post_("rejection: by a stranger", REJECTING, body, 404, who="stranger"),
        post_("rejection: a viewer", REJECTING, body, 403, who="viewer"),
        send("notify", "POST", notify, leaves=touched("oe_bid_management_rejection")),
        *refusals("notify", "POST", notify, at(NOTIFY, "nowhere"), None),
        send("award taken back", "DELETE", award, 204, leaves=gone_award),
        send(
            "award taken back from the awarded",
            "DELETE",
            at(AWARDED, "w_awarded_award"),
            204,
            leaves=gone_award | touched("oe_bid_management_package"),
        ),
        send(
            "award taken back twice", "DELETE", award, 204, again=404, leaves=gone_award
        ),
        *refusals("award taken back", "DELETE", award, at(AWARDED, "nowhere"), None),
    ]


BODY |= {
    f"POST {SCORE}": {"bidder_id": "{bidder_id}"},
    f"POST {DISQUALIFY}": {"reason": "late"},
    f"POST {SUBMITTING}": {
        "invitation_id": "{open_invitation_id_shared}",
        "bidder_id": "{open_bidder_id_shared}",
    },
    f"POST {REJECTING}": {"package_id": "{package_id}", "bidder_id": "{bidder_id}"},
}
RECORDS |= {
    f"{method} {path}": True
    for method, path in (("POST", NOTIFY), ("POST", DISQUALIFY), ("DELETE", AWARDED))
}
CASES += [
    *opening_cases(),
    *scorecard_cases(),
    *disqualify_cases(),
    *new_bid_cases(),
    *rejection_and_award_cases(),
]
