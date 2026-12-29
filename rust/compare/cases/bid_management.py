"""Bid management: packages, what hangs under them, and the comparison of their bids."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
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
    for i in range(min(world.scale, 400)):
        await package(ID.format(1000 + i), f"BP-M{i}", project="own", total_budget_estimate=Decimal(i))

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
OWN = PACKAGES + "?project_id={own}"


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
        Case(f"{name} of an id that is none", PACKAGES + "nothing" + tail, expect=422, by="python"),
    ]


def of_comparison(name: str, tail: str, **how: Any) -> list[Case]:
    return [
        Case(f"{name} of the comparison", COMPARISONS + COMPARED + tail, **how),
        Case(f"{name} of a copied comparison", COMPARISONS + COMPARED_MIRROR + tail, expect=404),
        Case(f"{name} of an unknown comparison", COMPARISONS + NONE + tail, expect=404),
        Case(f"{name}, somebody else's project", COMPARISONS + COMPARED + tail, who="stranger", expect=404),
        Case(f"{name}, default company", COMPARISONS + COMPARED_FOREIGN + tail, who="clerk"),
        Case(f"{name} of an id that is none", COMPARISONS + "nothing" + tail, expect=422, by="python"),
    ]


EMPTY = [Case("no packages", SHARED, check=count(0))]
CASES = [
    Case(
        "newest first",
        SHARED,
        check=lambda body: [item["code"] for item in body] == ["BP-3", "BP-2", "BP-1"]
        and body[2]["total_budget_estimate"] == "1234567890123456.78",
    ),
    Case("a page", OWN + "&limit=3&offset=2", who="lead", check=count(3)),
    Case("the default page", OWN, who="lead"),
    Case("the largest page", OWN + "&limit=500", who="lead"),
    Case("a page after the end", OWN + "&offset=1000000", who="lead", check=count(0)),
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
        check=lambda body: (body["invitations_count"], body["submissions_count"], body["declined_count"]) == (3, 3, 1)
        and (body["open_questions_count"], body["answered_questions_count"]) == (2, 1),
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
        check=lambda body: len(body["rows"]) == 3
        and len(body["bidder_ids"]) == 3
        and [cell["is_low"] for cell in body["rows"][0]["cells"]] == [True, True, False]
        and body["rows"][0]["cells"][2]["total_price"] == "0"
        and body["rows"][1]["unit_label"] == "cu ft",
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
]
LARGE = [OWN + "&limit=500"]
