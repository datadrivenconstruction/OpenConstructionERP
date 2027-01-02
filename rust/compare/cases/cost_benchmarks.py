"""The cost benchmarks a user has kept."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = [
    "oe_cost_benchmarks_element",
    "oe_cost_benchmarks_record",
    "oe_price_index_point",
    "oe_price_index_series",
    "oe_price_index_location_factor",
    "oe_fx_rate_quote",
    "oe_fx_rate_set",
]
LIST = "/api/v1/cost-benchmarks/records/"
ID = "be0c0000-0000-4000-8000-0000000000{:02}"
DROP, BENS, ADMINS = ID.format(1), ID.format(2), ID.format(3)


async def seed(world: World) -> None:
    async def record(day: int, who: str = "ann", **values: Any) -> str:
        row = {
            "tenant_id": world.people[who],
            "name": f"record {day}",
            "cost_date": date(2026, 3, day),
            "country": "DE",
        }
        return await world.add("oe_cost_benchmarks_record", **{**row, **values})

    full = await record(
        1,
        name="Schule Süd",
        kind="project",
        project_id=world.projects["shared"],
        project_type="school",
        region="BY",
        currency="EUR",
        standard="din276",
        gfa_m2=Decimal("1200.50"),
        functional_unit="pupil",
        functional_units=Decimal(300),
        total_cost=Decimal("3000000.10"),
        is_synthetic=False,
        source="own",
    )
    for code, amount in (("400", "12.5"), ("300", "0")):
        element = {"code": code, "label": f"KG {code}", "amount": Decimal(amount)}
        await world.add("oe_cost_benchmarks_element", id=str(uuid.uuid4()), record_id=full, **element)
    await record(2, country="us", project_type="school")
    await record(3, kind="external", project_type="office")
    await record(4, "ben")
    await record(5, "lead", id=DROP)
    await record(6, "ben", id=BENS)
    await record(7, "admin", id=ADMINS)


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["name"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


EMPTY = [Case("nothing kept", LIST, check=names())]
CASES = [
    Case(
        "the own ones, newest first",
        LIST,
        check=lambda body: body["total"] == 3 and [e["code"] for e in body["items"][2]["elements"]] == ["300", "400"],
    ),
    Case("of another user", LIST, who="ben", check=names("record 6", "record 4", "Somebody else's")),
    Case("of one kind", LIST + "?kind=external", check=names("record 3")),
    Case("of one kind of building", LIST + "?project_type=school", check=names("record 2", "Schule Süd")),
    Case("of one country", LIST + "?country=us", check=names("record 2")),
    Case("of an empty country", LIST + "?country=", check=lambda body: body["total"] == 3),
    Case(
        "a page", LIST + "?limit=1&offset=1", check=lambda body: [row["name"] for row in body["items"]] == ["record 2"]
    ),
    Case("a page that is too long", LIST + "?limit=101", expect=422, by="python"),
]

REFERENCE = "/api/v1/cost-benchmarks/reference/"
CASES += [
    Case("reference bands", REFERENCE, check=lambda body: isinstance(body, dict) and bool(body)),
    Case("reference bands for anybody who may read", REFERENCE, who="viewer"),
    Case("reference bands, no token", REFERENCE, who=None, expect=401),
]

NEW = {"name": "Halle Δ", "currency": "EUR", "cost_date": "2026-03-04"}
FULL = {
    **NEW,
    "kind": "estimate",
    "project_type": "school",
    "country": "de",
    "region": "BY",
    "standard": "nrm1",
    "gfa_m2": "1200.5",
    "functional_unit": "pupil",
    "functional_units": 300,
    "total_cost": "3000000.1",
    "notes": "Zeile",
    "elements": [{"code": "400", "label": "Technik", "amount": "12.505"}, {"code": "300", "amount": 100}],
}
ADD = {"INSERT oe_cost_benchmarks_record": 1}
TWO = {**ADD, "INSERT oe_cost_benchmarks_element": 2}


def new(name: str, sent: dict, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, LIST, method="POST", body=sent, expect=expect, **how)


def drop(name: str, record: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, LIST + record, method="DELETE", expect=expect, **how)


BODY = {"POST " + LIST: NEW}
# A record is its owner's alone, so the standard cases ask for one the administrator has kept.
BASE = {"DELETE " + LIST + "{record_id}": LIST + ADMINS}
READERS = dict.fromkeys(BASE, Reader((), refused=404, by="rust"))
CASES += [
    new("a record with every field", FULL, leaves=TWO),
    new("a record with the defaults", NEW, leaves=ADD),
    new("a total from the elements", {**FULL, "total_cost": None}, leaves=TWO),
    new("a total of zero with elements", {**FULL, "total_cost": "0"}, leaves=TWO),
    new("a standard Python does not know", {**NEW, "standard": "x"}, 422, by="python"),
    new("an amount below zero", {**NEW, "total_cost": "-1"}, 422, by="python"),
    new("an element without a code", {**NEW, "elements": [{"amount": "1"}]}, 422, by="python"),
    new("a record, no sign-in", NEW, 401, who=None),
    drop("delete a record", DROP, who="lead", leaves={"DELETE oe_cost_benchmarks_record": 1}, again=404),
    drop("delete at once", DROP, who="lead", together=4, statuses=(204, 404)),
    drop("delete someone else's record", BENS, 404, leaves={}),
    drop("delete no record", ID.format(99), 404, leaves={}),
]


COMPARE = "/api/v1/cost-benchmarks/compare/"
OFFICE, FLAT, EXACT, PUPILS = ID.format(11), ID.format(12), ID.format(13), ID.format(14)
SERIES = ID.format(31)
_kept = seed


async def seed(world: World) -> None:  # noqa: F811
    await _kept(world)
    old = datetime(2026, 1, 1, tzinfo=UTC)

    async def record(name: str, groups: dict[str, str], who: str = "lead", **values: Any) -> None:
        row = {
            "id": str(uuid.uuid4()),
            "tenant_id": world.people[who],
            "name": name,
            "kind": "completed",
            "project_type": "office",
            "country": "DE",
            "region": "BY",
            "currency": "EUR",
            "standard": "din276",
            "gfa_m2": Decimal("1000"),
            "functional_unit": "",
            "source": "manual",
            **values,
        }
        await world.add("oe_cost_benchmarks_record", **row)
        for code, amount in groups.items():
            await world.add(
                "oe_cost_benchmarks_element",
                id=str(uuid.uuid4()),
                record_id=row["id"],
                code=code,
                label=f"KG {code}",
                amount=Decimal(amount),
            )

    estimate = {"kind": "estimate", "cost_date": date(2026, 6, 1)}
    await record(
        "Plan", {"330": "900000", "340": "1", "999": "7"}, id=OFFICE, total_cost=Decimal("3000000"), **estimate
    )
    await record("Flats", {"330": "400000"}, id=FLAT, project_type="residential", total_cost=Decimal("1"), **estimate)
    await record("No area", {}, id=EXACT, gfa_m2=None, total_cost=Decimal("5"), **estimate)
    await record(
        "School",
        {"330": "10"},
        id=PUPILS,
        functional_unit="pupil",
        functional_units=Decimal("300"),
        total_cost=Decimal("3000000"),
        standard="nrm1",
        **estimate,
    )
    for n, (total, country, currency, region) in enumerate(
        (
            ("2000000.10", "DE", "EUR", "BY"),
            ("2500000", "AT", "CHF", "AT-9"),
            ("3100000.55", "de", "USD", ""),
            ("3600000", "CH", "XXX", "NO-WHERE"),
        )
    ):
        await record(
            f"Office {n}",
            {"330": f"{300000 + n * 50000}", "340": "150000"} if n else {"330": "290000.99", "350": "1000"},
            country=country,
            currency=currency,
            region=region,
            gfa_m2=Decimal(1000 + n * 10),
            cost_date=date(2022 + n, 5, 1 + n),
            total_cost=Decimal(total),
        )
    await record("No size", {"330": "5"}, gfa_m2=None, cost_date=date(2024, 1, 1), total_cost=Decimal("9"))
    await record("Somebody else's", {}, who="ben", cost_date=date(2024, 1, 1), total_cost=Decimal("9"))

    dates = {"created_at": old, "updated_at": old}
    for name, ident, points in (
        ("Building prices", SERIES, (("2022-02", "98.5"), ("2024-05", "112.25"), ("2026-02", "119.7"))),
        ("Old prices", ID.format(32), (("2010-01", "70"),)),
    ):
        await world.add(
            "oe_price_index_series", id=ident, name=name, description="", source_attribution="", source_url="", **dates
        )
        for period, factor in points:
            await world.add(
                "oe_price_index_point",
                id=str(uuid.uuid4()),
                series_id=ident,
                period=period,
                factor=Decimal(factor),
                **dates,
            )
    for code, factor in (("BY", "1.07"), ("AT-9", "0.98"), ("BE", "1.1")):
        await world.add(
            "oe_price_index_location_factor",
            id=str(uuid.uuid4()),
            region_code=code,
            label=code,
            factor=Decimal(factor),
            **dates,
        )
    for n, (day, chf, usd) in enumerate(
        ((date(2026, 1, 2), "0.9345", "1.0831"), (date(2026, 7, 1), "0.9412", "1.0923"))
    ):
        await world.add(
            "oe_fx_rate_set",
            id=ID.format(41 + n),
            base_currency="EUR",
            rate_date=day,
            source="ecb",
            source_ref="",
            fetched_at=old,
            is_locked=False,
            note="",
            **dates,
        )
        for code, rate in (("CHF", chf), ("USD", usd)):
            await world.add(
                "oe_fx_rate_quote",
                id=str(uuid.uuid4()),
                rate_set_id=ID.format(41 + n),
                currency=code,
                rate=Decimal(rate),
                **dates,
            )


ON = {"estimate_id": OFFICE, "base_date": "2026-06-15"}


def compared(name: str, sent: dict, expect: int = 200, who: str | None = "lead", **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, COMPARE, method="POST", body=sent, expect=expect, who=who, leaves={}, **how)


def rules(body: Any) -> set[str]:
    return {row["rule_id"].removeprefix("cost_benchmarks.") for row in body["findings"]}


BODY[f"POST {COMPARE}"] = ON
#: The estimate belongs to one person, and nobody else is told that it is there.
READERS[f"POST {COMPARE}"] = Reader(("lead",), refused=404, admin=False, by="rust")
CASES += [
    compared(
        "an office beside the own ones and the open bands",
        ON,
        check=lambda body: (
            body["cohort"]["count"] == 4
            and body["cohort"]["missing_quantity"] == ["No size"]
            and {row["band_source"] for row in body["elements"]} == {"own", "reference"}
            and {"element_outside_band", "low_confidence_cohort"} <= rules(body)
        ),
    ),
    compared(
        "an office beside enough own ones",
        {**ON, "min_projects": 4},
        check=lambda body: body["cohort"]["low_confidence"] is False and body["total_band"]["count"] == 4,
    ),
    compared("in another currency and region", {**ON, "reporting_currency": "usd", "base_region": "BE"}),
    compared("in a currency without a quote", {**ON, "reporting_currency": "JPY", "min_projects": 2}),
    compared("with the quotes of another day", {**ON, "fx_date": "2026-07-04", "reporting_currency": "CHF"}),
    compared("before any quote", {**ON, "fx_date": "2020-01-01"}, check=lambda b: b["basis"]["fx_rate_date"] is None),
    compared(
        "with a series that ended long ago",
        {**ON, "index_series_id": ID.format(32)},
        check=lambda body: body["basis"]["stale"] and "stale_indices" in rules(body),
    ),
    compared("with no such series", {**ON, "index_series_id": ID.format(98), "stale_months": 24}),
    compared("only some countries", {**ON, "countries": ["de", "AT"]}, check=lambda b: b["cohort"]["count"] == 3),
    compared(
        "only some years and sizes",
        {**ON, "year_from": 2023, "year_to": 2024, "gfa_min": "1010", "gfa_max": 1020.0},
        check=lambda body: [row["name"] for row in body["cohort"]["projects"]] == ["Office 2", "Office 1"],
    ),
    compared("one region and kind", {**ON, "region": "BY", "project_type": "office", "min_projects": 1}),
    compared("empty filters", {**ON, "region": "", "project_type": "", "countries": []}),
    compared(
        "flats, of which there are only open bands",
        {**ON, "estimate_id": FLAT, "project_type": "residential"},
        check=lambda body: body["cohort"]["source"] == "reference",
    ),
    compared(
        "an estimate without an area",
        {**ON, "estimate_id": EXACT},
        check=lambda body: "missing_quantity" in rules(body),
    ),
    compared("by pupils", {**ON, "estimate_id": PUPILS, "measure": "unit"}),
    compared(
        "an office by units it does not have",
        {**ON, "measure": "unit"},
        check=lambda body: body["cohort"]["count"] == 0 and "missing_quantity" in rules(body),
    ),
    compared("on no day, which is today", {"estimate_id": OFFICE}),
    compared("somebody else's estimate", ON, 404, who="ann"),
    compared("no such estimate", {**ON, "estimate_id": ID.format(99)}, 404),
    compared("nothing to compare", {}, 422, by="python"),
    compared("too few at least", {**ON, "min_projects": 0}, 422, by="python"),
    compared("compared without sign-in", ON, 401, who=None),
]
