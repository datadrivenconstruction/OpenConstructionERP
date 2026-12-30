"""RFQs and their quotes: the list, one RFQ, its scope lines, its quotes and the award."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_rfq_award",
    "oe_rfq_bid_adjustment",
    "oe_rfq_bid_line",
    "oe_rfq_bid",
    "oe_rfq_line",
    "oe_rfq_rfq",
]
API = "/api/v1/rfq-bidding/"
OF_SHARED = API + "?project_id={shared}"
BASE = {API + path: OF_SHARED for path in ("bids/", "bids/{bid_id}", "{rfq_id}", "{rfq_id}/lines/", "{rfq_id}/award/")}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def rfq(world: World, project: str, number: str, minute: int, **values) -> str:
    row = {"title": number, "currency_code": "EUR", "status": "draft", "created_at": at(minute)}
    return await world.add("oe_rfq_rfq", project_id=project, rfq_number=number, **{**row, **values})


async def bid(world: World, of: str, minute: int, amount: str, **values) -> str:
    row = {"currency_code": "EUR", "bidder_contact_id": str(uuid.uuid4()), "created_at": at(minute)}
    return await world.add("oe_rfq_bid", rfq_id=of, bid_amount=amount, **{**row, **values})


async def seed(world: World) -> None:
    project, ann = world.projects["shared"], world.people["ann"]
    full = await rfq(
        world,
        project,
        "RFQ-001",
        1,
        title="Stahlbetonarbeiten Ü",
        description="Los 1",
        scope_of_work="Wände und Decken",
        submission_deadline="2026-09-30",
        status="awarded",
        issued_to_contacts=json.dumps([str(uuid.uuid4()), "Müller GmbH"]),
        created_by=ann,
        metadata=json.dumps({"lot": 1, "note": "ß", "nested": {"a": None, "b": [1.5, True]}}),
        technical_weight=D("0.3"),
        evaluation_method="weighted",
        require_full_scope=False,
        cost_line_ids="[]",
        updated_at=at(2, 120000),
    )
    bare = await rfq(world, project, "RFQ-002", 3)
    await rfq(world, project, "RFQ-003", 2, status="published")
    lines = []
    for number, quantity, optional in ((2, "0", True), (1, "1234.5", False)):
        lines.append(
            await world.add(
                "oe_rfq_line",
                rfq_id=full,
                line_no=number,
                code=None if optional else "330",
                description=f"Position {number} für Wände",
                unit="m3",
                quantity=D(quantity),
                is_optional=optional,
                cost_line_id=None if optional else str(uuid.uuid4()),
                notes=None if optional else "Sichtbeton",
                metadata="{}",
                created_at=at(number),
            )
        )
    first = await bid(
        world,
        full,
        10,
        "150000.00",
        submitted_at="2026-09-01T10:00:00",
        validity_days=45,
        technical_score="80",
        commercial_score="90.5",
        notes="Angebot gültig",
        is_awarded=True,
        status="awarded",
        exchange_rate=D("1.08"),
        exchange_rate_date="2026-09-01",
        exchange_rate_source="ECB",
        metadata=json.dumps({"via": "mail"}),
    )
    await bid(world, full, 12, "0", is_late=True, admitted_by=ann, admitted_at="2026-09-02", admission_reason="Post")
    await bid(world, full, 11, "999999999.99", status="withdrawn", withdrawn_at="2026-09-03", currency_code="CHF")
    for line, rate in ((lines[1], "121.50"), (None, "0")):
        await world.add(
            "oe_rfq_bid_line",
            bid_id=first,
            rfq_line_id=line,
            description=None if line else "Zulage",
            unit="m3",
            quantity=D("1234.5"),
            unit_rate=D(rate),
            amount=D(rate) * D("1234.5"),
            unit_conversion_factor=D("1") if line else None,
            is_excluded=line is None,
            created_at=at(10),
        )
    await world.add(
        "oe_rfq_bid_adjustment",
        bid_id=first,
        kind="discount",
        description="Skonto",
        amount=D("-1500.00"),
        currency_code="EUR",
        included_in_bid=True,
        source="buyer",
        created_at=at(10),
    )
    await world.add(
        "oe_rfq_award",
        rfq_id=full,
        bid_id=first,
        awarded_by=ann,
        awarded_at="2026-09-05T08:00:00+00:00",
        method="weighted",
        reason="Bestes Angebot",
        recommended_bid_id=first,
        is_override=False,
        awarded_amount=D("148500.00"),
        awarded_currency="EUR",
        basis=json.dumps({"ranked": [{"bid_id": first, "amount": "148500.00", "score": 0.9}]}),
        created_at=at(20),
    )
    foreign = await rfq(world, world.projects["foreign"], "RFQ-F", 1)
    far = await bid(world, foreign, 2, "1")
    world.objects.update(rfq_full=full, rfq_bare=bare, rfq_bid=first, far_rfq=foreign, far_bid=far)


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


def of_record(path: str, record: str, unknown: str) -> list[Case]:
    good = path.replace(unknown, record)
    return [
        case(good, good),
        case(f"{good}, administrator", good, who="admin"),
        case(f"{good}, someone else", good, 404, who="stranger"),
        case(f"{path}, unknown", path.replace(unknown, UNKNOWN), 404, by="python"),
        case(f"{path}, no token", good, 401, who=None),
        case(f"{path}, no id", path.replace(unknown, "nothing"), 0, by="python"),
    ]


def listed(query: str, expect: int = 200, **how) -> Case:
    return case(f"rfqs {query}", "?project_id={shared}" + query, expect, **how)


EMPTY = [case("no rfqs", "?project_id={mine}")]
CASES = [
    listed(""),
    listed("&status=published"),
    listed("&status=nothing"),
    listed("&limit=1"),
    listed("&limit=2&offset=1"),
    listed("&offset=90"),
    listed("&limit=0", 422, by="python"),
    listed("&limit=101", 422, by="python"),
    listed("&offset=-1", 422, by="python"),
    case("rfqs, none", "?project_id={mine}"),
    *of_record("{rfq_id}", "{rfq_full}", "{rfq_id}"),
    case("rfq without lines", "{rfq_bare}"),
    *of_record("{rfq_id}/lines/", "{rfq_full}", "{rfq_id}"),
    case("no lines", "{rfq_bare}/lines/"),
    *of_record("{rfq_id}/award/", "{rfq_full}", "{rfq_id}"),
    case("not awarded", "{rfq_bare}/award/", 404, by="python"),
    *of_record("bids/{bid_id}", "{rfq_bid}", "{bid_id}"),
    case("bids", "bids/?rfq_id={rfq_full}"),
    case("bids, one page", "bids/?rfq_id={rfq_full}&limit=1&offset=1"),
    case("bids, none", "bids/?rfq_id={rfq_bare}"),
    case("bids, administrator", "bids/?rfq_id={far_rfq}", who="admin"),
    case("bids, someone else", "bids/?rfq_id={rfq_full}", 404, who="stranger"),
    case("bids, unknown rfq", f"bids/?rfq_id={UNKNOWN}", 404, by="python"),
    case("bids, no rfq", "bids/", 422, by="python"),
    case("bids, limit too large", "bids/?rfq_id={rfq_full}&limit=101", 422, by="python"),
    case("bids, no token", "bids/?rfq_id={rfq_full}", 401, who=None),
]
