"""Reference data: countries, work calendars, tax rates and exchange rates."""

from __future__ import annotations

from kit import Case, World

TABLES = ["oe_i18n_exchange_rate", "oe_i18n_country", "oe_i18n_work_calendar", "oe_i18n_tax_config"]
ROOT = "/api/v1/i18n-foundation/"
RATES, COUNTRIES = ROOT + "exchange-rates/", ROOT + "countries/"
CALENDARS, TAXES = ROOT + "work-calendars/", ROOT + "tax-configs/"


async def seed(world: World) -> None:
    pairs = (("EUR", "USD", "2026-01-02"), ("EUR", "CHF", "2026-02-03"), ("USD", "EUR", "2026-03-04"))
    for i, (code, to, day) in enumerate(pairs):
        rate = await world.add(
            "oe_i18n_exchange_rate",
            from_currency=code,
            to_currency=to,
            rate="1.0850",
            rate_date=day,
            source="ecb" if i else "manual",
            is_manual=not i,
            metadata='{"b": 1, "a": 2}',
        )
        world.objects.setdefault("rate", rate)
    countries = (("DE", "Germany", "DACH", True), ("AT", "Austria", "DACH", True), ("XA", "Elsewhere", None, False))
    for code, name, region, active in countries:
        await world.add(
            "oe_i18n_country",
            iso_code=code,
            iso_code_3=None if region is None else code + "U",
            name_en=name,
            name_translations='{"de": "Österreich", "en": "x"}',
            currency_default="EUR",
            measurement_default="metric",
            address_format_template='{"lines": ["street", "city"]}' if code == "DE" else None,
            region_group=region,
            is_active=active,
            metadata="{}",
        )
    for code, year in (("DE", "2026"), ("DE", "2027"), ("AT", "2026")):
        calendar = await world.add(
            "oe_i18n_work_calendar",
            country_code=code,
            name=f"{code} {year}",
            name_translations=None,
            year=year,
            work_hours_per_day="8",
            work_days="[1, 2, 3, 4, 5]",
            exceptions=f'[{{"date": "{year}-01-01", "name": "New Year"}}]',
            metadata="{}",
        )
        world.objects.setdefault("calendar", calendar)
    for code, name, rate, sub, ends in (
        ("DE", "VAT", "19.0", None, None),
        ("DE", "Reduced VAT", "7.0", None, "2001-01-01"),
        ("CA", "GST", "5", None, None),
        ("CA", "PST", "7", "CA-BC", None),
    ):
        tax = await world.add(
            "oe_i18n_tax_config",
            country_code=code,
            tax_name=name,
            tax_name_translations='{"de": "MwSt"}' if code == "DE" else None,
            tax_code="VAT",
            rate_pct=rate,
            tax_type="vat",
            combination="national" if sub is None else "stacks_on_federal",
            subdivision_code=sub,
            effective_from="2000-01-01",
            effective_to=ends,
            is_default=sub is None,
            metadata="{}",
        )
        world.objects.setdefault("tax", tax)


EMPTY = [Case("no rates yet", RATES), Case("no countries yet", COUNTRIES)]
CASES = [
    Case("rates", RATES),
    Case("rates from a currency", RATES + "?from_currency=eur"),
    Case("rates to a currency", RATES + "?to_currency=EUR"),
    Case("rates between two days", RATES + "?date_from=2026-02-01&date_to=2026-02-28"),
    Case("a page of rates", RATES + "?limit=1&offset=1"),
    Case("too many rates", RATES + "?limit=1001", expect=422, by="python"),
    Case("one rate", RATES + "{rate}"),
    Case("no such rate", RATES + "{nowhere}", expect=404, by="python"),
    Case("countries", COUNTRIES),
    Case("countries of a region", COUNTRIES + "?region=DACH"),
    Case("one country", COUNTRIES + "de"),
    Case("no such country", COUNTRIES + "zz", expect=404, by="python"),
    Case("taxes of a country today", TAXES + "by-country/de"),
    Case("taxes of a country without any", TAXES + "by-country/zz", check=lambda body: body["total"] == 0),
    Case("work calendars", CALENDARS),
    Case("work calendars of a country and year", CALENDARS + "?country_code=de&year=2026"),
    Case("one work calendar", CALENDARS + "{calendar}"),
    Case("no such work calendar", CALENDARS + "{nowhere}", expect=404, by="python"),
    Case("tax rates", TAXES),
    Case("tax rates of a subdivision", TAXES + "?country_code=ca&subdivision_code=%20ca-bc&tax_type=vat"),
    Case("one tax rate", TAXES + "{tax}"),
    Case("no such tax rate", TAXES + "{nowhere}", expect=404, by="python"),
]
