"""Exchange rates: the recorded sets."""

from datetime import UTC, date, datetime
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_fx_rate_quote", "oe_fx_rate_set"]
SETS = "/api/v1/fx/rate-sets/"


async def seed(world: World) -> None:
    for i, (base, source) in enumerate([("EUR", "ecb"), ("EUR", "manual"), ("CHF", "manual"), ("EUR", "seed")]):
        rate_set = await world.add(
            "oe_fx_rate_set",
            base_currency=base,
            source=source,
            rate_date=date(2026, 1, 1 + i),
            fetched_at=datetime(2026, 1, 1 + i, 12, 30, tzinfo=UTC),
            note="Vertragskurs Ü" if i == 1 else "",
            is_locked=i == 1,
        )
        for currency in ["USD", "GBP", "AUD"][: 3 - i]:
            await world.add("oe_fx_rate_quote", rate_set_id=rate_set, currency=currency, rate=Decimal("1.25"))


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("all sets", SETS, check=lambda body: body["total"] == 4),
    Case("one base, in small letters", SETS + "?base=chf", check=lambda body: body["total"] == 1),
    Case("one source", SETS + "?source=manual", check=lambda body: body["total"] == 2),
    Case("an empty source", SETS + "?source=", check=lambda body: body["total"] == 4),
    Case("a page", SETS + "?limit=2&offset=1", check=lambda body: len(body["items"]) == 2 and body["total"] == 4),
    Case("no such base", SETS + "?base=JPY", check=lambda body: body["items"] == []),
    Case("too short a base", SETS + "?base=EU", expect=422, by="python"),
    Case("too large a page", SETS + "?limit=201", expect=422, by="python"),
]
