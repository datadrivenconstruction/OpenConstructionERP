"""Offers of a project, and whether a number is taken."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World, put

TABLES = ["oe_offers_offer"]
ROOT = "/api/v1/offers/"
LIST = ROOT + "?project_id={shared}"
CHECK = ROOT + "number-check"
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


EMPTY = [
    Case("no offers", LIST, check=lambda body: body["total"] == 0),
    Case("a number on an empty register", CHECK + "?number=A-001", check=lambda body: body["taken"] is False),
]
CASES = [
    Case("offers", LIST, check=lambda body: body["total"] == 60 and len(body["items"]) == 50),
    Case("offers of one bill", LIST + "&boq_id=" + BOQ + "&limit=4&offset=2", check=lambda body: body["total"] == 15),
    Case("offers, foreign", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("a number that is taken", CHECK + "?number=A-002", check=lambda body: body["taken"] is True),
    Case(
        "a number of one's own group", CHECK + "?number=A-001&group_id=" + GROUP, check=lambda body: not body["taken"]
    ),
    Case("a free number", CHECK + "?number=Z%C3%BC", check=lambda body: body["taken"] is False),
]
LARGE = [LIST + "&limit=500"]
