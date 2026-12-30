"""Variations: notices, requests, orders, site measurements, daywork, claims and final accounts."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

NOTICE, REQUEST, ORDER, MEASUREMENT, DAYWORK, DISRUPTION, EXTENSION, ACCOUNT = TABLES = [
    "oe_variations_notice",
    "oe_variations_request",
    "oe_variations_order",
    "oe_variations_site_measurement",
    "oe_variations_daywork_sheet",
    "oe_variations_disruption_claim",
    "oe_variations_eot_claim",
    "oe_variations_final_account",
]
ROOT = "/api/v1/variations/"
NOTICES, REQUESTS, ORDERS = ROOT + "notices/", ROOT + "variation-requests/", ROOT + "variation-orders/"
MEASUREMENTS, DAYWORKS = ROOT + "site-measurements/", ROOT + "daywork-sheets/"
DISRUPTIONS, EXTENSIONS = ROOT + "disruption-claims/", ROOT + "eot-claims/"
ACCOUNTS, STANDARDS = ROOT + "final-accounts/", ROOT + "contract-standards"
SOURCE = NOTICES + "by-source/rfi/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8006-00000000000{}"
FULL, NULLS, FOREIGN, ORIGIN = (ID.format(i) for i in range(4))
ENCODED = f"{NOTICES}by-source/Baustelle%3A%20S%C3%BCd%20100%25/{ORIGIN}?project_id={{mine}}"
UNKNOWN = ID.format(9)
SHARED = "?project_id={shared}"

#: What a row cannot do without.
PLAIN: dict[str, dict[str, Any]] = {
    NOTICE: {
        "code": "?",
        "title": "",
        "description": "",
        "recipient_type": "owner",
        "recipient_name": "",
        "response_summary": "",
        "status": "issued",
        "source_ref": "",
        "metadata": "{}",
    },
    REQUEST: {
        "code": "?",
        "title": "",
        "description": "",
        "classification": "scope_change",
        "urgency": "med",
        "estimated_cost_impact": Decimal("0"),
        "estimated_schedule_days": 0,
        "currency": "",
        "status": "draft",
        "decision_notes": "",
        "agreed_basis": "",
        "agreed_variance_note": "",
        "contract_standard": "",
        "contract_clause_ref": "",
        "metadata": "{}",
    },
    ORDER: {
        "code": "?",
        "title": "",
        "final_cost_impact": Decimal("0"),
        "final_schedule_days": 0,
        "currency": "",
        "status": "issued",
        "contract_standard": "",
        "contract_clause_ref": "",
        "metadata": "{}",
    },
    MEASUREMENT: {
        "location": "",
        "item_description": "",
        "unit": "",
        "measured_quantity": Decimal("0"),
        "owner_signature_ref": "",
        "photos": "[]",
        "notes": "",
    },
    DAYWORK: {
        "sheet_number": "?",
        "description": "",
        "subtotal_amount": Decimal("0"),
        "markup_percent": Decimal("0"),
        "total_amount": Decimal("0"),
        "currency": "",
        "status": "draft",
        "owner_signature_ref": "",
    },
    DISRUPTION: {
        "description": "",
        "root_cause": "",
        "cost_amount": Decimal("0"),
        "schedule_days": 0,
        "currency": "",
        "evidence_refs": "[]",
        "status": "draft",
        "notes": "",
        "unit_of_measure": "",
    },
    EXTENSION: {
        "description": "",
        "root_cause_category": "neutral",
        "requested_days": 0,
        "critical_path_impact": False,
        "status": "draft",
        "decision_notes": "",
        "affected_activity_ref": "",
    },
    ACCOUNT: {
        "original_contract_value": Decimal("0"),
        "variations_total": Decimal("0"),
        "daywork_total": Decimal("0"),
        "claims_total": Decimal("0"),
        "retention_held": Decimal("0"),
        "retention_released": Decimal("0"),
        "final_value": Decimal("0"),
        "currency": "",
        "status": "draft",
    },
}
#: The column that names a row, so that a check can tell the rows apart.
NAMED = {
    NOTICE: "description",
    REQUEST: "description",
    ORDER: "title",
    MEASUREMENT: "notes",
    DAYWORK: "description",
    DISRUPTION: "description",
    EXTENSION: "description",
}


async def seed(world: World) -> None:
    async def add(table: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            **PLAIN[table],
            "project_id": world.projects[project],
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        await world.add(table, **row)

    many = min(world.scale, 1000)
    for table, name in NAMED.items():
        for i in range(8, 8 + (many if table in (NOTICE, REQUEST) else 120)):
            extra: dict[str, Any] = {name: "bulk"}
            for column in ("code", "sheet_number"):
                if column in PLAIN[table]:
                    extra[column] = f"B-{i}"
            await add(table, -i, **extra)

    await add(
        NOTICE,
        1,
        id=FULL,
        code="NOT-0001",
        title="Behinderung \u2013 Gerüst",
        description='Уведомление "quoted"\n',
        raised_at="2026-05-01",
        raised_by=world.people["ben"],
        recipient_name="Bauherr",
        target_response_date="2026-05-20",
        response_received_at="2026-05-19T10:00:00",
        response_summary="ok",
        status="responded",
        reference_change_order_id=UNKNOWN,
        source_type="rfi",
        source_id=ORIGIN,
        source_ref="RFI-7",
        ball_in_court=world.people["ann"],
        response_due_date="2026-05-21",
        metadata=json.dumps({"b": 1, "a": {"z": None, "f": 0.5}}),
    )
    await add(NOTICE, 2, id=NULLS, code="NOT-0002", source_type="rfi", source_id=ORIGIN)
    await add(NOTICE, 9, "mine", code="NOT-0001", source_type="Baustelle: Süd 100%", source_id=ORIGIN)
    await add(NOTICE, 3, "foreign", id=FOREIGN, code="NOT-0001", source_type="rfi", source_id=ORIGIN)
    await add(
        REQUEST,
        1,
        id=FULL,
        code="VR-0001",
        title="Zusätzliche Dämmung",
        description="full",
        notice_id=FULL,
        requested_by=world.people["ben"],
        requested_at="2026-05-02",
        estimated_cost_impact=Decimal("9999999999999999.99"),
        estimated_schedule_days=-3,
        currency="EUR",
        status="approved",
        submitted_at="2026-05-03",
        decision_at="2026-05-04",
        decision_notes="ja",
        decided_by=world.people["ann"],
        submitted_boq_id=UNKNOWN,
        submitted_boq_total=Decimal("0"),
        submitted_boq_snapshot_id=UNKNOWN,
        agreed_cost_impact=Decimal("-0.10"),
        agreed_basis="negotiated",
        agreed_variance_note="less",
        contract_standard="VOB_B",
        contract_clause_ref="§ 2 Abs. 5",
        quotation_due_at="2026-06-01",
        assessment_due_at="2026-06-02",
        ball_in_court=world.people["ben"],
        response_due_date="2026-06-03",
        source_document_id=UNKNOWN,
        source_revision="B",
        source_page=0,
        metadata=json.dumps({"n": [1.5, None]}),
    )
    await add(REQUEST, 2, id=NULLS, code="VR-0002", description="nulls")
    await add(REQUEST, 3, "foreign", id=FOREIGN, code="VR-0001")
    await add(
        ORDER,
        1,
        id=FULL,
        code="VO-0001",
        title="full",
        variation_request_id=FULL,
        final_cost_impact=Decimal("-1234567.05"),
        final_schedule_days=12,
        currency="CHF",
        agreed_at="2026-05-05",
        signed_by=world.people["ben"],
        status="in_progress",
        reference_change_order_id=UNKNOWN,
        affected_contract_id=UNKNOWN,
        contract_standard="NEC4_ECC",
        contract_clause_ref="60.1",
        implementation_started_at="2026-05-06",
        implementation_completed_at="2026-05-07",
        ball_in_court=world.people["ann"],
        response_due_date="2026-05-08",
    )
    await add(ORDER, 2, id=NULLS, code="VO-0002", title="nulls")
    await add(ORDER, 3, "foreign", id=FOREIGN, code="VO-0001")
    await add(
        MEASUREMENT,
        1,
        id=FULL,
        notes="full",
        recorded_at="2026-05-01",
        recorded_by=world.people["ben"],
        location="Achse 3",
        item_description="Beton",
        unit="m3",
        measured_quantity=Decimal("0.000001"),
        agreed_with_owner_at="2026-05-02",
        owner_signature_ref="sig",
        photos=json.dumps(["a.jpg", "Ü.png"]),
        contract_line_id=UNKNOWN,
        variation_order_id=FULL,
    )
    await add(MEASUREMENT, 2, notes="nulls")
    await add(
        DAYWORK,
        1,
        id=FULL,
        sheet_number="DW-0001",
        description="full",
        work_date="2026-05-01",
        subtotal_amount=Decimal("100.10"),
        markup_percent=Decimal("12.50"),
        total_amount=Decimal("112.61"),
        currency="EUR",
        status="signed",
        signed_by=world.people["ben"],
        signed_at="2026-05-02",
        owner_signature_ref="sig",
        supplied_via_contract_id=UNKNOWN,
    )
    await add(DAYWORK, 2, sheet_number="DW-0002", description="nulls")
    await add(
        DISRUPTION,
        1,
        id=FULL,
        description="full",
        raised_at="2026-05-01",
        raised_by=world.people["ben"],
        claim_period_start="2026-04-01",
        claim_period_end="2026-04-30",
        root_cause="access",
        cost_amount=Decimal("45000.00"),
        schedule_days=9,
        currency="GBP",
        evidence_refs=json.dumps(["diary 1"]),
        status="decided",
        decision_at="2026-05-10",
        decided_amount=Decimal("0"),
        notes="n",
        baseline_productivity=Decimal("1.25"),
        impacted_productivity=Decimal("0.000001"),
        unit_of_measure="m2/h",
        labour_hours_lost=Decimal("320.50"),
    )
    await add(DISRUPTION, 2, description="nulls")
    await add(
        EXTENSION,
        1,
        description="full",
        raised_at="2026-05-01",
        raised_by=world.people["ben"],
        claim_period_start="2026-04-01",
        claim_period_end="2026-04-30",
        root_cause_category="employer_risk",
        requested_days=14,
        granted_days=0,
        critical_path_impact=True,
        status="granted",
        decision_at="2026-05-10",
        decision_notes="d",
        affected_activity_ref="A100",
        tia_delta_days=-2,
        tia_computed_at="2026-05-11",
    )
    await add(EXTENSION, 2, description="nulls")
    await add(
        ACCOUNT,
        1,
        id=FULL,
        original_contract_value=Decimal("1000000.00"),
        variations_total=Decimal("-2500.55"),
        daywork_total=Decimal("112.61"),
        claims_total=Decimal("0.01"),
        retention_held=Decimal("50000.00"),
        retention_released=Decimal("25000.00"),
        final_value=Decimal("997612.07"),
        currency="EUR",
        status="agreed",
        agreed_at="2026-05-12",
        closed_at="2026-05-13",
    )
    await add(ACCOUNT, 2, "own", id=NULLS)
    await add(ACCOUNT, 3, "foreign", id=FOREIGN, retention_held=Decimal("10.00"))


FULL_NOTICE = 'Уведомление "quoted"\n'


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


def first(column: str, *names: str):  # noqa: ANN201
    return lambda body: [row[column] for row in body["items"]][: len(names)] == list(names)


def register_cases(
    path: str, column: str, most: int, status: str | None, order: tuple[str, ...], found: str = "full"
) -> list[Case]:
    what, path = path.split("/")[-2], path + SHARED
    cases = [
        Case(f"{what}, newest first", path, check=first(column, *order)),
        Case(f"{what}, a page", path + "&limit=3&offset=2", check=size(3)),
        Case(f"{what}, the largest page", path + f"&limit={most}"),
        Case(f"{what}, a page after the end", path + "&offset=1000000", check=size(0)),
        Case(f"{what}, German", path + "&limit=5", headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", f"{path}&{query}", expect=422, by="python")
            for query in ("limit=0", f"limit={most + 1}", "offset=-1", "limit=x")
        ),
    ]
    if status:
        cases += [
            Case(f"{what} by status", f"{path}&status={status}", check=first(column, found)),
            Case(f"{what} by an unknown status", path + "&status=nothing", check=size(0)),
            Case(f"{what} by an empty status", path + "&status=", check=size(0)),
        ]
    return cases


def record_cases(path: str) -> list[Case]:
    what = path.split("/")[-2]
    return [
        Case(f"{what}, one", path + FULL),
        Case(f"{what}, one with little in it", path + NULLS, who="admin"),
        Case(f"{what}, one of a foreign project", path + FOREIGN, who="stranger", expect=404),
        Case(f"{what}, one of the default company", path + FOREIGN, who="clerk"),
        Case(f"{what}, one of a foreign project, administrator", path + FOREIGN, who="admin"),
        Case(f"{what}, unknown", path + UNKNOWN, expect=404, by="python"),
        Case(f"{what}, unknown, German", path + UNKNOWN, expect=404, by="python", headers={"Accept-Language": "de"}),
        Case(f"{what}, an id that is none", path + "nothing", expect=400, by="python"),
        Case(f"{what}, an id in capitals", path + FULL.upper(), by="python"),
    ]


def zero(body: Any) -> bool:
    return body[0]["amount_due"] == "0.00"


def nothing(body: Any) -> bool:
    return body == {"items": [], "total": 0, "offset": 0, "limit": 50}


LISTS = (NOTICES, REQUESTS, ORDERS, MEASUREMENTS, DAYWORKS, DISRUPTIONS, EXTENSIONS)
EMPTY = [
    *(Case(f"no {path.split('/')[-2]}", path + SHARED, check=nothing) for path in LISTS),
    Case("no notices of a source", SOURCE + ORIGIN + SHARED, check=nothing),
    Case("no final account", ACCOUNTS + SHARED, check=lambda body: body == []),
]

CASES = [
    *register_cases(NOTICES, "description", 500, "responded", ("", FULL_NOTICE), FULL_NOTICE),
    *register_cases(REQUESTS, "description", 500, "approved", ("nulls", "full")),
    *register_cases(ORDERS, "title", 200, "in_progress", ("nulls", "full")),
    *register_cases(MEASUREMENTS, "notes", 200, None, ("nulls", "full")),
    *register_cases(DAYWORKS, "description", 200, "signed", ("nulls", "full")),
    *register_cases(DISRUPTIONS, "description", 200, "decided", ("nulls", "full")),
    *register_cases(EXTENSIONS, "description", 200, "granted", ("nulls", "full")),
    *record_cases(NOTICES),
    *record_cases(REQUESTS),
    *record_cases(ORDERS),
    Case("notices of a source, oldest first", SOURCE + ORIGIN + SHARED, check=size(2)),
    Case("notices of a source, a page", SOURCE + ORIGIN + SHARED + "&limit=1&offset=1", check=size(1)),
    Case("notices of another kind", NOTICES + "by-source/field_report/" + ORIGIN + SHARED, check=size(0)),
    Case("notices of an unknown source", SOURCE + UNKNOWN + SHARED, check=size(0)),
    Case("notices of a kind with a blank", NOTICES + "by-source/site%20diary/" + ORIGIN + SHARED, check=size(0)),
    Case("notices of an encoded kind", ENCODED, check=size(1)),
    Case("notices of an encoded kind, stranger", ENCODED, who="stranger", expect=404),
    Case("notices of a kind encoded twice", ENCODED.replace("%", "%25"), check=size(0)),
    Case("a notice by an escaped id", NOTICES + FULL.replace("-", "%2D"), by="python"),
    Case(
        "a notice by an escaped id, stranger",
        NOTICES + FULL.replace("-", "%2D"),
        who="stranger",
        expect=404,
        by="python",
    ),
    Case("notices of a wildcard", SOURCE + "%25" + SHARED, expect=400, by="python"),
    Case("notices of an escaped kind", NOTICES + "by-source/r%66i/" + ORIGIN + SHARED, by="python"),
    Case("notices of a source that is none", SOURCE + "nothing" + SHARED, expect=400, by="python"),
    Case("notices of a source, no project", SOURCE + ORIGIN, expect=422, by="python"),
    Case("notices of a source, foreign", SOURCE + ORIGIN + "?project_id={foreign}", who="stranger", expect=404),
    Case("notices of a source, foreign company", SOURCE + ORIGIN + "?project_id={company}", who="clerk", expect=404),
    Case("notices of a source, administrator", SOURCE + ORIGIN + "?project_id={foreign}", who="admin", check=size(1)),
    Case("notices of a source, unknown project", SOURCE + ORIGIN + "?project_id={unknown}", expect=404),
    Case("notices of a source, a role without the permission", SOURCE + ORIGIN + SHARED, who="nobody", expect=403),
    Case("a final account, exact amounts", ACCOUNTS + SHARED, check=lambda body: body[0]["amount_due"] == "972612.07"),
    Case("a final account of zero", ACCOUNTS + "?project_id={own}", who="lead", check=zero),
    Case("no account in a project", ACCOUNTS + "?project_id={mine}", check=lambda body: body == []),
    *record_cases(ACCOUNTS),
    Case("a final account below zero", ACCOUNTS + FOREIGN, who="admin", check=lambda b: b["amount_due"] == "-10.00"),
    Case("contract standards", STANDARDS, check=lambda body: body[0] == "FIDIC_RED_2017" and len(body) == 8),
    Case("contract standards, German", STANDARDS, headers={"Accept-Language": "de"}),
]
LARGE = [REQUESTS + "?project_id={shared}&limit=500"]
