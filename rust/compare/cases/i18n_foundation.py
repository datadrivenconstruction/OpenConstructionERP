"""Reference data: countries, work calendars, tax rates and exchange rates."""

from __future__ import annotations

from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

TABLES = [
    "oe_i18n_exchange_rate",
    "oe_i18n_country",
    "oe_i18n_work_calendar",
    "oe_i18n_tax_config",
    "oe_core_audit_log",
]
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
            combination="stacks_on_federal" if sub else "federal" if code == "CA" else "national",
            subdivision_code=sub,
            effective_from="2000-01-01",
            effective_to=ends,
            is_default=sub is None,
            metadata="{}",
        )
        world.objects.setdefault("tax", tax)

    for code, to, rate, day in (
        ("EUR", "XAA", "3", "2026-01-05"),
        ("EUR", "XBB", "0.0070", "2026-01-04"),
        ("EUR", "XZZ", "0", "2026-01-06"),
    ):
        await world.add(
            "oe_i18n_exchange_rate",
            from_currency=code,
            to_currency=to,
            rate=rate,
            rate_date=day,
            source="manual",
            is_manual=True,
            metadata="{}",
        )
    weeks = (("SA", "2025", "[7, 1, 2, 3, 4]", '[{"date": "2025-09-23"}]'), ("SA", "2026", "[]", "[]"))
    for code, year, week, days in weeks:
        await world.add(
            "oe_i18n_work_calendar",
            country_code=code,
            name=f"{code} {year}",
            name_translations=None,
            year=year,
            work_hours_per_day="8",
            work_days=week,
            exceptions=days,
            metadata="{}",
        )
    confirmed = '{"z": 1, "local_confirmation": {"required": true, "status": "confirmed"}, "a": "ü"}'
    waiting = '{"local_confirmation": {"required": true, "status": "pending"}}'
    for code, name, rate, how, sub, starts, ends, standard, meta in (
        ("CA", "HST", "13.0", "replaces_federal", "CA-ON", "2010-07-01", None, False, "{}"),
        ("CA", "QST", "9.5", "compounds_on_federal", "CA-QC", "2008-01-01", None, False, "{}"),
        ("CA", "HST one", "14", "replaces_federal", "CA-NS", "2020-01-01", None, False, "{}"),
        ("CA", "HST two", "15", "replaces_federal", "CA-NS", "2020-01-01", None, False, "{}"),
        ("RO", "Reduced", "9", "national", None, None, None, False, "{}"),
        ("RO", "Standard", "21.0", "national", None, "2025-08-01", None, True, "{}"),
        ("PL", "One", "8", "national", None, None, None, False, "{}"),
        ("PL", "Two", "5", "national", None, None, None, False, "{}"),
        ("GR", "Main", "24", "national", None, None, None, True, waiting),
        ("LV", "Done", "13", "national", None, None, None, False, confirmed),
        ("US", "Federal", "0", "federal", None, None, None, True, "{}"),
        ("US", "California", "7.25", "stacks_on_federal", "US-CA", None, None, False, "{}"),
    ):
        world.objects[f"tax_{name}"] = await world.add(
            "oe_i18n_tax_config",
            country_code=code,
            tax_name=name,
            tax_name_translations=None,
            tax_code=None if code == "RO" else name,
            rate_pct=rate,
            tax_type="vat",
            combination=how,
            subdivision_code=sub,
            effective_from=starts,
            effective_to=ends,
            is_default=standard,
            metadata=meta,
        )


def resolved(status: str, rate: str | None):
    return lambda body: (body["status"], body["combined_rate_pct"]) == (status, rate)


