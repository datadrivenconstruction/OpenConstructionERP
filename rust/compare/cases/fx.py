"""Exchange rates: the recorded sets and the currency policy of a project."""

from datetime import UTC, date, datetime
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_fx_policy", "oe_fx_rate_quote", "oe_fx_rate_set"]
SETS = "/api/v1/fx/rate-sets/"
POLICY = "/api/v1/fx/policies/"
#: Rates written every way the answer knows: whole, with six decimals, and too small for six.
RATES = [
    ("IRR", "0.0000123456"),
    ("XAU", "0.8765432109"),
    ("JPY", "171.1234565000"),
    ("BHD", "0.4100000000"),
    ("VND", "0.0000000123"),
    ("CLF", "1.0000005000"),
    ("MGA", "0.0000000000"),
]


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
        if i == 0:
            world.objects["rate_set"] = rate_set
            for currency, rate in RATES:
                await world.add("oe_fx_rate_quote", rate_set_id=rate_set, currency=currency, rate=Decimal(rate))
    for project in ("shared", "own", "mine", "company", "foreign", "archived"):
        pinned = project == "shared"
        await world.add(
            "oe_fx_policy",
            project_id=world.projects[project],
            estimating_currency="EUR",
            procurement_currency="USD" if pinned else "EUR",
            reporting_currency="CHF",
            rate_mode="pinned" if pinned else "live",
            pinned_rate_set_id=world.objects["rate_set"] if pinned else None,
            max_rate_age_days=45,
            note="Vertrag §7" if pinned else "",
        )


EMPTY: list[Case] = [Case("no policy", POLICY + "{shared}/", expect=404)]

CASES = [
    Case("all sets", SETS, check=lambda body: body["total"] == 4),
    Case("one base, in small letters", SETS + "?base=chf", check=lambda body: body["total"] == 1),
    Case("one source", SETS + "?source=manual", check=lambda body: body["total"] == 2),
    Case("an empty source", SETS + "?source=", check=lambda body: body["total"] == 4),
    Case("a page", SETS + "?limit=2&offset=1", check=lambda body: len(body["items"]) == 2 and body["total"] == 4),
    Case("no such base", SETS + "?base=JPY", check=lambda body: body["items"] == []),
    Case("too short a base", SETS + "?base=EU", expect=422, by="python"),
    Case("too large a page", SETS + "?limit=201", expect=422, by="python"),
    Case(
        "one set with its rates",
        SETS + "{rate_set}/",
        check=lambda body: (
            (body["rates"]["USD"], body["rates"]["IRR"], body["rates"]["XAU"])
            == ("1.250000", "0.0000123456000000", "0.876543210900")
        ),
    ),
    Case("one set, German", SETS + "{rate_set}/", headers={"Accept-Language": "de"}),
    Case("a pinned policy", POLICY + "{shared}/", check=lambda body: body["pinned_rate_set"]["quote_count"] == 10),
    Case("a live policy", POLICY + "{mine}/", check=lambda body: body["pinned_rate_set"] is None),
    Case("the policy of somebody else", POLICY + "{shared}/", who="stranger", expect=404),
    Case("the policy of an unknown project", POLICY + "{unknown}/", expect=404),
    Case("no such set", SETS + "{nothing}/", expect=404, by="python"),
]
