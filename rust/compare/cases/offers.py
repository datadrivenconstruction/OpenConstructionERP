"""Offers of a project, and whether a number is taken."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = ["oe_offers_offer", "oe_signing_session"]
ROOT = "/api/v1/offers/"
LIST = ROOT + "?project_id={shared}"
CHECK = ROOT + "number-check"
VALUE = ROOT + "projects/{project_id}/contract-value"
OF_MINE = VALUE.replace("project_id", "mine")
BOQ = "7c1c0d0e-0000-4000-8000-000000000001"
GROUP = "7c1c0d0e-0000-4000-8000-000000000002"


async def seed(world: World) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    for i in range(60):
        await world.add(
            "oe_offers_offer",
            project_id=world.projects["shared"],
            boq_id=BOQ if i % 4 == 0 else None,
            group_id=GROUP if i < 2 else f"7c1c0d0e-0000-4000-8000-0000000001{i:02}",
            number=f"A-{max(i, 1):03}",
            revision="B" if i == 0 else "A",
            status="sent" if i % 2 else "draft",
            currency="EUR",
            customer='{"name": "Bäckerei Ö"}' if i % 3 else "{}",
            totals='{"gross": "1190.00"}' if i % 5 else "{}",
            issue_date=date(2026, 1, 1 + i % 28),
            valid_until=date(2026, 3, 1) if i % 2 else None,
            created_at=start + timedelta(minutes=i),
        )
    await contracts(world, start)


async def contracts(world: World, start: datetime) -> None:
    """An accepted offer in every project, and change orders in the one no other module counts."""
    net = {"currency": "EUR", "net": "1000.10", "at": "2026-02-01T10:00:00+00:00"}
    for i, project in enumerate(("shared", "own", "company", "foreign", "archived", "mine")):
        await world.add(
            "oe_offers_offer",
            project_id=world.projects[project],
            group_id=f"7c1c0d0e-0000-4000-8000-0000000002{i:02}",
            number=f"C-{i:03}",
            status="accepted",
            currency="CHF",
            issue_date=date(2026, 1, 1),
            decided_at=start + timedelta(days=i),
            created_at=start - timedelta(minutes=i),
            metadata=json.dumps({"baseline": net} if project == "mine" else {}),
        )

    async def order(code: str, status: str, cost: str, currency: str = "EUR", **values: Any) -> str:
        plain = {"title": f"Nachtrag {code}", "description": "", "reason_category": "client_request"}
        money = {"cost_impact": Decimal(cost), "currency": currency, "schedule_impact_days": 0}
        row = {"project_id": world.projects["mine"], "code": code, "status": status, **plain, **money, **values}
        return await world.add("oe_changeorders_order", **row)

    await world.db.execute("DELETE FROM oe_changeorders_order WHERE project_id = $1", world.projects["mine"])
    signed = await order("N-1", "approved", "250.5")
    await order("N-2", "executed", "100", "", approved_amount=Decimal("80.25"))
    await order("N-3", "submitted", "40")
    await order("N-4", "approved", "7", "USD")
    await order("N-5", "rejected", "9")
    session = {"document_ref": f"changeorder:{signed}", "document_content_hash": "x", "status": "fully_signed"}
    await world.add("oe_signing_session", project_id=world.projects["mine"], **session)


async def no_offer(world: World) -> None:
    await world.db.execute("DELETE FROM oe_offers_offer WHERE number = 'C-005'")


def value(body: dict[str, Any]) -> bool:
    figures = [body[name] for name in ("baseline", "approved_changes", "contract_value", "pending_changes")]
    signed = [line["client_signed"] for line in body["change_orders"]]
    return figures == ["1000.10", "330.75", "1330.85", "40.00"] and signed == [True, False, False, False]


EMPTY = [
    Case("no offers", LIST, check=lambda body: body["total"] == 0),
    Case("a number on an empty register", CHECK + "?number=A-001", check=lambda body: body["taken"] is False),
]
CASES = [
    Case("offers", LIST, check=lambda body: body["total"] == 61 and len(body["items"]) == 50),
    Case("offers of one bill", LIST + "&boq_id=" + BOQ + "&limit=4&offset=2", check=lambda body: body["total"] == 15),
    Case("offers, foreign", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("a number that is taken", CHECK + "?number=A-002", check=lambda body: body["taken"] is True),
    Case(
        "a number of one's own group", CHECK + "?number=A-001&group_id=" + GROUP, check=lambda body: not body["taken"]
    ),
    Case("a free number", CHECK + "?number=Z%C3%BC", check=lambda body: body["taken"] is False),
    Case("the contract value", OF_MINE, check=value),
    Case(
        "a contract without a baseline", VALUE.replace("project_id", "shared"), check=lambda b: b["currency"] == "CHF"
    ),
    Case("no accepted offer", OF_MINE, expect=0, by="python", before=no_offer),
]
LARGE = [LIST + "&limit=500"]