CONVERT, DAYS = RATES + "convert/", CALENDARS + "working-days/"
RESOLVE, PLACES = TAXES + "resolve/", ROOT + "subdivisions/"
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
    Case("an amount at the latest rate", CONVERT + "?from_currency=eur&to_currency=usd&amount=1500.505"),
    Case("a negative amount", CONVERT + "?from_currency=EUR&to_currency=XAA&amount=-0.00001"),
    Case("the reverse of a rate", CONVERT + "?from_currency=XAA&to_currency=EUR&amount=100"),
    Case(
        "a rate over the euro",
        CONVERT + "?from_currency=XAA&to_currency=XBB&amount=1000",
        check=lambda body: body["rate"] == "0.002333" and body["rate_date"] == "2026-01-04",
    ),
    Case("the same currency", CONVERT + "?from_currency=usd&to_currency=USD&amount=%2012.50&date=2026-01-01"),
    Case("a rate of a day", CONVERT + "?from_currency=EUR&to_currency=USD&amount=1&date=2026-01-02"),
    Case(
        "no rate of that day",
        CONVERT + "?from_currency=EUR&to_currency=USD&amount=1&date=2026-01-03",
        expect=404,
        by="python",
    ),
    Case("a stored rate of zero", CONVERT + "?from_currency=EUR&to_currency=XZZ&amount=1", expect=422, by="python"),
    Case("no number", CONVERT + "?from_currency=EUR&to_currency=USD&amount=many", expect=400, by="python"),
    Case("an endless amount", CONVERT + "?from_currency=EUR&to_currency=USD&amount=NaN", expect=400, by="python"),
    Case("a currency of two letters", CONVERT + "?from_currency=EU&to_currency=USD&amount=1", expect=422, by="python"),
    Case("no amount", CONVERT + "?from_currency=EUR&to_currency=USD", expect=422, by="python"),
    Case("working days of two years", DAYS + "?country_code=de&from_date=2025-12-29&to_date=2026-01-09"),
    Case(
        "a week from another year",
        DAYS + "?country_code=SA&from_date=2026-01-01&to_date=2027-01-10",
        check=lambda body: [year["work_week_source"] for year in body["years"]] == ["carried", "carried"],
    ),
    Case(
        "a country without a calendar",
        DAYS + "?country_code=zz&from_date=2026-01-01&to_date=2026-01-10",
        check=lambda body: body["jurisdiction"]["source"] == "fallback",
    ),
    Case(
        "days in the wrong order",
        DAYS + "?country_code=DE&from_date=2026-02-01&to_date=2026-01-01",
        expect=400,
        by="python",
    ),
    Case("no such day", DAYS + "?country_code=DE&from_date=2026-02-30&to_date=2026-03-01", expect=400, by="python"),
    Case("the standard rate", RESOLVE + "de", check=resolved("national", "19")),
    Case("the reduced rate had ended", RESOLVE + "DE?on_date=1999-01-01", check=resolved("no_configuration", None)),
    Case("a harmonised rate", RESOLVE + "CA?subdivision_code=ca-on", check=resolved("harmonised", "13")),
    Case("before it was harmonised", RESOLVE + "CA?subdivision_code=CA-ON&on_date=2005-01-01"),
    Case("stacked rates", RESOLVE + "CA?subdivision_code=CA-BC", check=resolved("stacked", "12")),
    Case("a compounded rate", RESOLVE + "CA?subdivision_code=CA-QC", check=resolved("compounded", "14.975")),
    Case("a province without a rate", RESOLVE + "CA?subdivision_code=CA-AB", check=resolved("federal_only", "5")),
    Case("no such province", RESOLVE + "CA?subdivision_code=CA-XX", check=resolved("subdivision_unknown", None)),
    Case("no province given", RESOLVE + "CA", check=resolved("subdivision_unknown", None)),
    Case("two rates replace one", RESOLVE + "CA?subdivision_code=CA-NS", expect=409, by="python"),
    Case("a state with a rate", RESOLVE + "US?subdivision_code=US-CA", check=resolved("stacked", "7.25")),
    Case("a state without a rate", RESOLVE + "US?subdivision_code=US-TX", check=resolved("subdivision_unknown", None)),
    Case(
        "the standard rate had not begun",
        RESOLVE + "RO?on_date=2020-01-01",
        check=resolved("default_rate_not_in_force", None),
    ),
    Case("no standard rate", RESOLVE + "PL", check=resolved("default_rate_ambiguous", None)),
    Case("a rate to be confirmed", RESOLVE + "GR", check=resolved("awaiting_confirmation", None)),
    Case("a country without rates", RESOLVE + "ZZ", check=resolved("no_configuration", None)),
    Case("subdivisions", PLACES + "ca", check=lambda body: body["total"] == 13),
    Case("no subdivisions", PLACES + "de", check=lambda body: body["items"] == []),
]

# Writes, for administrators only.

NOWHERE = "7d1c0000-0000-4000-8000-000000000009"
GERMAN = {"Accept-Language": "de"}
RATE = {"from_currency": "gbp", "to_currency": "EUR", "rate": "1.17", "rate_date": "2026-05-06"}
CALENDAR = {"country_code": "fr", "name": "France", "year": "2026", "work_days": [1, 2, 3, 4, 5]}
WHO = {"accountant_name": " Büro Süd ", "source_reference": " ΦΕΚ 1/2026 "}
BASE = {f"POST {TAXES}{{config_id}}/confirm": TAXES + "{tax_Main}/confirm"}
BODY = {
    f"POST {TAXES}{{config_id}}/confirm": WHO,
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


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "POST exchange_rate, defaults", "metadata"),
    as_sent(CASES, "POST work_calendar, every field", "exceptions", "metadata"),
]


# A local specialist confirms a tax rate.

NOTED = {"UPDATE oe_i18n_tax_config": 1, "INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}


def confirm(name: str, tax: str, sent: Any = WHO, expect: int = 200, **how: Any) -> Case:
    how = {"who": "admin", "leaves": NOTED if expect == 200 else {}, **how}
    return Case(f"confirmation, {name}", f"{TAXES}{tax}/confirm", method="POST", body=sent, expect=expect, **how)


def confirmed_by(name: str) -> Any:
    return lambda body: body["metadata_"]["local_confirmation"]["accountant_name"] == name


CASES += [
    confirm("the first", "{tax_Main}", check=confirmed_by("Büro Süd")),
    confirm("once more, other keys stay", "{tax_Done}", check=lambda b: list(b["metadata_"])[::2] == ["z", "a"]),
    confirm("blank names", "{tax_Main}", {"accountant_name": " ", "source_reference": " "}, check=confirmed_by("")),
    confirm("not asked for", "{tax_Federal}", expect=409, by="python"),
    confirm("unknown", NOWHERE, expect=404, by="python"),
    confirm("no name", "{tax_Main}", {"source_reference": "x"}, 422, by="python"),
    confirm("an empty source", "{tax_Main}", {**WHO, "source_reference": ""}, 422, by="python"),
    confirm("by a manager", "{tax_Main}", expect=403, who="manager"),
]
