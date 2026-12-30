"""Reference data: one work calendar, tax rate or exchange rate."""

from __future__ import annotations

from kit import Case, World

TABLES = ["oe_i18n_exchange_rate", "oe_i18n_work_calendar", "oe_i18n_tax_config"]
ROOT = "/api/v1/i18n-foundation/"
RATES, CALENDARS, TAXES = ROOT + "exchange-rates/", ROOT + "work-calendars/", ROOT + "tax-configs/"


async def seed(world: World) -> None:
    world.objects["rate"] = await world.add(
        "oe_i18n_exchange_rate",
        from_currency="EUR",
        to_currency="USD",
        rate="1.0850",
        rate_date="2026-01-02",
        source="ecb",
        is_manual=False,
        metadata='{"b": 1, "a": 2}',
    )
    world.objects["calendar"] = await world.add(
        "oe_i18n_work_calendar",
        country_code="DE",
        name="DE 2026",
        name_translations=None,
        year="2026",
        work_hours_per_day="8",
        work_days="[1, 2, 3, 4, 5]",
        exceptions='[{"date": "2026-01-01", "name": "New Year"}]',
        metadata="{}",
    )
    world.objects["tax"] = await world.add(
        "oe_i18n_tax_config",
        country_code="DE",
        tax_name="VAT",
        tax_name_translations='{"de": "MwSt"}',
        tax_code="VAT",
        rate_pct="19.0",
        tax_type="vat",
        combination="national",
        subdivision_code=None,
        effective_from="2000-01-01",
        effective_to=None,
        is_default=True,
        metadata="{}",
    )


EMPTY: list[Case] = []
CASES = [
    Case("one rate", RATES + "{rate}"),
    Case("no such rate", RATES + "{nowhere}", expect=404, by="python"),
    Case("one work calendar", CALENDARS + "{calendar}"),
    Case("no such work calendar", CALENDARS + "{nowhere}", expect=404, by="python"),
    Case("one tax rate", TAXES + "{tax}"),
    Case("no such tax rate", TAXES + "{nowhere}", expect=404, by="python"),
]
