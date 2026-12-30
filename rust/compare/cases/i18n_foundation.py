"""Reference data: countries, work calendars, tax rates and exchange rates."""

from __future__ import annotations

from typing import Any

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

# Writes, for administrators only.

NOWHERE = "7d1c0000-0000-4000-8000-000000000009"
GERMAN = {"Accept-Language": "de"}
RATE = {"from_currency": "gbp", "to_currency": "EUR", "rate": "1.17", "rate_date": "2026-05-06"}
CALENDAR = {"country_code": "fr", "name": "France", "year": "2026", "work_days": [1, 2, 3, 4, 5]}
BODY = {
    f"POST {RATES}": RATE,
    f"PATCH {RATES}{{rate_id}}": {"rate": "1.0900"},
    f"POST {CALENDARS}": CALENDAR,
    f"PATCH {CALENDARS}{{calendar_id}}": {"name": "Werktage"},
}
FULL_RATE = {
    **RATE,
    "rate": " 1.17000000000000000001 ",
    "source": "Büro",
    "is_manual": False,
    "metadata": {"b": "Süd", "a": [1, 2.5, None]},
}
FULL_CALENDAR = {
    **CALENDAR,
    "name": " Kalender Süd ",
    "name_translations": {"fr": "Calendrier d'été", "de": "Kalender"},
    "work_hours_per_day": "7.50",
    "work_days": [7, 1, 1],
    "exceptions": [{"date": "2026-07-14", "name": "Fête", "half": True}, {}],
    "metadata": {"quelle": "ü", "n": 1.25},
}


