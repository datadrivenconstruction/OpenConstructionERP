"""Bid management: packages, what hangs under them, and the comparison of their bids."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_tender_legacy_map",
    *(f"oe_rfq_{name}" for name in ("award", "bid_adjustment", "bid_line", "bid", "line", "rfq")),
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
BIDDER_A, BIDDER_B, BIDDER_C, BIDDER_OUT, BIDDER_BEFORE = (ID.format(i) for i in range(11, 16))
LINE_1, LINE_2, LINE_3 = (ID.format(i) for i in range(21, 24))
INVITE_A, INVITE_B, INVITE_OUT, INVITE_BEFORE, INVITE_MIRROR = (ID.format(i) for i in range(31, 36))
SUB_A, SUB_B, SUB_OUT, SUB_BEFORE, SUB_MIRROR = (ID.format(i) for i in range(41, 46))
COMPARED, COMPARED_MIRROR, COMPARED_FOREIGN = (ID.format(i) for i in range(51, 54))
NONE = ID.format(999)
#: A package whose figures do not come out even: two currencies, a bid without one, an invalid one.
PRICED = ID.format(6)
RFQ_STRICT, RFQ_OPEN, RFQ_EMPTY, RFQ_FOREIGN = (ID.format(i) for i in range(61, 65))
QUOTE = {name: ID.format(70 + i) for i, name in enumerate(("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k"))}


async def seed(world: World) -> None:
    at = [START]

    async def add(table: str, **values: Any) -> str:
        at[0] += timedelta(seconds=61, microseconds=1200)
        row = {"created_at": at[0], **values}
        return await world.add(f"oe_bid_management_{table}", **row)

    async def package(ident: str, code: str, project: str = "shared", **values: Any) -> None:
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
    await package(MIRROR, "BP-4", legacy_source="tendering", status="published")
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
        await package(ID.format(1000 + i), f"BP-M{i}", project="mine", total_budget_estimate=Decimal(i))

    async def bidder(ident: str, in_package: str, name: str, status: str = "active") -> None:
        row = {"company_name": name, "contact_name": "", "contact_email": "", "contact_phone": "", "country": "DE"}
        await add("bidder", id=ident, package_id=in_package, status=status, notes="", **row)

    await bidder(BIDDER_A, OPEN, "Müller Bau")
    await bidder(BIDDER_B, OPEN, "Zweite GmbH")
    await bidder(BIDDER_C, OPEN, "No Bid Ltd")
    await bidder(BIDDER_OUT, OPEN, "Withdrawn AG", "withdrawn")
    await bidder(BIDDER_BEFORE, BEFORE, "Early Bird")

    async def line(ident: str, order: int, unit: str, quantity: str) -> None:
        row = {"package_id": OPEN, "code": f"0{order}", "description": f"line {order}", "unit": unit}
        flags = {"order_index": order, "alternative_allowed": order == 2, "is_mandatory": order != 3}
        await add("line_item", id=ident, quantity=Decimal(quantity), **row, **flags)

    await line(LINE_1, 1, "m2", "10.5000")
    await line(LINE_2, 2, "FT3", "0.0000")
    await line(LINE_3, 3, "pcs", "3.0000")

    async def invitation(ident: str, in_package: str, status: str, **values: Any) -> None:
        row = {"invitee_email": f"{ident[-2:]}@bid.test", "invitee_company_name": "Firm", "status": status, **values}
        await add("invitation", id=ident, package_id=in_package, **row)

    await invitation(INVITE_A, OPEN, "submitted", bidder_ref_id=BIDDER_A, sent_at="2026-04-02", token_hash="a" * 64)
    await invitation(INVITE_B, OPEN, "submitted", bidder_ref_id=BIDDER_B, draft=json.dumps({"total": "1"}))
    await invitation(INVITE_OUT, OPEN, "declined", declined_at="2026-04-03", decline_reason="keine Zeit")
    await invitation(INVITE_BEFORE, BEFORE, "submitted", bidder_ref_id=BIDDER_BEFORE)
    await invitation(INVITE_MIRROR, MIRROR, "submitted")

    async def submission(ident: str, invite: str, by: str, total: str, **values: Any) -> None:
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
    await submission(SUB_B, INVITE_B, BIDDER_B, "0.00", currency="CHF", exchange_rate=Decimal("1.05000000"))
    await submission(SUB_OUT, INVITE_OUT, BIDDER_OUT, "5.00", is_valid=False, open_after_deadline=True)
    await submission(SUB_BEFORE, INVITE_BEFORE, BIDDER_BEFORE, "777.77")
    await submission(SUB_MIRROR, INVITE_MIRROR, BIDDER_BEFORE, "888.88")

    async def price(sub: str, line_item: str | None, unit_price: str, total: str, **values: Any) -> None:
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

    await price(SUB_A, LINE_1, "100.0000", "1050.00", unit_conversion_factor=Decimal("1.000000"))
    await price(SUB_B, LINE_1, "100.0000", "1050.00", inclusion_status="alternative", alternative_offered=True)
    await price(SUB_A, LINE_2, "0.0001", "0.00", inclusion_status="excluded", comment="nicht enthalten")
    await price(SUB_B, LINE_2, "5.5000", "57.75", inclusion_status="clarification_needed")
    await price(SUB_A, LINE_3, "9.0000", "27.00", inclusion_status="noted", prevailing_wage_applicable=True)
    await price(SUB_A, None, "1.0000", "1.00", description="extra", unit="h", inclusion_status="")
    await price(SUB_BEFORE, None, "777.7700", "777.77")
    await price(SUB_MIRROR, None, "888.8800", "888.88")

    async def question(in_package: str, public: bool, by: str | None = None, **values: Any) -> None:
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

    await question(OPEN, True, answer="yes", answered_at="2026-04-05", answered_by=world.people["ann"])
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
        money = {name: Decimal(total) for name in ("raw_total", "normalized_total", "plugged_total")}
        money |= {name: Decimal("0.00") for name in ("manual_adjustment", "plug_total")}
        scores = {name: Decimal("99.5000") for name in ("commercial_score", "technical_score", "total_score")}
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
    for by, line_item, source in ((BIDDER_B, LINE_3, "median"), (BIDDER_A, LINE_2, "manual")):
        row = {"comparison_id": COMPARED, "bidder_id": by, "line_item_id": line_item, "source": source}
        await add("leveling_plug", amount=Decimal("27.00"), reason="missing", note="", **row)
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
        row = {"package_id": PRICED, "code": f"P{order}", "description": f"priced {order}", "unit": "m2"}
        flags = {"order_index": order, "alternative_allowed": False, "is_mandatory": mandatory}
        return await add("line_item", id=ID.format(100 + order), quantity=Decimal("3.0000"), **row, **flags)

    lines = [await line(1), await line(2), await line(3), await line(4, False)]
    offers = (
        ("A", "1000.00", "EUR", True, "66.70", ("10.0000", "1.0000", "7.0000", "0.0000")),
        ("B", "1000.01", "eur ", True, "100.00", ("10.0000", "2.0000", None, "5.0000")),
        ("C", "5000.00", "EUR", True, "33.33", ("13.3333", "9.9999", "7.0000", None)),
        ("D", "990.00", "USD", True, "0.00", ("1.0000", "1.0000", "1.0000", "1.0000")),
        ("E", "1.00", "EUR", False, "100.00", ("1.0000", None, None, None)),
        ("F", "1234.56", "", True, "50.00", (None, "1.5000", "7.0001", "5.0000")),
    )
    for n, (letter, total, currency, valid, complete, units) in enumerate(offers):
        bidder, invite, sent = ID.format(110 + n), ID.format(120 + n), ID.format(130 + n)
        row = {"company_name": f"Firm {letter}", "contact_name": "", "contact_email": "", "contact_phone": ""}
        await add("bidder", id=bidder, package_id=PRICED, status="active", country="DE", notes="", **row)
        row = {"invitee_email": f"{letter}@bid.test", "invitee_company_name": "Firm", "status": "submitted"}
        await add("invitation", id=invite, package_id=PRICED, bidder_ref_id=bidder, **row)
        row = {"notes_to_owner": "", "exclusions": "[]", "qualifications": "[]", "envelope_payload": "{}"}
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
            row = {"alternative_offered": False, "alternative_description": "", "comment": ""}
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

    async def request(ident: str, number: str, project: str = "shared", **values: Any) -> None:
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
    await request(RFQ_OPEN, "RFQ-2", require_full_scope=False, evaluation_method="best_value", technical_weight=30)
    await request(RFQ_EMPTY, "RFQ-3", currency_code="", status="draft")
    await request(RFQ_FOREIGN, "RFQ-4", project="foreign")

    async def line(request_id: str, number: int, unit: str, quantity: str, **values: Any) -> str:
        row = {"rfq_id": request_id, "line_no": number, "description": f"scope {number} " + "long " * number * 4}
        row |= {"unit": unit, "quantity": Decimal(quantity), "is_optional": False, "metadata": "{}", **values}
        return await add("line", **row)

    async def quote(name: str, request_id: str, total: str, prices: tuple = (), **values: Any) -> None:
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
            priced = {"bid_id": QUOTE[name], "rfq_line_id": line_id, "unit": unit, "quantity": Decimal("2.0000")}
            priced |= {"unit_rate": Decimal(amount) / 2, "amount": Decimal(amount), "is_excluded": False, **extra}
            await add("bid_line", **priced)

    async def adjust(name: str, kind: str, amount: str, currency: str, included: bool = False) -> None:
        row = {"bid_id": QUOTE[name], "kind": kind, "amount": Decimal(amount), "currency_code": currency}
        await add("bid_adjustment", included_in_bid=included, source="bidder", **row)

    one = await line(RFQ_STRICT, 1, "m2", "10.0000", code="01.01")
    two = await line(RFQ_STRICT, 2, "m3", "3.3333")
    extra = await line(RFQ_STRICT, 3, "t", "1.0000", is_optional=True, notes="if wanted")
    full = ((one, "m2", "600.00", {}), (two, "M3", "400.00", {}))
    await quote("a", RFQ_STRICT, "1000.00", full, submitted_at="2020-04-01T10:00:00Z", is_awarded=True)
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
    await quote("d", RFQ_STRICT, "700.00", full, is_late=True, status="late", late_reason="post")
    await quote("e", RFQ_STRICT, "600.00", full, status="withdrawn", withdrawn_reason="no capacity")
    await quote("f", RFQ_STRICT, "500.00", ((one, "kg", "500.00", {}), (extra, "t", "1.00", {})))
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
        basis=json.dumps({"ranked": [{"n": "1.00"}], "lines_required": 2, "require_full_scope": True}),
    )

    rates = json.dumps({"estimate_rate": "33.335", "estimate_currency": "eur"})
    one = await line(RFQ_OPEN, 1, "m2", "10.0000")
    two = await line(RFQ_OPEN, 2, "m3", "3.0000")
    three = await line(RFQ_OPEN, 3, "pcs", "7.0000", metadata=rates)
    scored = {"technical_score": "77.7"}
    everything = ((one, "m2", "100.00", {}), (two, "m3", "33.33", {}), (three, "pcs", "200.00", {}))
    await quote("g", RFQ_OPEN, "333.33", everything, **scored)
    await quote("h", RFQ_OPEN, "90.00", ((one, "m2", "90.00", {}),), technical_score="99")
    await quote(
        "i",
        RFQ_OPEN,
        "150.01",
        ((one, "ft2", "100.01", {"unit_conversion_factor": Decimal("0.092903")}), (two, "m3", "50.00", {})),
        **scored,
    )
    await quote("j", RFQ_OPEN, "120.00", metadata=json.dumps({"scope_confirmed": False}), **scored)
    await quote("k", RFQ_OPEN, "500.00", ((two, "m3", "0.00", {"is_excluded": True}), (one, "m2", "95.00", {})))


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
        Case(f"{name}, somebody else's project", path + OPEN, who="stranger", expect=404),
        Case(f"{name}, default company", path + FOREIGN, who="clerk"),
        Case(f"{name}, foreign package, administrator", path + FOREIGN, who="admin"),
        Case(f"{name} without a package", path.split("?")[0], expect=422, by="python"),
        Case(f"{name} of an id that is none", path + "nothing", expect=422, by="python"),
    ]


def of_package(name: str, tail: str, **how: Any) -> list[Case]:
    """The same for a route with the package in its path."""
    return [
        Case(f"{name} of the package", PACKAGES + OPEN + tail, **how),
        Case(f"{name} before the opening", PACKAGES + BEFORE + tail),
        Case(f"{name} of an empty package", PACKAGES + BARE + tail),
        Case(f"{name} of a copied package", PACKAGES + MIRROR + tail, expect=404),
        Case(f"{name} of an unknown package", PACKAGES + NONE + tail, expect=404),
        Case(f"{name}, somebody else's project", PACKAGES + OPEN + tail, who="stranger", expect=404),
        Case(f"{name}, default company", PACKAGES + FOREIGN + tail, who="clerk"),
        Case(f"{name}, foreign package, administrator", PACKAGES + FOREIGN + tail, who="admin"),
        Case(f"{name} of an id that is none", PACKAGES + "nothing" + tail, expect=400, by="python"),
    ]


def of_comparison(name: str, tail: str, **how: Any) -> list[Case]:
    return [
        Case(f"{name} of the comparison", COMPARISONS + COMPARED + tail, **how),
        Case(f"{name} of a copied comparison", COMPARISONS + COMPARED_MIRROR + tail, expect=404),
        Case(f"{name} of an unknown comparison", COMPARISONS + NONE + tail, expect=404),
        Case(f"{name}, somebody else's project", COMPARISONS + COMPARED + tail, who="stranger", expect=404),
        Case(f"{name}, default company", COMPARISONS + COMPARED_FOREIGN + tail, who="clerk"),
        Case(f"{name} of an id that is none", COMPARISONS + "nothing" + tail, expect=400, by="python"),
    ]


RFQS = API + "tenders/rfq/"
RFQ_LIST = RFQS + "?project_id={shared}"
BIDS = RFQS + "bids/?rfq_id="


def of_request(name: str, tail: str, **how: Any) -> list[Case]:
    """A route with the request in its path."""
    return [
        Case(f"{name} of the request", RFQS + RFQ_STRICT + tail, **how),
        Case(f"{name} of a partial request", RFQS + RFQ_OPEN + tail, expect=404 if "award" in tail else 200),
        Case(f"{name} of an empty request", RFQS + RFQ_EMPTY + tail, expect=404 if "award" in tail else 200),
        Case(f"{name} of an unknown request", RFQS + NONE + tail, expect=404, by="python"),
        Case(f"{name}, somebody else's project", RFQS + RFQ_STRICT + tail, who="stranger", expect=404),
        Case(f"{name} without the permission", RFQS + RFQ_STRICT + tail, who="field_worker", expect=403),
        Case(f"{name} by a viewer", RFQS + RFQ_STRICT + tail, who="viewer"),
        Case(
            f"{name}, foreign request, administrator",
            RFQS + RFQ_FOREIGN + tail,
            who="admin",
            expect=404 if "award" in tail else 200,
        ),
    ]


REQUESTS = [
    Case("requests", RFQ_LIST, check=lambda body: body["total"] == 3 and len(body["items"][2]["bids"]) == 6),
    Case("requests by status", RFQ_LIST + "&status=draft", check=lambda body: body["total"] == 1),
    Case("a page of requests", RFQ_LIST + "&limit=1&offset=2", check=lambda body: len(body["items"]) == 1),
    Case("too many requests", RFQ_LIST + "&limit=101", expect=422, by="python"),
    Case("requests without a project", RFQS, expect=422, by="python"),
    Case("requests, somebody else's project", RFQ_LIST, who="stranger", expect=404),
    Case("requests without the permission", RFQ_LIST, who="field_worker", expect=403),
    *of_request("request", ""),
    *of_request("scope", "/lines/"),
    *of_request("ranking", "/comparison/"),
    *of_request("award", "/award/"),
    Case("quotes", BIDS + RFQ_STRICT, check=lambda body: body["total"] == 6),
    Case("a page of quotes", BIDS + RFQ_STRICT + "&limit=2&offset=1", check=lambda body: len(body["items"]) == 2),
    Case("quotes of an unknown request", BIDS + NONE, expect=404, by="python"),
    Case("quotes, somebody else's project", BIDS + RFQ_STRICT, who="stranger", expect=404),
    Case("quotes without a request", RFQS + "bids/", expect=422, by="python"),
    Case("one quote", RFQS + "bids/" + QUOTE["b"], check=lambda body: body["exchange_rate"] == "1.05000001"),
    Case("an unknown quote", RFQS + "bids/" + NONE, expect=404, by="python"),
    Case("a quote, somebody else's project", RFQS + "bids/" + QUOTE["b"], who="stranger", expect=404),
]

PARITY = PACKAGES + PRICED + "/parity-analytics"
FIGURES = [
    *of_package("summary", "/analytics"),
    *of_package("parity", "/parity-analytics"),
    Case(
        "summary of uneven bids",
        PACKAGES + PRICED + "/analytics",
        check=lambda body: body["excluded_off_currency"] == 2 and body["std_dev_total"] is not None,
    ),
    Case("parity of uneven bids", PARITY, check=lambda body: len(body["lines"]) == 4 and body["mixed_currency"]),
    Case("parity with tight thresholds", PARITY + "?unit_price_threshold_pct=0&high_dispersion_cv_pct=0.50"),
    Case("parity with a narrow band", PARITY + "?sigma_threshold=0.5&top_drivers=1"),
    Case("parity with no band", PARITY + "?sigma_threshold=0"),
    *(
        Case(f"parity with {query}", f"{PARITY}?{query}", expect=422, by="python")
        for query in ("unit_price_threshold_pct=-1", "sigma_threshold=x", "top_drivers=0", "top_drivers=101")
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
    Case("a package before the opening", PACKAGES + BEFORE, check=lambda body: body["cost_line_ids"] is None),
    Case("a copied package", PACKAGES + MIRROR, expect=404),
    Case("an unknown package", PACKAGES + NONE, expect=404),
    Case("a package of somebody else", PACKAGES + OPEN, who="stranger", expect=404),
    Case("a package of the default company", PACKAGES + FOREIGN, who="clerk"),
    Case("a package id in capitals", PACKAGES + "7B1D0000-0000-4000-8000-000000000001", by="python"),
    *of_package(
        "dashboard",
        "/dashboard",
        check=lambda body: (
            (body["invitations_count"], body["submissions_count"], body["declined_count"]) == (3, 3, 1)
            and (body["open_questions_count"], body["answered_questions_count"]) == (2, 1)
        ),
    ),
    *of_package("board", "/qa-board", check=lambda body: len(body["entries"]) == 3),
    *(
        Case(f"board of bidder {letter}", f"{PACKAGES}{OPEN}/qa-board?bidder_id={who}", check=check)
        for letter, who, check in (
            ("A", BIDDER_A, lambda body: len(body["entries"]) == 2),
            ("B", BIDDER_B, lambda body: len(body["entries"]) == 2),
            ("C", BIDDER_C, lambda body: len(body["entries"]) == 1),
        )
    ),
    Case("board of a bidder that is none", PACKAGES + OPEN + "/qa-board?bidder_id=x", expect=422, by="python"),
    *of_package("comparison", "/comparison", check=lambda body: body["normalized_high"] == "1107.75"),
    *of_package(
        "matrix",
        "/leveling-matrix",
        check=lambda body: (
            len(body["rows"]) == 3
            and len(body["bidder_ids"]) == 3
            and [cell["is_low"] for cell in body["rows"][0]["cells"]] == [True, True, False]
            and body["rows"][0]["cells"][2]["total_price"] == "0"
            and body["rows"][1]["unit_label"] == "cu ft"
        ),
    ),
    *under("lines", LINES, check=count(3)),
    *under("bidders", BIDDERS, check=count(4)),
    *under("invitations", INVITATIONS, check=lambda body: len(body) == 3 and "token_hash" not in body[0]),
    Case("invitations by status", INVITATIONS + OPEN + "&status=declined", check=count(1)),
    Case("invitations by an empty status", INVITATIONS + OPEN + "&status=", check=count(0)),
    *under("submissions", SUBMISSIONS, check=count(3)),
    *under("questions", QUESTIONS, check=count(3)),
    Case("prices of a submission", PRICES + SUB_A, check=count(4)),
    Case("prices before the opening", PRICES + SUB_BEFORE, check=count(1)),
    Case("prices of a submission without lines", PRICES + SUB_OUT, check=count(0)),
    Case("prices of a copied submission", PRICES + SUB_MIRROR, expect=404, by="python"),
    Case("prices of an unknown submission", PRICES + NONE, expect=404, by="python"),
    Case("prices, somebody else's project", PRICES + SUB_A, who="stranger", expect=404),
    Case("prices without a submission", API + "submission-lines/", expect=422, by="python"),
    *of_comparison("plugs", "/plugs", check=lambda body: body["total"] == 2 and body["limit"] == 1000),
    Case("a page of plugs", COMPARISONS + COMPARED + "/plugs?offset=1&limit=1", check=lambda b: len(b["items"]) == 1),
    Case("plugs after the end", COMPARISONS + COMPARED + "/plugs?offset=9", check=lambda body: body["items"] == []),
    Case("plugs with a bad limit", COMPARISONS + COMPARED + "/plugs?limit=5001", expect=422, by="python"),
    *of_comparison("table", "/leveling-table", check=lambda body: [row["rank"] for row in body["rows"]] == [1, 2]),
    *FIGURES,
    *REQUESTS,
    Case(
        "an old tender package",
        RESOLVE.format("oe_tendering_package", OLD_TENDER),
        check=lambda b: b["source"] == "tendering",
    ),
    Case("an old request", RESOLVE.format("oe_rfq_rfq", OLD_RFQ), check=lambda b: b["source"] == "native"),
    Case(
        "an old package of another owner",
        RESOLVE.format("oe_rfq_rfq", OLD_THEIRS),
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("an old id nothing was copied from", RESOLVE.format("oe_rfq_rfq", ID.format(999)), expect=404, by="python"),
    Case("an old id of the other table", RESOLVE.format("oe_rfq_rfq", OLD_TENDER), expect=404, by="python"),
    Case("an unknown old table", RESOLVE.format("oe_boq_boq", OLD_TENDER), expect=422, by="python"),
    Case("no old id", API + "tenders/resolve/?source_table=oe_rfq_rfq", expect=422, by="python"),
]
LARGE = [MINE + "&limit=500"]
