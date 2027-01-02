"""Variations: notices, requests, orders, site measurements, daywork, claims and final accounts."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

from kit import Case, Reader, World

NOTICE, REQUEST, ORDER, MEASUREMENT, DAYWORK, DISRUPTION, EXTENSION, ACCOUNT = (
    TABLES
) = [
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
NOTICES, REQUESTS, ORDERS = (
    ROOT + "notices/",
    ROOT + "variation-requests/",
    ROOT + "variation-orders/",
)
MEASUREMENTS, DAYWORKS = ROOT + "site-measurements/", ROOT + "daywork-sheets/"
DISRUPTIONS, EXTENSIONS = ROOT + "disruption-claims/", ROOT + "eot-claims/"
ACCOUNTS, STANDARDS = ROOT + "final-accounts/", ROOT + "contract-standards"
SOURCE = NOTICES + "by-source/rfi/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8006-00000000000{}"
FULL, NULLS, FOREIGN, ORIGIN = (ID.format(i) for i in range(4))
ENCODED = (
    f"{NOTICES}by-source/Baustelle%3A%20S%C3%BCd%20100%25/{ORIGIN}?project_id={{mine}}"
)
UNKNOWN = ID.format(9)
COST, SCHEDULE, LINE = (
    "oe_variations_cost_impact",
    "oe_variations_schedule_impact",
    "oe_variations_daywork_line",
)
CONTRACT = ID.format(8)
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
#: The same for the lines, which belong to an order or a sheet.
LINES: dict[str, dict[str, Any]] = {
    COST: {
        "category": "material",
        "description": "",
        "quantity": Decimal("2"),
        "unit": "m",
        "unit_rate": Decimal("50"),
        "total": Decimal("100.00"),
        "currency": "CHF",
        "source": "manual",
    },
    SCHEDULE: {
        "affected_activity_ref": "A1",
        "days_added": 3,
        "is_critical_path": False,
        "justification": "",
    },
    LINE: {
        "line_type": "labor",
        "description": "",
        "quantity": Decimal("2"),
        "unit": "h",
        "unit_rate": Decimal("50"),
        "total": Decimal("100.00"),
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


def wid(number: int) -> str:
    return f"7c2e0000-0000-4000-8007-{number:012d}"


#: What "{notice_id_shared}" and the like stand for. Other case files use the same names, so these are
#: set only while this module is compared.
OBJECTS: dict[str, str] = {}
BEFORE: dict[str, str | None] = {}
#: Records in a state that decides what may still be done, all in the project "shared".
(
    AGREED_DISRUPTION,
    GRANTED_EOT,
    COMPLETED,
    VOIDED,
    BILLED,
    DISPUTED,
    CONVERTED,
    REJECTED,
    ODD_SHEET,
) = (wid(i) for i in range(1, 10))
HOST_ORDER, HOST_SHEET = "{host_order_shared}", "{host_sheet_shared}"
STARTABLE, VOIDABLE, RUNNING = (wid(i) for i in range(41, 44))


async def arrive(world: World) -> None:
    BEFORE.update({name: world.objects.get(name) for name in OBJECTS})
    world.objects.update(OBJECTS)


async def leave(world: World) -> None:
    for name, value in BEFORE.items():
        if value is None:
            world.objects.pop(name, None)
        else:
            world.objects[name] = value


#: Records of the company's project that have already moved on: name, table, id, values.
LATER: list[tuple[str, str, str, dict[str, Any]]] = [
    ("acknowledged", NOTICE, wid(901), {"code": "W-9", "status": "acknowledged"}),
    ("signed_sheet", DAYWORK, wid(902), {"sheet_number": "W-9", "status": "signed"}),
    ("submitted_claim", DISRUPTION, wid(903), {"status": "submitted"}),
    ("submitted_eot", EXTENSION, wid(904), {"status": "submitted"}),
    (
        "submitted_vr",
        REQUEST,
        wid(907),
        {"code": "W-9", "status": "submitted", "currency": "EUR"},
    ),
]
#: The same where ann and the manager may change it.
LATER_SHARED = [
    ("submitted_claim_shared", DISRUPTION, wid(905), {"status": "submitted"}),
    ("submitted_eot_shared", EXTENSION, wid(906), {"status": "submitted"}),
    (
        "submitted_vr_shared",
        REQUEST,
        wid(908),
        {"code": "W-9", "status": "submitted", "currency": "EUR"},
    ),
]


DECIDED, LARGE_VR, PRICED, REVIEWED = (wid(i) for i in range(951, 955))

#: One moment for each seeded record.
SEEDED = count()


async def seed_writes(world: World) -> None:
    """Records for the writes, older than all the reads look at first."""

    async def add(table: str, id: str, project: str, **values: Any) -> None:
        when = START - timedelta(days=30) + timedelta(seconds=next(SEEDED))
        row = {
            **PLAIN[table],
            "project_id": world.projects[project],
            "created_at": when,
            "updated_at": when,
        }
        await world.add(table, id=id, **row | values)

    async def line(table: str, id: str, parent: dict[str, str], **values: Any) -> None:
        when = START - timedelta(days=30)
        await world.add(
            table,
            id=id,
            created_at=when,
            updated_at=when,
            **parent,
            **LINES[table] | values,
        )

    reads = {("fa", "own"): NULLS, ("fa", "shared"): FULL, ("fa", "foreign"): FOREIGN}
    for at, project in enumerate(("own", "shared", "company", "foreign", "archived")):
        ids = {
            name: wid(100 * (at + 1) + i)
            for i, name in enumerate(
                [
                    "notice",
                    "vr",
                    "vo",
                    "sm",
                    "sheet",
                    "claim",
                    "fa",
                    "line",
                    "host_order",
                    "host_sheet",
                ]
            )
        }
        ids |= {name: id for (name, where), id in reads.items() if where == project}
        for name, id in ids.items():
            OBJECTS[
                f"{name if name.startswith('host') else name + '_id'}_{project}"
            ] = id
        await add(NOTICE, ids["notice"], project, code="W-1", description="write")
        await add(REQUEST, ids["vr"], project, code="W-1", description="write")
        await add(ORDER, ids["vo"], project, code="W-1", title="write", currency="EUR")
        await add(
            ORDER, ids["host_order"], project, code="W-2", title="write", currency="CHF"
        )
        await add(
            MEASUREMENT,
            ids["sm"],
            project,
            notes="write",
            measured_quantity=Decimal("2.5"),
        )
        await add(
            DAYWORK,
            ids["sheet"],
            project,
            sheet_number="W-1",
            description="write",
            markup_percent=Decimal("10"),
        )
        await add(
            DAYWORK,
            ids["host_sheet"],
            project,
            sheet_number="W-2",
            description="write",
            markup_percent=Decimal("12.5"),
        )
        await add(DISRUPTION, ids["claim"], project, description="write")
        await add(EXTENSION, ids["claim"], project, description="write")
        if ("fa", project) not in reads:
            # One account is agreed, so that a closing has something to close.
            agreed = {"status": "agreed"} if project == "company" else {}
            await add(ACCOUNT, ids["fa"], project, **agreed)
        order, sheet = (
            {"variation_order_id": ids["host_order"]},
            {"sheet_id": ids["host_sheet"]},
        )
        await line(COST, ids["line"], order)
        await line(SCHEDULE, ids["line"], order)
        await line(LINE, ids["line"], sheet)
    await add(
        DISRUPTION, AGREED_DISRUPTION, "shared", description="write", status="agreed"
    )
    await add(EXTENSION, GRANTED_EOT, "shared", description="write", status="granted")
    await add(ORDER, COMPLETED, "shared", code="W-3", title="write", status="completed")
    for project, records in (("company", LATER), ("shared", LATER_SHARED)):
        for name, table, id, more in records:
            OBJECTS[name] = id
            await add(table, id, project, description="write", **more)
    await add(ORDER, VOIDED, "shared", code="W-4", title="write", status="voided")
    await add(
        REQUEST,
        CONVERTED,
        "shared",
        code="W-3",
        description="write",
        status="converted_to_vo",
    )
    await add(
        REQUEST, REJECTED, "shared", code="W-4", description="write", status="rejected"
    )
    await add(
        DAYWORK,
        BILLED,
        "shared",
        sheet_number="W-3",
        description="write",
        status="billed",
    )
    await add(
        DAYWORK,
        DISPUTED,
        "shared",
        sheet_number="W-4",
        description="write",
        status="disputed",
    )
    await add(
        DAYWORK,
        ODD_SHEET,
        "shared",
        sheet_number="W-5",
        description="write",
        markup_percent=Decimal("0.5"),
    )
    await line(
        LINE,
        wid(21),
        {"sheet_id": ODD_SHEET},
        quantity=Decimal("1"),
        total=Decimal("1.00"),
    )
    await line(LINE, wid(22), {"sheet_id": BILLED})
    for id, code, values in (
        (STARTABLE, "M-1", {}),
        (
            VOIDABLE,
            "M-2",
            {
                "metadata": json.dumps(
                    {"note": "Süd", "void_reason": "old", "rate": 2.5}
                )
            },
        ),
        (RUNNING, "M-3", {"status": "in_progress"}),
    ):
        await add(
            ORDER, id, "shared", code=code, title="move", currency="EUR", **values
        )

    when = START - timedelta(days=20)
    for number, (id, code, values) in enumerate(
        (
            (DECIDED, "D-1", {"status": "approved"}),
            (
                LARGE_VR,
                "D-2",
                {"status": "submitted", "estimated_cost_impact": Decimal("250000")},
            ),
            (
                PRICED,
                "D-3",
                {
                    "status": "submitted",
                    "submitted_boq_total": Decimal("1000"),
                    "estimated_cost_impact": 10,
                },
            ),
            (
                REVIEWED,
                "D-4",
                {"status": "under_review", "estimated_cost_impact": Decimal("99.99")},
            ),
        )
    ):
        row = {
            **PLAIN[REQUEST],
            "project_id": world.projects["shared"],
            "code": code,
            "description": "decide",
        }
        moment = when + timedelta(seconds=number)
        await world.add(
            REQUEST, id=id, **row | values, created_at=moment, updated_at=moment
        )


async def seed(world: World) -> None:
    await seed_writes(world)

    # A contract of another module's table, in a project whose contracts no other check counts.
    await world.add(
        "oe_contracts_contract",
        id=CONTRACT,
        project_id=world.projects["own"],
        code="VAR-IMPACT",
        title="Impact",
        contract_type="lump_sum",
        counterparty_type="client",
        total_value=Decimal("5000.5"),
        original_contract_value=Decimal("0"),
        currency="EUR",
        retention_percent=Decimal("0"),
        retention_release_event="completion",
        status="draft",
    )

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
    await add(
        NOTICE,
        9,
        "mine",
        code="NOT-0001",
        source_type="Baustelle: Süd 100%",
        source_id=ORIGIN,
    )
    await add(
        NOTICE,
        3,
        "foreign",
        id=FOREIGN,
        code="NOT-0001",
        source_type="rfi",
        source_id=ORIGIN,
    )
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
    await add(
        REQUEST,
        2,
        id=NULLS,
        code="VR-0002",
        description="nulls",
        quotation_due_at="2000-01-01",
        assessment_due_at="2999-01-01T12:00:00",
    )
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
        affected_contract_id=CONTRACT,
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
    return lambda body: (
        [row[column] for row in body["items"]][: len(names)] == list(names)
    )


def register_cases(
    path: str,
    column: str,
    most: int,
    status: str | None,
    order: tuple[str, ...],
    found: str = "full",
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
            Case(
                f"{what} by status",
                f"{path}&status={status}",
                check=first(column, found),
            ),
            Case(
                f"{what} by an unknown status", path + "&status=nothing", check=size(0)
            ),
            Case(f"{what} by an empty status", path + "&status=", check=size(0)),
        ]
    return cases


def record_cases(path: str) -> list[Case]:
    what = path.split("/")[-2]
    return [
        Case(f"{what}, one", path + FULL),
        Case(f"{what}, one with little in it", path + NULLS, who="admin"),
        Case(
            f"{what}, one of a foreign project",
            path + FOREIGN,
            who="stranger",
            expect=404,
        ),
        Case(f"{what}, one of the default company", path + FOREIGN, who="clerk"),
        Case(
            f"{what}, one of a foreign project, administrator",
            path + FOREIGN,
            who="admin",
        ),
        Case(f"{what}, unknown", path + UNKNOWN, expect=404, by="python"),
        Case(
            f"{what}, unknown, German",
            path + UNKNOWN,
            expect=404,
            by="python",
            headers={"Accept-Language": "de"},
        ),
        Case(f"{what}, an id that is none", path + "nothing", expect=400, by="python"),
        Case(f"{what}, an id in capitals", path + FULL.upper(), by="python"),
    ]


def zero(body: Any) -> bool:
    return body[0]["amount_due"] == "0.00"


def nothing(body: Any) -> bool:
    return body == {"items": [], "total": 0, "offset": 0, "limit": 50}


LISTS = (NOTICES, REQUESTS, ORDERS, MEASUREMENTS, DAYWORKS, DISRUPTIONS, EXTENSIONS)
EMPTY = [
    *(
        Case(f"no {path.split('/')[-2]}", path + SHARED, check=nothing)
        for path in LISTS
    ),
    Case("no notices of a source", SOURCE + ORIGIN + SHARED, check=nothing),
    Case("no final account", ACCOUNTS + SHARED, check=lambda body: body == []),
]

CASES = [
    *register_cases(
        NOTICES, "description", 500, "responded", ("", FULL_NOTICE), FULL_NOTICE
    ),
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
    Case(
        "notices of a source, a page",
        SOURCE + ORIGIN + SHARED + "&limit=1&offset=1",
        check=size(1),
    ),
    Case(
        "notices of another kind",
        NOTICES + "by-source/field_report/" + ORIGIN + SHARED,
        check=size(0),
    ),
    Case("notices of an unknown source", SOURCE + UNKNOWN + SHARED, check=size(0)),
    Case(
        "notices of a kind with a blank",
        NOTICES + "by-source/site%20diary/" + ORIGIN + SHARED,
        check=size(0),
    ),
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
    Case(
        "notices of an escaped kind",
        NOTICES + "by-source/r%66i/" + ORIGIN + SHARED,
        by="python",
    ),
    Case(
        "notices of a source that is none",
        SOURCE + "nothing" + SHARED,
        expect=400,
        by="python",
    ),
    Case("notices of a source, no project", SOURCE + ORIGIN, expect=422, by="python"),
    Case(
        "notices of a source, foreign",
        SOURCE + ORIGIN + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "notices of a source, foreign company",
        SOURCE + ORIGIN + "?project_id={company}",
        who="clerk",
        expect=404,
    ),
    Case(
        "notices of a source, administrator",
        SOURCE + ORIGIN + "?project_id={foreign}",
        who="admin",
        check=size(1),
    ),
    Case(
        "notices of a source, unknown project",
        SOURCE + ORIGIN + "?project_id={unknown}",
        expect=404,
    ),
    Case(
        "notices of a source, a role without the permission",
        SOURCE + ORIGIN + SHARED,
        who="nobody",
        expect=403,
    ),
    Case(
        "a final account, exact amounts",
        ACCOUNTS + SHARED,
        check=lambda body: body[0]["amount_due"] == "972612.07",
    ),
    Case(
        "a final account of zero",
        ACCOUNTS + "?project_id={own}",
        who="lead",
        check=zero,
    ),
    Case(
        "no account in a project",
        ACCOUNTS + "?project_id={mine}",
        check=lambda body: body == [],
    ),
    *record_cases(ACCOUNTS),
    Case(
        "a final account below zero",
        ACCOUNTS + FOREIGN,
        who="admin",
        check=lambda b: b["amount_due"] == "-10.00",
    ),
    Case(
        "contract standards",
        STANDARDS,
        check=lambda body: body[0] == "FIDIC_RED_2017" and len(body) == 8,
    ),
    Case("contract standards, German", STANDARDS, headers={"Accept-Language": "de"}),
]
LARGE = [REQUESTS + "?project_id={shared}&limit=500"]

# ── Writes ───────────────────────────────────────────────────────────────

FORWARDS_MISSING = True
COSTS, SCHEDULES = ROOT + "variation-cost-impacts", ROOT + "variation-schedule-impacts"
DAYLINES = ROOT + "daywork-sheet-lines"
GERMAN = {"Accept-Language": "de"}

#: The routes that only remove: path, name in the path, table.
REMOVED = [
    (NOTICES, "notice_id", NOTICE),
    (REQUESTS, "vr_id", REQUEST),
    (ORDERS, "vo_id", ORDER),
    (MEASUREMENTS, "sm_id", MEASUREMENT),
    (DAYWORKS, "sheet_id", DAYWORK),
    (DISRUPTIONS, "claim_id", DISRUPTION),
    (EXTENSIONS, "claim_id", EXTENSION),
    (ACCOUNTS, "fa_id", ACCOUNT),
    (COSTS + "/", "line_id", COST),
    (SCHEDULES + "/", "line_id", SCHEDULE),
    (DAYLINES + "/", "line_id", LINE),
]
BASE = {
    f"POST {DAYWORKS}{{sheet_id}}/bill": f"{DAYWORKS}{FULL}/bill",
    **{
        f"POST {DISRUPTIONS}{{claim_id}}/{step}": f"{DISRUPTIONS}{{submitted_claim_shared}}/{step}"
        for step in ("review", "decide")
    },
    **{
        f"POST {EXTENSIONS}{{claim_id}}/{step}": f"{EXTENSIONS}{{submitted_eot_shared}}/{step}"
        for step in ("review", "grant", "reject")
    },
    f"POST {ACCOUNTS}{{fa_id}}/close": ACCOUNTS + "{fa_id_shared}/close",
}
BODY = {
    f"POST {COSTS}/": {
        "variation_order_id": "{vo_id}",
        "quantity": "2",
        "unit_rate": "10",
    },
    f"POST {SCHEDULES}/": {"variation_order_id": "{vo_id}", "days_added": 2},
    f"POST {DAYLINES}/": {"sheet_id": "{sheet_id}", "quantity": "2", "unit_rate": "10"},
    f"PATCH {COSTS}/{{line_id}}": {"quantity": "3"},
    f"PATCH {SCHEDULES}/{{line_id}}": {"days_added": 5},
    f"PATCH {DAYLINES}/{{line_id}}": {"quantity": "3"},
    f"PATCH {MEASUREMENTS}{{sm_id}}": {"notes": "neu"},
}
MISSING = {f"POST {ACCOUNTS}": "rust"}
RECORDS = dict.fromkeys([*BODY, f"POST {ACCOUNTS}"], True) | {
    f"DELETE {path}{{{name}}}": True for path, name, _ in REMOVED
}


def leaves(*changes: str) -> dict[str, int]:
    return dict.fromkeys(changes, 1)


def refused(
    name: str, method: str, path: str, expect: int, body: Any = None, **how: Any
) -> list[Case]:
    """A refusal Python words, in two languages."""
    how = {
        "method": method,
        "expect": expect,
        "by": "python",
        "leaves": {},
        "who": "manager",
        "body": body,
    } | how
    return [
        Case(name, path, **how),
        Case(f"{name}, German", path, headers=GERMAN, **how),
    ]


def removals(path: str, name: str, table: str) -> list[Case]:
    one, what = f"{path}{{{name}_shared}}", table.removeprefix("oe_variations_")
    gone = [f"DELETE {table}"] + (
        ["UPDATE oe_variations_daywork_sheet"] if table == LINE else []
    )
    how: dict[str, Any] = {
        "method": "DELETE",
        "who": "manager",
        "expect": 204,
        "leaves": leaves(*gone),
    }
    return [
        Case(f"{what}, removed", one, **how),
        Case(f"{what}, removed twice", one, again=404, **how),
        Case(f"{what}, removed at once", one, together=3, statuses=(204, 404), **how),
        *refused(f"{what}, removing an unknown one", "DELETE", path + UNKNOWN, 404),
        Case(
            f"{what}, removing no id",
            path + "nothing",
            method="DELETE",
            who="manager",
            expect=0,
            by="python",
            leaves={},
        ),
    ]


def post(
    name: str, path: str, body: dict[str, Any], expect: int = 201, **how: Any
) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def patch(
    name: str, path: str, body: dict[str, Any], expect: int = 200, **how: Any
) -> Case:
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def shows(**values: Any):  # noqa: ANN201
    return lambda body: all(body[name] == value for name, value in values.items())


def created_lines() -> list[Case]:
    cost = {"variation_order_id": HOST_ORDER}
    full_cost = cost | {
        "category": " labor ",
        "description": " Aushub Ü ",
        "quantity": "1.2345678",
        "unit": "m3",
        "unit_rate": 10.005,
        "currency": "",
        "source": "from_bom",
    }
    full_schedule = cost | {
        "affected_activity_ref": " A100 ",
        "original_finish_date": "2026-05-01",
        "revised_finish_date": "kein Datum",
        "days_added": -3650,
        "is_critical_path": True,
        "justification": "Frost",
    }
    daywork = {"sheet_id": HOST_SHEET}
    full_daywork = daywork | {
        "line_type": "equipment",
        "description": " Bagger ",
        "quantity": "1.5",
        "unit": "h",
        "unit_rate": "10.005",
        "worker_name": " J. Müller ",
        "equipment_code": "EX-1",
    }
    swept = leaves(f"INSERT {LINE}", f"UPDATE {DAYWORK}")
    cases = []
    for what, path, least, full, table, extra in (
        ("cost line", COSTS + "/", cost, full_cost, COST, []),
        ("schedule line", SCHEDULES + "/", cost, full_schedule, SCHEDULE, []),
        (
            "daywork line",
            DAYLINES + "/",
            daywork,
            full_daywork,
            LINE,
            [f"UPDATE {DAYWORK}"],
        ),
    ):
        left = leaves(f"INSERT {table}", *extra)
        nothing_due = least | ({} if table == SCHEDULE else {"quantity": "0"})
        cases += [
            post(f"{what}, every field", path, full, leaves=left),
            post(f"{what}, defaults", path, least, leaves=left),
            post(
                f"{what}, twice",
                path,
                full,
                again=201,
                leaves=left | {f"INSERT {table}": 2},
            ),
            # Python sums the lines without a lock, so lines added at once may not add to the total.
            post(
                f"{what}, three at once",
                path,
                nothing_due,
                together=3,
                leaves=left | {f"INSERT {table}": 3},
            ),
            post(
                f"{what}, bad value",
                path,
                least | {"description": 5, "justification": 5},
                422,
                by="python",
                leaves={},
            ),
            post(f"{what}, without its parent", path, {}, 422, by="python", leaves={}),
        ]
        parent = next(iter(least))
        cases += refused(
            f"{what} of an unknown parent", "POST", path, 404, {parent: UNKNOWN}
        )
        foreign = (
            "{host_order_shared}" if parent == "variation_order_id" else HOST_SHEET
        )
        cases.append(
            post(
                f"{what} in a project of someone else",
                path,
                {parent: foreign},
                404,
                who="stranger",
                leaves={},
            )
        )
    return [
        *cases,
        post(
            "cost line, the currency of the order",
            COSTS + "/",
            cost,
            leaves=leaves(f"INSERT {COST}"),
            check=shows(currency="CHF", quantity="0", total="0.00"),
        ),
        post(
            "cost line, numbers as sent",
            COSTS + "/",
            full_cost,
            leaves=leaves(f"INSERT {COST}"),
            check=shows(quantity="1.2345678", total="12.35", category="labor"),
        ),
        post(
            "daywork line, half a cent of markup",
            DAYLINES + "/",
            {"sheet_id": ODD_SHEET},
            leaves=swept,
        ),
        post(
            "daywork line on a disputed sheet",
            DAYLINES + "/",
            {"sheet_id": DISPUTED, "quantity": 1},
            leaves=swept,
        ),
        *refused(
            "daywork line on a signed sheet",
            "POST",
            DAYLINES + "/",
            409,
            {"sheet_id": FULL},
        ),
        *refused(
            "daywork line on a billed sheet",
            "POST",
            DAYLINES + "/",
            409,
            {"sheet_id": BILLED},
        ),
    ]


def changed_lines() -> list[Case]:
    cases = []
    one = {
        table: f"{root}/{{line_id_shared}}"
        for table, root in ((COST, COSTS), (SCHEDULE, SCHEDULES), (LINE, DAYLINES))
    }
    full = {
        COST: {
            "category": "profit",
            "description": " neu ",
            "quantity": "0.0000015",
            "unit": "kg",
            "unit_rate": "1000000",
            "currency": "EUR",
            "source": "from_estimate",
        },
        SCHEDULE: {
            "affected_activity_ref": "B2",
            "original_finish_date": "2026-06-01",
            "revised_finish_date": "2026-07-01",
            "days_added": 30,
            "is_critical_path": True,
            "justification": " neu ",
        },
        LINE: {
            "line_type": "material",
            "description": " neu ",
            "quantity": "3.3333333",
            "unit": "t",
            "unit_rate": 7.5,
            "worker_name": "A. Weber",
            "equipment_code": "K-2",
        },
    }
    nullable = {
        SCHEDULE: {"original_finish_date": None, "revised_finish_date": None},
        LINE: {"worker_name": None, "equipment_code": None},
    }
    for table, path in one.items():
        what = table.removeprefix("oe_variations_")
        extra = [f"UPDATE {DAYWORK}"] if table == LINE else []
        left = leaves(f"UPDATE {table}", *extra)
        root = path.rsplit("/", 1)[0]
        cases += [
            patch(f"{what}, every field", path, full[table], leaves=left),
            patch(f"{what}, the same twice", path, full[table], again=200, leaves=left),
            patch(
                f"{what}, the same at once", path, full[table], together=3, leaves=left
            ),
            # Only the schedule line is left alone: the others write their total anew.
            patch(
                f"{what}, nothing sent",
                path,
                {},
                leaves={} if table == SCHEDULE else left,
            ),
            patch(
                f"{what}, a null it takes no",
                path,
                {"description": None, "justification": None},
                0,
                by="python",
            ),
            *refused(
                f"{what}, changing an unknown one",
                "PATCH",
                f"{root}/{UNKNOWN}",
                404,
                full[table],
            ),
        ]
        if table in nullable:
            cases.append(patch(f"{what}, nulls", path, nullable[table], leaves=left))
    sm = MEASUREMENTS + "{sm_id_shared}"
    every = {
        "recorded_at": "2026-06-01T10:00:00",
        "location": " Achse 4 ",
        "item_description": "Stahl",
        "unit": "t",
        "measured_quantity": "123.4567891",
        "agreed_with_owner_at": "",
        "owner_signature_ref": "s",
        "photos": [" b.jpg ", "Ö.png"],
        "notes": "neu",
        "contract_line_id": UNKNOWN,
        "variation_order_id": "{vo_id_shared}",
    }
    empty = dict.fromkeys(
        (
            "recorded_at",
            "agreed_with_owner_at",
            "contract_line_id",
            "variation_order_id",
        )
    )
    changed = leaves(f"UPDATE {MEASUREMENT}")
    return [
        *cases,
        patch("measurement, every field", sm, every, leaves=changed),
        patch("measurement, nulls", sm, empty, leaves=changed),
        patch(
            "measurement, agreed by a change",
            sm,
            {"agreed_with_owner_at": "2026-06-02"},
            again=409,
            leaves=changed,
        ),
        patch(
            "measurement, the same at once",
            sm,
            {"measured_quantity": 4},
            together=3,
            leaves=changed,
        ),
        patch("measurement, nothing sent", sm, {}, leaves={}),
        patch("measurement, a null it takes no", sm, {"notes": None}, 0, by="python"),
        patch(
            "measurement, an order that is none",
            sm,
            {"variation_order_id": UNKNOWN},
            0,
            by="python",
        ),
        patch(
            "measurement, too large",
            sm,
            {"measured_quantity": "1e30"},
            422,
            by="python",
            leaves={},
        ),
        *refused(
            "measurement, changing an agreed one",
            "PATCH",
            MEASUREMENTS + FULL,
            409,
            {"notes": "x"},
        ),
        *refused(
            "measurement, changing an unknown one",
            "PATCH",
            MEASUREMENTS + UNKNOWN,
            404,
            {"notes": "x"},
        ),
    ]


def kept() -> list[Case]:
    """What a state keeps from being removed, and what goes along with what is removed."""
    cases = []
    for what, path in (
        ("an approved request", REQUESTS + FULL),
        ("a converted request", REQUESTS + CONVERTED),
        ("a rejected request", REQUESTS + REJECTED),
        ("a completed order", ORDERS + COMPLETED),
        ("a voided order", ORDERS + VOIDED),
        ("an agreed measurement", MEASUREMENTS + FULL),
        ("a signed sheet", DAYWORKS + FULL),
        ("a billed sheet", DAYWORKS + BILLED),
        ("an agreed disruption claim", DISRUPTIONS + AGREED_DISRUPTION),
        ("a granted extension", EXTENSIONS + GRANTED_EOT),
        ("a line of a billed sheet", f"{DAYLINES}/{wid(22)}"),
    ):
        cases += refused(f"removing {what}", "DELETE", path, 409)
    cases += refused(
        "changing a line of a billed sheet",
        "PATCH",
        f"{DAYLINES}/{wid(22)}",
        409,
        {"quantity": 1},
    )
    how: dict[str, Any] = {"method": "DELETE", "who": "manager", "expect": 204}
    return [
        *cases,
        Case(
            "an order with its lines",
            ORDERS + HOST_ORDER,
            leaves=leaves(f"DELETE {ORDER}", f"DELETE {COST}", f"DELETE {SCHEDULE}"),
            **how,
        ),
        Case(
            "a sheet with its lines",
            DAYWORKS + HOST_SHEET,
            leaves=leaves(f"DELETE {DAYWORK}", f"DELETE {LINE}"),
            **how,
        ),
        Case(
            "a disputed sheet",
            DAYWORKS + DISPUTED,
            leaves=leaves(f"DELETE {DAYWORK}"),
            **how,
        ),
    ]


CASES += [
    *(case for route in REMOVED for case in removals(*route)),
    *created_lines(),
    *changed_lines(),
    *kept(),
]


def moves() -> list[Case]:
    """Starting and voiding an order."""
    how: dict[str, Any] = {
        "method": "POST",
        "who": "manager",
        "expect": 200,
        "leaves": leaves(f"UPDATE {ORDER}"),
    }
    why = {"reason": "  Client withdrew the instruction  "}
    cases = [
        Case("an order, started", f"{ORDERS}{STARTABLE}/start", **how),
        Case("an order, voided", f"{ORDERS}{VOIDABLE}/void", body=why, **how),
        Case(
            "a running order, voided",
            f"{ORDERS}{RUNNING}/void",
            body={"reason": "abc"},
            **how,
        ),
    ]
    cases += refused(
        "starting a completed order", "POST", f"{ORDERS}{COMPLETED}/start", 409
    )
    cases += refused(
        "voiding a voided order", "POST", f"{ORDERS}{VOIDED}/void", 409, why
    )
    cases += refused(
        "voiding with a blank reason",
        "POST",
        f"{ORDERS}{{vo_id_shared}}/void",
        422,
        {"reason": "  a  "},
    )
    cases += refused(
        "voiding without a reason", "POST", f"{ORDERS}{{vo_id_shared}}/void", 422, {}
    )
    cases += refused(
        "starting an order that is not there", "POST", f"{ORDERS}{UNKNOWN}/start", 404
    )
    return cases


CASES += moves()
MOMENTS = {
    f"{ORDERS}{STARTABLE}/start": ("implementation_started_at",),
    f"{ORDERS}{VOIDABLE}/void": ("voided_at",),
    f"{ORDERS}{RUNNING}/void": ("voided_at",),
}

TIMER = ROOT + "requests/{}/nec4-timer"
IMPACT = ORDERS + "{}/contract-impact"


def overdue(quotation: bool, assessment: bool):  # noqa: ANN201
    return lambda body: (
        (body["quotation_overdue"], body["assessment_overdue"])
        == (quotation, assessment)
    )


CASES += [
    Case("timer, answered in time", TIMER.format(FULL), check=overdue(False, False)),
    Case(
        "timer, a quotation that is late",
        TIMER.format(NULLS),
        who="admin",
        check=overdue(True, False),
    ),
    Case(
        "timer of a foreign project", TIMER.format(FOREIGN), who="stranger", expect=404
    ),
    Case("timer, unknown", TIMER.format(UNKNOWN), expect=404, by="python"),
    Case(
        "timer, a role without the permission",
        TIMER.format(FULL),
        who="nobody",
        expect=403,
    ),
    Case("timer, no sign-in", TIMER.format(FULL), who=None, expect=401),
    # The original value is zero and written "0"; the current one comes from the contract.
    Case(
        "impact",
        IMPACT.format(FULL),
        check=lambda body: body["original_contract_value"] == "0",
    ),
    Case(
        "impact without a contract",
        IMPACT.format(NULLS),
        who="admin",
        check=lambda body: not body["applied"],
    ),
    Case(
        "impact of a foreign project",
        IMPACT.format(FOREIGN),
        who="stranger",
        expect=404,
    ),
    Case("impact, unknown", IMPACT.format(UNKNOWN), expect=404, by="python"),
    Case(
        "impact, a role without the permission",
        IMPACT.format(FULL),
        who="nobody",
        expect=403,
    ),
]


# -- changes of records and the final account --------------------------------


def changes() -> list[Case]:
    kinds: list[tuple[str, str, str, str, dict[str, Any]]] = [
        (
            NOTICES,
            "notice_id",
            NOTICE,
            "notice",
            {
                "title": " Frost ",
                "description": "Boden gefroren",
                "recipient_type": "engineer",
                "recipient_name": "R. Ost",
                "target_response_date": None,
                "response_received_at": "2026-05-02",
                "response_summary": "ok",
                "status": "issued",
                "metadata": {"a": 1},
            },
        ),
        (
            REQUESTS,
            "vr_id",
            REQUEST,
            "request",
            {
                "title": "Neu",
                "classification": "regulatory",
                "urgency": "high",
                "estimated_cost_impact": "-12.50",
                "estimated_schedule_days": -5,
                "currency": "CHF",
                "decision_notes": "x",
                "source_page": 3,
                "source_revision": " B ",
                "response_due_date": None,
                "metadata": {},
            },
        ),
        (
            ORDERS,
            "vo_id",
            ORDER,
            "order",
            {
                "title": "Neu",
                "final_schedule_days": 3650,
                "currency": "USD",
                "agreed_at": "2026-05-02",
                "status": "issued",
                "implementation_started_at": None,
                "metadata": {"b": [1, 2]},
            },
        ),
        (
            DAYWORKS,
            "sheet_id",
            DAYWORK,
            "sheet",
            {
                "work_date": "2026-05-02",
                "description": " Regie ",
                "currency": "CHF",
                "owner_signature_ref": "S-1",
                "markup_percent": "7.5",
            },
        ),
        (
            DISRUPTIONS,
            "claim_id",
            DISRUPTION,
            "disruption",
            {
                "description": "Neu",
                "root_cause": "Frost",
                "cost_amount": "1234.565",
                "schedule_days": 12,
                "currency": "EUR",
                "evidence_refs": [" a ", "b"],
                "decision_at": None,
                "decided_amount": "10",
                "notes": "n",
                "status": "draft",
            },
        ),
        (
            EXTENSIONS,
            "claim_id",
            EXTENSION,
            "extension",
            {
                "description": "Neu",
                "root_cause_category": "concurrent",
                "requested_days": 14,
                "critical_path_impact": True,
                "status": "draft",
            },
        ),
    ]
    cases = []
    for path, name, table, what, body in kinds:
        one, gone = f"{path}{{{name}_shared}}", f"{path}{UNKNOWN}"
        how: dict[str, Any] = {"who": "manager", "leaves": leaves(f"UPDATE {table}")}
        cases += [
            patch(f"changing a {what}", one, body, **how),
            patch(f"changing a {what}, twice", one, body, again=200, **how),
            patch(f"changing a {what}, at once", one, body, together=3, **how),
            patch(f"changing nothing of a {what}", one, {}, who="manager", leaves={}),
            *refused(f"changing an unknown {what}", "PATCH", gone, 404, body),
            *refused(
                f"changing a {what} without the right",
                "PATCH",
                one,
                403,
                body,
                who="viewer",
            ),
            *refused(
                f"changing a {what} of a foreign project",
                "PATCH",
                f"{path}{{{name}_foreign}}",
                404,
                body,
            ),
        ]
    python: list[tuple[str, str, int, dict[str, Any]]] = [
        (
            "closing a notice by editing it",
            NOTICES + "{notice_id_shared}",
            422,
            {"status": "closed"},
        ),
        (
            "approving a request by editing it",
            REQUESTS + "{vr_id_shared}",
            422,
            {"status": "approved"},
        ),
        ("changing a converted request", REQUESTS + CONVERTED, 409, {"title": "x"}),
        ("changing a rejected request", REQUESTS + REJECTED, 409, {"title": "x"}),
        ("changing a completed order", ORDERS + COMPLETED, 409, {"title": "x"}),
        ("changing a voided order", ORDERS + VOIDED, 409, {"title": "x"}),
        (
            "completing an order by editing it",
            ORDERS + "{vo_id_shared}",
            422,
            {"status": "completed"},
        ),
        (
            "linking an unknown contract",
            ORDERS + "{vo_id_shared}",
            422,
            {"affected_contract_id": UNKNOWN},
        ),
        (
            "linking an unknown change order",
            ORDERS + "{vo_id_shared}",
            422,
            {"reference_change_order_id": UNKNOWN},
        ),
        ("changing a billed sheet", DAYWORKS + BILLED, 409, {"description": "x"}),
        (
            "billing a sheet by editing it",
            DAYWORKS + "{sheet_id_shared}",
            422,
            {"status": "billed"},
        ),
        (
            "changing an agreed claim",
            DISRUPTIONS + AGREED_DISRUPTION,
            409,
            {"notes": "x"},
        ),
        (
            "changing a granted extension",
            EXTENSIONS + GRANTED_EOT,
            409,
            {"description": "x"},
        ),
        (
            "writing a decision of an extension",
            EXTENSIONS + "{claim_id_shared}",
            422,
            {"granted_days": None},
        ),
        (
            "agreeing a claim by editing it",
            DISRUPTIONS + "{claim_id_shared}",
            422,
            {"status": "agreed"},
        ),
        (
            "a cost beyond the money columns",
            REQUESTS + "{vr_id_shared}",
            422,
            {"estimated_cost_impact": "1e15"},
        ),
        (
            "a markup above a hundred",
            DAYWORKS + "{sheet_id_shared}",
            422,
            {"markup_percent": "100.01"},
        ),
        (
            "negative days of a claim",
            DISRUPTIONS + "{claim_id_shared}",
            422,
            {"schedule_days": -1},
        ),
    ]
    for what, path, expect, body in python:
        cases += refused(what, "PATCH", path, expect, body)
    cases += [
        patch(
            "a disputed sheet back to draft",
            DAYWORKS + DISPUTED,
            {"status": "draft"},
            who="manager",
        ),
        patch(
            "a new holder of the ball",
            NOTICES + "{notice_id_shared}",
            {"ball_in_court": UNKNOWN},
            who="manager",
            by="python",
        ),
        patch(
            "a new cost of an order",
            ORDERS + "{vo_id_shared}",
            {"final_cost_impact": "5"},
            who="manager",
            by="python",
        ),
    ]
    return cases


async def no_accounts(world: World) -> None:
    """A project has one final account, so the cases every route gets need projects without one."""
    await world.db.execute(f"DELETE FROM {ACCOUNT}")


def accounts() -> list[Case]:
    one, new = (
        ACCOUNTS + "{fa_id_shared}",
        {
            "project_id": "{mine}",
            "original_contract_value": "100000.005",
            "currency": " EUR ",
            "retention_held": "500",
            "retention_released": "100",
        },
    )
    body = {
        "original_contract_value": "250000",
        "retention_held": "10.5",
        "currency": "EUR",
        "status": "agreed",
        "agreed_at": None,
    }
    how: dict[str, Any] = {"who": "manager", "leaves": leaves(f"UPDATE {ACCOUNT}")}
    open_one = {"project_id": "{mine}"}
    return [
        # Every case of the route takes its body and its preparation from this one.
        post(
            "opening the first final account of a project",
            ACCOUNTS,
            {"project_id": "{shared}"},
            before=no_accounts,
            borrowed=True,
            leaves={f"INSERT {ACCOUNT}": 1, f"UPDATE {ACCOUNT}": 1},
        ),
        # "mine" is a project the seed leaves without an account.
        post(
            "opening a final account",
            ACCOUNTS,
            open_one,
            who="admin",
            leaves={f"INSERT {ACCOUNT}": 1},
        ),
        post(
            "opening a final account, twice",
            ACCOUNTS,
            open_one,
            who="admin",
            again=409,
            leaves={f"INSERT {ACCOUNT}": 1},
        ),
        post(
            "opening a final account, at once",
            ACCOUNTS,
            open_one,
            who="admin",
            together=3,
            statuses=(201, 409),
            leaves={f"INSERT {ACCOUNT}": 1},
        ),
        post(
            "opening a final account with its money",
            ACCOUNTS,
            new,
            who="admin",
            leaves={f"INSERT {ACCOUNT}": 1},
        ),
        *refused(
            "opening a second account",
            "POST",
            ACCOUNTS,
            409,
            {"project_id": "{shared}"},
        ),
        *refused(
            "opening an account without the right",
            "POST",
            ACCOUNTS,
            403,
            open_one,
            who="viewer",
        ),
        *refused(
            "opening an account of a foreign project",
            "POST",
            ACCOUNTS,
            404,
            {"project_id": "{foreign}"},
        ),
        patch("changing a final account", one, body, **how),
        patch("changing a final account, twice", one, body, again=200, **how),
        patch("changing a final account, at once", one, body, together=3, **how),
        patch("changing nothing of a final account", one, {}, who="manager", leaves={}),
        *refused("changing an unknown account", "PATCH", ACCOUNTS + UNKNOWN, 404, body),
        *refused(
            "changing an account without the right",
            "PATCH",
            one,
            403,
            body,
            who="viewer",
        ),
        *refused(
            "changing a foreign account",
            "PATCH",
            ACCOUNTS + "{fa_id_foreign}",
            404,
            body,
        ),
        *refused(
            "closing an account by editing it", "PATCH", one, 409, {"status": "closed"}
        ),
    ]


CASES += [*changes(), *accounts()]


# -- new records and changes of state, each with its event -------------------


def moved(
    name: str, path: str, body: dict[str, Any] | None = None, **how: Any
) -> list[Case]:
    """One change of state: done, asked again, at once, and refused three ways."""
    who = how.pop("who", "manager")
    good = {"method": "POST", "body": body, "who": who} | how
    record = path[path.index("{") : path.index("}") + 1]
    return [
        Case(name, path, **good),
        Case(f"{name}, twice", path, again=409, **good),
        Case(
            f"{name}, at once",
            path,
            together=3,
            statuses=(200, 409),
            python_repeats=True,
            **good,
        ),
        *refused(f"{name}, without the right", "POST", path, 403, body, who="viewer"),
        *refused(f"{name}, unknown", "POST", path.replace(record, UNKNOWN), 404, body),
    ]


def foreign(name: str, path: str, body: dict[str, Any] | None = None) -> list[Case]:
    return refused(f"{name}, of a foreign project", "POST", path, 404, body)


def raised(
    name: str, path: str, full: dict[str, Any], bad: dict[str, Any]
) -> list[Case]:
    """One new record: every field, only the project, and the refusals."""
    mine = {"project_id": "{shared}"}
    return [
        post(f"{name}, every field", path, mine | full, who="manager"),
        post(f"{name}, the project only", path, mine, who="manager"),
        post(f"{name}, twice", path, mine, who="manager", again=201),
        *refused(f"{name}, without the right", "POST", path, 403, mine, who="viewer"),
        *refused(
            f"{name}, in a foreign project",
            "POST",
            path,
            404,
            {"project_id": "{foreign}"},
        ),
        *refused(f"{name}, a bad field", "POST", path, 422, mine | bad),
    ]


def states() -> list[Case]:
    notice = NOTICES + "{notice_id_shared}"
    sheet = DAYWORKS + "{sheet_id_shared}"
    claim = DISRUPTIONS + "{claim_id_shared}"
    eot = EXTENSIONS + "{claim_id_shared}"
    admin: dict[str, Any] = {"who": "admin"}
    cases = [
        *raised(
            "a notice",
            NOTICES,
            {
                "title": " Frost ",
                "description": "Boden gefroren",
                "raised_at": "",
                "recipient_type": "engineer",
                "recipient_name": "R. Ost",
                "target_response_date": "2026-06-01",
                "response_summary": "",
                "status": "issued",
                "source_type": "site_instruction",
                "source_ref": "SI-4",
                "metadata": {"z": 1, "a": 2},
            },
            {"recipient_type": "nobody"},
        ),
        *raised(
            "a measurement",
            MEASUREMENTS,
            {
                "location": "Achse B",
                "item_description": "Aushub",
                "unit": "m3",
                "measured_quantity": "12.1234567",
                "photos": [" a.jpg", "b.jpg"],
                "notes": "x",
                "recorded_by": "Polier",
            },
            {"measured_quantity": "viel"},
        ),
        *raised(
            "a daywork sheet",
            DAYWORKS,
            {
                "work_date": "2026-05-04",
                "description": "Regie",
                "currency": "CHF",
                "markup_percent": "12.505",
                "owner_signature_ref": "s",
            },
            {"markup_percent": "101"},
        ),
        *raised(
            "a disruption claim",
            DISRUPTIONS,
            {
                "description": "Behinderung",
                "cost_amount": "1000.000005",
                "schedule_days": 3,
                "currency": "EUR",
                "evidence_refs": ["a", "b"],
                "status": "submitted",
                "baseline_productivity": "3",
                "impacted_productivity": "2",
                "measured_quantity": "100",
                "unit_of_measure": "m2",
            },
            {"schedule_days": -1},
        ),
        post(
            "a disruption claim with no loss",
            DISRUPTIONS,
            {
                "project_id": "{shared}",
                "baseline_productivity": "2",
                "impacted_productivity": "3",
            },
            who="manager",
        ),
        *raised(
            "a claim for time",
            EXTENSIONS,
            {
                "description": "Winter",
                "root_cause_category": "concurrent",
                "requested_days": 14,
                "critical_path_impact": True,
                "status": "draft",
                "affected_activity_ref": "A-10",
            },
            {"requested_days": 4000},
        ),
        *moved("a notice acknowledged", f"{notice}/acknowledge"),
        *foreign(
            "a notice acknowledged",
            NOTICES + "{notice_id_foreign}/acknowledge",
        ),
        *moved("a notice closed", f"{notice}/close"),
        *moved(
            "a notice answered",
            NOTICES + "{acknowledged}/respond",
            {"response_summary": " ja "},
            **admin,
        ),
        *refused(
            "answering a notice not yet acknowledged",
            "POST",
            f"{notice}/respond",
            409,
            {},
        ),
        *moved("a sheet signed", f"{sheet}/sign"),
        Case(
            "a sheet with lines signed",
            DAYWORKS + "{host_sheet_shared}/sign",
            method="POST",
            who="manager",
            check=shows(total_amount="112.50"),
        ),
        *moved("a sheet disputed", f"{sheet}/dispute"),
        *moved("a sheet billed", DAYWORKS + "{signed_sheet}/bill", **admin),
        *refused("billing an unsigned sheet", "POST", f"{sheet}/bill", 409),
        *moved("a claim submitted", f"{claim}/submit"),
        *moved(
            "a claim taken into review",
            DISRUPTIONS + "{submitted_claim}/review",
            **admin,
        ),
        *moved(
            "a claim agreed",
            DISRUPTIONS + "{submitted_claim}/decide",
            {"decided_amount": "900.5", "decision_notes": "ok"},
            **admin,
        ),
        Case(
            "a claim rejected",
            DISRUPTIONS + "{submitted_claim}/decide?decision=rejected",
            method="POST",
            body={},
            who="admin",
        ),
        *moved("a claim for time submitted", f"{eot}/submit"),
        *moved(
            "a claim for time in review",
            EXTENSIONS + "{submitted_eot}/review",
            **admin,
        ),
        *moved(
            "time granted",
            EXTENSIONS + "{submitted_eot}/grant",
            {"granted_days": 7, "decision_notes": ""},
            **admin,
        ),
        *moved(
            "time refused",
            EXTENSIONS + "{submitted_eot}/reject",
            {"decision_notes": "nein", "granted_days": 3},
            **admin,
        ),
        *refused("granting a draft", "POST", f"{eot}/grant", 409, {"granted_days": 1}),
        Case(
            "an analysis of the delay",
            f"{eot}/tia",
            method="POST",
            body={"tia_delta_days": 0},
            who="manager",
        ),
        Case(
            "an analysis that says the path is hit",
            f"{eot}/tia",
            method="POST",
            body={"tia_delta_days": 5, "critical_path_impact": False},
            who="manager",
        ),
        *refused("an analysis without days", "POST", f"{eot}/tia", 422, {}),
        *refused(
            "an analysis without the right",
            "POST",
            f"{eot}/tia",
            403,
            {"tia_delta_days": 1},
            who="viewer",
        ),
        *refused(
            "an analysis of an unknown claim",
            "POST",
            f"{EXTENSIONS}{UNKNOWN}/tia",
            404,
            {"tia_delta_days": 1},
        ),
        Case(
            "a measurement agreed",
            MEASUREMENTS + "{sm_id_shared}/agree",
            method="POST",
            who="manager",
        ),
        Case(
            "a measurement agreed, at once",
            MEASUREMENTS + "{sm_id_shared}/agree",
            method="POST",
            who="manager",
            together=3,
        ),
        *refused(
            "agreeing without the right",
            "POST",
            MEASUREMENTS + "{sm_id_shared}/agree",
            403,
            who="viewer",
        ),
        *refused(
            "agreeing an unknown measurement",
            "POST",
            f"{MEASUREMENTS}{UNKNOWN}/agree",
            404,
        ),
        *foreign("agreeing a measurement", MEASUREMENTS + "{sm_id_foreign}/agree"),
        *moved("an account closed", ACCOUNTS + "{fa_id_company}/close", **admin),
        *refused(
            "closing a draft account",
            "POST",
            ACCOUNTS + "{fa_id_own}/close",
            409,
            who="admin",
        ),
    ]
    return cases


CASES += states()
MOMENTS |= {
    NOTICES: ("raised_at",),
    MEASUREMENTS: ("recorded_at",),
    DISRUPTIONS: ("raised_at",),
    EXTENSIONS: ("raised_at",),
    NOTICES + "{acknowledged}/respond": ("response_received_at",),
    DAYWORKS + "{sheet_id_shared}/sign": ("signed_at",),
    DAYWORKS + "{host_sheet_shared}/sign": ("signed_at",),
    **dict.fromkeys(
        (
            f"{DISRUPTIONS}{{submitted_claim}}/decide",
            f"{DISRUPTIONS}{{submitted_claim_shared}}/decide",
            *(
                f"{EXTENSIONS}{{{name}}}/{step}"
                for name in ("submitted_eot", "submitted_eot_shared")
                for step in ("grant", "reject")
            ),
        ),
        ("decision_at",),
    ),
    EXTENSIONS + "{claim_id_shared}/tia": ("tia_computed_at",),
    MEASUREMENTS + "{sm_id_shared}/agree": ("agreed_with_owner_at",),
    ACCOUNTS + "{fa_id_company}/close": ("closed_at",),
    ACCOUNTS + "{fa_id_shared}/close": ("closed_at",),
}


# ── A notice from a field event, and a new variation request ─────────────


def from_events() -> list[Case]:
    path = NOTICES + "from-field-event/"
    paper = {
        "project_id": "{shared}",
        "source_type": "site_instruction",
        "source_ref": " SI-7 ",
    }
    full = paper | {
        "title": "Verbal instruction",
        "description": "d",
        "recipient_type": "architect",
        "recipient_name": "A",
        "target_response_date": "2026-12-01",
    }
    return [
        post("a paper instruction, every field", path, full, who="manager"),
        post("a paper instruction, the reference only", path, paper, who="manager"),
        post(
            "an event already raised",
            path,
            {"project_id": "{shared}", "source_type": "rfi", "source_id": ORIGIN},
            who="manager",
        ),
        *refused(
            "an instruction, without the right", "POST", path, 403, paper, who="viewer"
        ),
        *refused(
            "an instruction, foreign project",
            "POST",
            path,
            404,
            paper | {"project_id": "{foreign}"},
        ),
        *refused(
            "an instruction, a bad source",
            "POST",
            path,
            422,
            paper | {"source_type": "email"},
        ),
        *refused(
            "a report with no id",
            "POST",
            path,
            422,
            paper | {"source_type": "field_report"},
        ),
        *refused(
            "an unknown entry",
            "POST",
            path,
            404,
            paper | {"source_type": "daily_diary_entry", "source_id": UNKNOWN},
        ),
    ]


def new_requests() -> list[Case]:
    mine = {"project_id": "{shared}", "title": " Wand "}
    full = mine | {
        "description": "d",
        "requested_at": "2026-11-01",
        "classification": "regulatory",
        "urgency": "high",
        "estimated_cost_impact": "1234.50",
        "estimated_schedule_days": 3,
        "currency": "EUR",
        "contract_standard": "vob_b",
        "metadata": {"z": 1, "a": 2},
    }
    nec = full | {
        "contract_standard": "NEC4_ECC",
        "quotation_due_at": "2026-12-01",
        "assessment_due_at": "2027-01-01",
    }
    return [
        post("a request, every field", REQUESTS, full, who="manager"),
        post("a request, the title only", REQUESTS, mine, who="manager"),
        post("a request, NEC4 with both dates", REQUESTS, nec, who="manager"),
        post("a request, twice", REQUESTS, mine, who="manager", again=201),
        *refused(
            "a request with nothing said",
            "POST",
            REQUESTS,
            422,
            {"project_id": "{shared}"},
        ),
        *refused(
            "a request, without the right", "POST", REQUESTS, 403, mine, who="viewer"
        ),
        *refused(
            "a request, foreign project",
            "POST",
            REQUESTS,
            404,
            mine | {"project_id": "{foreign}"},
        ),
        *refused(
            "a request, a bad urgency", "POST", REQUESTS, 422, mine | {"urgency": "now"}
        ),
    ]


CASES += [*from_events(), *new_requests()]
MOMENTS |= {NOTICES + "from-field-event/": ("raised_at",), REQUESTS: ("requested_at",)}

# Rust words these refusals itself, in the words of Python.
BY_RUST = {
    "a notice, without the right, German",
    "a measurement, without the right, German",
    "a daywork sheet, without the right, German",
    "a disruption claim, without the right, German",
    "a claim for time, without the right, German",
    "a request, without the right, German",
    "an instruction, without the right, German",
    "a notice acknowledged, without the right, German",
    "a notice acknowledged, of a foreign project",
    "a notice closed, without the right, German",
    "a notice answered, without the right, German",
    "a sheet signed, without the right, German",
    "a sheet disputed, without the right, German",
    "a sheet billed, without the right, German",
    "a claim submitted, without the right, German",
    "a claim taken into review, without the right, German",
    "a claim agreed, without the right, German",
    "a claim for time submitted, without the right, German",
    "a claim for time in review, without the right, German",
    "time granted, without the right, German",
    "time refused, without the right, German",
    "an analysis without the right, German",
    "agreeing without the right, German",
    "agreeing a measurement, of a foreign project",
    "an account closed, without the right, German",
    "changing an account without the right, German",
    "changing a foreign account",
}
BY_RUST |= {
    f"changing a {what}{how}"
    for what in ("notice", "request", "order", "sheet", "disruption", "extension")
    for how in (" without the right, German", " of a foreign project")
}
BY_RUST |= {
    "opening an account without the right, German",
    "opening an account of a foreign project",
    *(
        f"{what}, in a foreign project"
        for what in (
            "a notice",
            "a measurement",
            "a daywork sheet",
            "a disruption claim",
            "a claim for time",
        )
    ),
    "an instruction, foreign project",
    "a request, foreign project",
}
BY_RUST |= {f"{name}, German" for name in BY_RUST if "foreign" in name}
CASES = [replace(case, by="rust") if case.name in BY_RUST else case for case in CASES]

# The second of two equal changes writes its row anew, and an account is changed in two steps.
WRITTEN: dict[str, dict[str, int]] = {
    "daywork line, twice": {f"INSERT {LINE}": 2, f"UPDATE {DAYWORK}": 2},
    "cost_impact, the same twice": {f"UPDATE {COST}": 2},
    "schedule_impact, the same twice": {f"UPDATE {SCHEDULE}": 2},
    "daywork_line, the same twice": {f"UPDATE {LINE}": 2, f"UPDATE {DAYWORK}": 2},
    "changing a notice, twice": {f"UPDATE {NOTICE}": 2},
    "changing a request, twice": {f"UPDATE {REQUEST}": 2},
    "changing a order, twice": {f"UPDATE {ORDER}": 2},
    "changing a sheet, twice": {f"UPDATE {DAYWORK}": 2},
    "changing a disruption, twice": {f"UPDATE {DISRUPTION}": 2},
    "changing a extension, twice": {f"UPDATE {EXTENSION}": 2},
    **dict.fromkeys(
        (
            "opening a final account",
            "opening a final account, twice",
            "opening a final account with its money",
        ),
        {f"INSERT {ACCOUNT}": 1, f"UPDATE {ACCOUNT}": 1},
    ),
    "changing a final account": {f"UPDATE {ACCOUNT}": 2},
    "changing a final account, twice": {f"UPDATE {ACCOUNT}": 4},
}
CASES = [
    replace(case, leaves=WRITTEN[case.name]) if case.name in WRITTEN else case
    for case in CASES
]

# The records that have moved on are in the company's project, which the person of the general cases may not open.
READERS = dict.fromkeys(
    (f"POST {NOTICES}{{notice_id}}/respond",),
    Reader(("lead",), refused=404),
)
# Rust words the refusal of a project that is not on file itself.
MISSING = {f"POST {ACCOUNTS}": "rust"}


# ── Submitting, deciding, issuing, completing, bulk lines ────────────────────

SUBMIT = REQUESTS + "{vr_id_shared}/submit"
APPROVE = REQUESTS + "{submitted_vr_shared}/approve"
REJECT = REQUESTS + "{submitted_vr_shared}/reject"
BULK_COSTS = ORDERS + HOST_ORDER + "/cost-impacts/bulk"
BULK_DAYS = DAYWORKS + HOST_SHEET + "/lines/bulk"
NEW_ORDER = {
    "project_id": "{shared}",
    "title": "  Fundament Ü  ",
    "final_cost_impact": "1250.5",
    "final_schedule_days": 3,
    "currency": "EUR",
    "agreed_at": "2026-05-06",
    "metadata": {"quelle": "Baustelle", "anteil": 2.5},
}

BASE |= {
    f"POST {REQUESTS}{{vr_id}}/approve": REQUESTS + "{submitted_vr}/approve",
    f"POST {REQUESTS}{{vr_id}}/reject": REQUESTS + "{submitted_vr}/reject",
    f"POST {ORDERS}{{vo_id}}/complete": ORDERS + RUNNING + "/complete",
}
BODY |= {
    f"POST {REQUESTS}{{vr_id}}/approve": {"decision_notes": "ok"},
    f"POST {REQUESTS}{{vr_id}}/reject": {"decision_notes": "no"},
    f"POST {ORDERS}": NEW_ORDER,
    f"POST {ORDERS}{{vo_id}}/cost-impacts/bulk": [
        {"variation_order_id": "{vo_id}", "quantity": "2", "unit_rate": "3"}
    ],
    f"POST {DAYWORKS}{{sheet_id}}/lines/bulk": [
        {"sheet_id": "{sheet_id}", "quantity": "2", "unit_rate": "3"}
    ],
}
RECORDS |= {f"POST {ORDERS}": True}
MOMENTS |= {
    SUBMIT: ("submitted_at",),
    APPROVE: ("decision_at",),
    REJECT: ("decision_at",),
    REQUESTS + "{submitted_vr}/approve": ("decision_at",),
    REQUESTS + "{submitted_vr}/reject": ("decision_at",),
    ORDERS + RUNNING + "/complete": ("implementation_completed_at",),
}


def decided() -> list[Case]:
    how: dict[str, Any] = {
        "method": "POST",
        "who": "manager",
        "expect": 200,
        "leaves": leaves(f"UPDATE {REQUEST}"),
    }
    ins = {"method": "POST", "who": "manager", "expect": 201}
    order = leaves(f"INSERT {ORDER}")
    priced = REQUESTS + PRICED + "/approve"
    MOMENTS.update(
        {
            REQUESTS + id + "/approve": ("decision_at",)
            for id in (PRICED, REVIEWED, LARGE_VR)
        }
    )
    cases = [
        Case(
            "a request, submitted",
            SUBMIT,
            check=shows(status="submitted", submitted_boq_total=None),
            **how,
        ),
        Case(
            "a request, approved as estimated",
            APPROVE,
            body={},
            check=shows(agreed_basis="headline_estimate"),
            **how,
        ),
        Case(
            "a request, approved at a named amount",
            APPROVE,
            body={
                "decided_amount": "1234.567",
                "decision_notes": "  agreed on site ",
                "granted_days": 4,
            },
            check=shows(agreed_basis="negotiated"),
            **how,
        ),
        Case(
            "a priced request, approved as priced",
            priced,
            body={},
            check=shows(agreed_basis="priced_boq"),
            **how,
        ),
        Case(
            "a priced request, another amount with a reason",
            priced,
            body={"decided_amount": 900, "agreed_variance_note": " rate renegotiated "},
            **how,
        ),
        Case(
            "a request under review, approved",
            REQUESTS + REVIEWED + "/approve",
            body={},
            **how,
        ),
        Case(
            "a request, rejected",
            REJECT,
            body={"decision_notes": ""},
            check=shows(status="rejected"),
            **how,
        ),
        Case(
            "a large request, approved by an administrator",
            REQUESTS + LARGE_VR + "/approve",
            body={},
            **how | {"who": "admin"},
        ),
        Case(
            "an order, issued",
            ORDERS,
            body=NEW_ORDER,
            check=shows(
                status="issued", final_cost_impact="1250.5", title="Fundament Ü"
            ),
            leaves=order,
            **ins,
        ),
        Case(
            "an order, issued with the clause of its request",
            ORDERS,
            body={
                "project_id": "{shared}",
                "variation_request_id": DECIDED,
                "agreed_at": "2026-05-06",
            },
            leaves=order,
            **ins,
        ),
        Case(
            "cost lines, added in bulk",
            BULK_COSTS,
            body=[
                {
                    "variation_order_id": UNKNOWN,
                    "quantity": "1.005",
                    "unit_rate": "10",
                    "description": "a",
                },
                {"variation_order_id": HOST_ORDER, "currency": "USD"},
            ],
            leaves={f"INSERT {COST}": 2},
            **ins,
        ),
        Case("no cost lines in bulk", BULK_COSTS, body=[], leaves={}, **ins),
        Case(
            "daywork lines, added in bulk",
            BULK_DAYS,
            body=[
                {"sheet_id": UNKNOWN, "quantity": "1.5", "unit_rate": "10.005"},
                {
                    "sheet_id": HOST_SHEET,
                    "line_type": "material",
                    "quantity": 2,
                    "unit_rate": 7,
                },
            ],
            leaves={f"INSERT {LINE}": 2, f"UPDATE {DAYWORK}": 1},
            **ins,
        ),
        Case(
            "a running order, completed",
            ORDERS + RUNNING + "/complete",
            method="POST",
            who="manager",
            check=shows(status="completed"),
            leaves=leaves(f"UPDATE {ORDER}"),
        ),
    ]
    cases += refused(
        "submitting a submitted request",
        "POST",
        REQUESTS + "{submitted_vr_shared}/submit",
        409,
    )
    cases += refused(
        "approving a draft", "POST", REQUESTS + "{vr_id_shared}/approve", 409, {}
    )
    cases += refused(
        "rejecting a draft", "POST", REQUESTS + "{vr_id_shared}/reject", 409, {}
    )
    cases += refused(
        "approving an unknown request", "POST", REQUESTS + UNKNOWN + "/approve", 404, {}
    )
    cases += refused(
        "approving another amount without a reason",
        "POST",
        priced,
        422,
        {"decided_amount": 900},
    )
    cases += refused(
        "approving a large request", "POST", REQUESTS + LARGE_VR + "/approve", 403, {}
    )
    cases += refused(
        "granting impossible days", "POST", APPROVE, 422, {"granted_days": -1}
    )
    cases += refused(
        "issuing a completed order",
        "POST",
        ORDERS,
        422,
        {"project_id": "{shared}", "status": "completed"},
    )
    cases += refused(
        "issuing an order without a project", "POST", ORDERS, 422, {"title": "x"}
    )
    cases += refused(
        "completing an issued order", "POST", ORDERS + "{vo_id_shared}/complete", 409
    )
    cases += refused(
        "bulk lines on an unknown order",
        "POST",
        ORDERS + UNKNOWN + "/cost-impacts/bulk",
        404,
        [],
    )
    cases += refused(
        "bulk lines on a billed sheet",
        "POST",
        DAYWORKS + BILLED + "/lines/bulk",
        409,
        [],
    )
    cases += refused("bulk lines that are no list", "POST", BULK_COSTS, 422, {})
    for name, path, body in (
        ("submitting", REQUESTS + "{vr_id_foreign}/submit", None),
        ("approving", REQUESTS + "{vr_id_foreign}/approve", {}),
        ("completing", ORDERS + "{vo_id_foreign}/complete", None),
        ("bulk lines", ORDERS + "{vo_id_foreign}/cost-impacts/bulk", []),
    ):
        cases.append(
            Case(
                f"{name} in a foreign project",
                path,
                method="POST",
                body=body,
                expect=404,
                by="python",
                leaves={},
            )
        )
    return cases


CASES += decided()