def write(method: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write that leaves one change, or a refusal by Python that leaves nothing."""
    table = "work_calendar" if path.startswith(CALENDARS) else "exchange_rate"
    kind, good = {"POST": ("INSERT", 201), "PATCH": ("UPDATE", 200), "DELETE": ("DELETE", 204)}[method]
    if expect in (0, good):
        how = {"leaves": {f"{kind} oe_i18n_{table}": how.pop("times", 1)}, **how}
        expect = good
    else:
        how = {"leaves": {}, "by": "python", **how}
    how = {"who": "admin", **how}
    return Case(f"{method} {table}, {name}", path, method=method, body=body, expect=expect, **how)


def bad(method: str, path: str, good: dict[str, Any], **wrong: Any) -> list[Case]:
    """One request per value that Python does not take."""
    return [write(method, f"bad {name}", path, {**good, name: value}, 422) for name, value in wrong.items()]


def shows(**values: Any) -> Any:
    return lambda body: all(body[name] == value for name, value in values.items())


CASES += [
    write("POST", "defaults", RATES, RATE, check=shows(from_currency="GBP", source="manual", is_manual=True)),
    write("POST", "every field", RATES, FULL_RATE, check=shows(rate=" 1.17000000000000000001 ")),
    write("POST", "twice", RATES, RATE, again=409),
    write("POST", "at once", RATES, RATE, together=3, statuses=(201, 409)),
    write("POST", "a known pair on another day", RATES, {**RATE, "from_currency": "eur", "to_currency": "usd"}),
    write(
        "POST",
        "the pair of that day is taken",
        RATES,
        {**RATE, "from_currency": "eur", "to_currency": "usd", "rate_date": "2026-01-02"},
        409,
        headers=GERMAN,
    ),
    write("POST", "an exponent in the metadata", RATES, {**RATE, "metadata": {"n": 1e-7}}, by="python"),
    write("POST", "by an editor", RATES, RATE, 403, who="ann", by="rust"),
    write("POST", "by a manager", RATES, RATE, 403, who="manager", by="rust"),
    *bad(
        "POST",
        RATES,
        RATE,
        from_currency="EURO",
        to_currency=None,
        rate="",
        rate_date="2026-05-06T00:00:00+00:00",
        source=None,
        is_manual="maybe",
        metadata=[],
    ),
    write("PATCH", "one field", RATES + "{rate}", {"rate": "1.0900"}, check=shows(rate="1.0900")),
    write("PATCH", "every field", RATES + "{rate}", FULL_RATE, check=shows(metadata_=FULL_RATE["metadata"])),
    write("PATCH", "nothing sent", RATES + "{rate}", {}, leaves={}),
    write("PATCH", "the same twice", RATES + "{rate}", {"rate": "1.0850"}, again=200, times=2),
    write("PATCH", "at once", RATES + "{rate}", {"is_manual": False}, together=3),
    write(
        "PATCH",
        "the pair of that day is taken",
        RATES + "{rate}",
        {"to_currency": "chf", "rate_date": "2026-02-03"},
        409,
    ),
    write("PATCH", "unknown", RATES + NOWHERE, {"rate": "1"}, 404),
    write("PATCH", "unknown, German", RATES + NOWHERE, {"rate": "1"}, 404, headers=GERMAN),
    write("PATCH", "by a manager", RATES + "{rate}", {"rate": "1"}, 403, who="manager", by="rust"),
    *bad("PATCH", RATES + "{rate}", {}, from_currency="", rate="1" * 51, metadata="x"),
    write("DELETE", "twice", RATES + "{rate}", again=404),
    write("DELETE", "at once", RATES + "{rate}", together=3, statuses=(204, 404)),
    write("DELETE", "unknown", RATES + NOWHERE, None, 404, headers=GERMAN),
    write("DELETE", "by a manager", RATES + "{rate}", None, 403, who="manager", by="rust"),
    write("POST", "defaults", CALENDARS, CALENDAR, check=shows(country_code="FR", work_hours_per_day="8")),
    write("POST", "every field", CALENDARS, FULL_CALENDAR, check=shows(work_days=[7, 1, 1])),
    write("POST", "no translations", CALENDARS, {**CALENDAR, "name_translations": None}),
    write("POST", "twice", CALENDARS, CALENDAR, again=409),
    write("POST", "at once", CALENDARS, CALENDAR, together=3, statuses=(201, 409)),
    write("POST", "the year is taken", CALENDARS, {**CALENDAR, "country_code": "de"}, 409, headers=GERMAN),
    write("POST", "by a manager", CALENDARS, CALENDAR, 403, who="manager", by="rust"),
    *bad(
        "POST",
        CALENDARS,
        CALENDAR,
        country_code="FRA",
        name="",
        name_translations={"de": 1},
        year="26",
        work_hours_per_day="8.000000000",
        work_days=[0, 1],
        exceptions=["2026-01-01"],
        metadata=None,
    ),
    write("PATCH", "one field", CALENDARS + "{calendar}", {"name": "Werktage"}),
    write(
        "PATCH", "every field", CALENDARS + "{calendar}", FULL_CALENDAR, check=shows(name=" Kalender Süd ", year="2026")
    ),
    write(
        "PATCH",
        "empty lists and no translations",
        CALENDARS + "{calendar}",
        {"work_days": [], "exceptions": [], "name_translations": None},
        check=shows(work_days=[], exceptions=[], name_translations=None),
    ),
    write("PATCH", "nothing sent", CALENDARS + "{calendar}", {}, leaves={}),
    write("PATCH", "the same twice", CALENDARS + "{calendar}", {"year": "2026"}, again=200, times=2),
    write("PATCH", "at once", CALENDARS + "{calendar}", {"work_hours_per_day": "7"}, together=3),
    write("PATCH", "the year is taken", CALENDARS + "{calendar}", {"year": "2027"}, 409),
    write("PATCH", "unknown", CALENDARS + NOWHERE, {"name": "x"}, 404),
    write("PATCH", "unknown, German", CALENDARS + NOWHERE, {"name": "x"}, 404, headers=GERMAN),
    write("PATCH", "by a manager", CALENDARS + "{calendar}", {"name": "x"}, 403, who="manager", by="rust"),
    *bad("PATCH", CALENDARS + "{calendar}", {}, country_code="d", work_days=[8], exceptions={}, name="x" * 256),
]
