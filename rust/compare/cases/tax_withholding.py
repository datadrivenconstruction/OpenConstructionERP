"""Tax withholding: schemes, party standings, deductions taken and reverse-charge determinations."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import SUCCESS, Case, World, at_once, removal_cases

TABLES = [
    "oe_tax_withholding_deduction",
    "oe_tax_withholding_reverse_charge",
    "oe_tax_withholding_party",
    "oe_tax_withholding_regime",
]
ROOT = "/api/v1/tax-withholding"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "d0d0d0d0-0000-4000-8000-0000000000{:02}"
CIS, BARE_SCHEME, PLAIN = (ID.format(i) for i in range(3))
CURRENT, LAPSED, OPEN, MARKED, SOON = (ID.format(i) for i in range(10, 15))
TAKEN, NOTHING, FOREIGN_TAKEN, GROSS_ONLY = (ID.format(i) for i in range(20, 24))
DECIDED, FOREIGN_DECIDED = (ID.format(i) for i in range(30, 32))
PARTY = ID.format(40)
UNKNOWN = ID.format(99)

BASE = {
    ROOT + "/regimes/{regime_id}": f"{ROOT}/regimes/{CIS}",
    ROOT + "/party-status/{status_id}": f"{ROOT}/party-status/{CURRENT}",
    ROOT + "/deductions/{deduction_id}": f"{ROOT}/deductions/{TAKEN}",
    ROOT + "/reverse-charge/{determination_id}": f"{ROOT}/reverse-charge/{DECIDED}",
}


def at(minutes: int) -> dict[str, datetime]:
    return {"created_at": START + timedelta(minutes=minutes), "updated_at": START}


async def scheme(world: World, id: str, country: str, code: str, **values: Any) -> None:
    row = {
        "country_code": country,
        "scheme_code": code,
        "scheme_name": "Scheme " + code,
        "legal_reference": "",
        "authority": "",
        "currency_code": "GBP",
        "bands": "[]",
        "default_band_code": "",
        "materials_excluded": True,
        "vat_excluded": True,
        "verification_validity_months": 0,
        "notes": "",
        "is_active": True,
        **values,
    }
    await world.add("oe_tax_withholding_regime", id=id, **at(0), **row)


async def standing(world: World, id: str, minutes: int, **values: Any) -> None:
    row = {
        "party_id": PARTY,
        "party_type": "subcontractor",
        "party_name": "Müller Bau",
        "regime_id": CIS,
        "band_code": "net",
        "verification_reference": "",
        "valid_from": date(2025, 4, 6),
        "evidence_reference": "",
        "status": "active",
        "notes": "",
        **values,
    }
    await world.add("oe_tax_withholding_party", id=id, **at(minutes), **row)


async def taken(world: World, id: str, project: str, minutes: int, gross: str, tax: str, **values: Any) -> None:
    row = {
        "project_id": world.projects[project],
        "regime_id": CIS,
        "party_name": "",
        "payment_reference": "",
        "period_start": date(2026, 3, 6),
        "period_end": date(2026, 4, 5),
        "gross_amount": Decimal(gross),
        "qualifying_materials": Decimal("0"),
        "vat_amount": Decimal("0"),
        "taxable_base": Decimal(gross),
        "rate_pct": Decimal("20"),
        "band_code": "net",
        "tax_withheld": Decimal(tax),
        "currency_code": "GBP",
        "status": "draft",
        "return_reference": "",
        "notes": "",
        **values,
    }
    await world.add("oe_tax_withholding_deduction", id=id, **at(minutes), **row)


async def decided(world: World, id: str, project: str, minutes: int, **values: Any) -> None:
    row = {
        "project_id": world.projects[project],
        "invoice_reference": f"INV-{minutes}",
        "country_code": "GB",
        "rule_code": "GB_DRC_CONSTRUCTION",
        "buyer_accounts_for_vat": True,
        "legal_reference": "VAT Act 1994 section 55A",
        "invoice_wording": "Reverse charge applies.",
        "net_amount": Decimal("1000"),
        "vat_amount": Decimal("200.5"),
        "currency_code": "GBP",
        "status": "confirmed",
        "notes": "",
        **values,
    }
    await world.add("oe_tax_withholding_reverse_charge", id=id, **at(minutes), **row)


async def seed(world: World) -> None:
    bands = [
        {"code": "gross", "label": " Gross payment ", "rate_pct": "0", "requires_verification": True},
        {"code": "net", "rate_pct": "20.00", "extra": 1},
        {"code": "unmatched", "label": "Höherer Satz", "rate_pct": 30},
    ]
    await scheme(
        world,
        CIS,
        "GB",
        "CIS",
        bands=json.dumps(bands),
        default_band_code="unmatched",
        verification_validity_months=24,
        threshold_amount=Decimal("1000"),
    )
    await scheme(world, BARE_SCHEME, "DE", "BAU", currency_code="EUR", is_active=False)
    await scheme(world, PLAIN, "DE", "ABZ", currency_code="EUR", threshold_amount=Decimal("0"))

    today = datetime.now(tz=UTC).date()
    await standing(world, CURRENT, 1, valid_to=today + timedelta(days=200), verified_on=date(2025, 4, 1))
    await standing(world, LAPSED, 2, valid_from=date(2024, 1, 1), valid_to=today - timedelta(days=3))
    await standing(world, OPEN, 3, valid_from=date(2023, 1, 1), evidence_document_id=UNKNOWN)
    await standing(world, MARKED, 4, valid_from=date(2022, 1, 1), status="expired")
    await standing(
        world, SOON, 5, party_id=UNKNOWN, regime_id=PLAIN, valid_to=today + timedelta(days=30), status="pending"
    )

    await taken(world, TAKEN, "shared", 1, "1234.56", "246.91", status="remitted", remitted_at=date(2026, 4, 19))
    await taken(world, NOTHING, "shared", 2, "0", "0", party_id=PARTY, party_status_id=CURRENT)
    await taken(world, GROSS_ONLY, "shared", 3, "0", "5.5", period_start=date(2026, 1, 6), period_end=date(2026, 2, 5))
    await taken(world, FOREIGN_TAKEN, "foreign", 4, "10", "2")

    await decided(world, DECIDED, "shared", 1)
    await decided(world, FOREIGN_DECIDED, "foreign", 2)
    await decided(
        world,
        ID.format(32),
        "shared",
        3,
        country_code="DE",
        status="draft",
        buyer_accounts_for_vat=False,
        net_amount=Decimal("0"),
        vat_amount=Decimal("0"),
        invoice_id=UNKNOWN,
    )
    world.objects |= {"deduction_id_shared": TAKEN, "deduction_id_foreign": FOREIGN_TAKEN}
    world.objects |= {"determination_id_shared": DECIDED, "determination_id_foreign": FOREIGN_DECIDED}
    for number, place in enumerate(("own", "company", "archived"), 60):
        world.objects[f"deduction_id_{place}"] = ID.format(number)
        await taken(world, ID.format(number), place, number, "1", "0")
        world.objects[f"determination_id_{place}"] = ID.format(number + 10)
        await decided(world, ID.format(number + 10), place, number)


def _cases() -> list[Case]:
    regimes = f"{ROOT}/regimes/"
    parties = f"{ROOT}/party-status/"
    deductions = f"{ROOT}/deductions/?project_id={{shared}}"
    decisions = f"{ROOT}/reverse-charge/?project_id={{shared}}"
    rules = f"{ROOT}/reverse-charge/rules"
    narrowed = [
        (regimes, ("country_code=de", "country_code=GB", "country_code=zz", "active_only=true", "active_only=0")),
        (
            parties,
            (f"party_id={PARTY}", f"regime_id={PLAIN}", "status=expired", "status=", f"party_id={PARTY}&status=active"),
        ),
        (parties + "expiring", ("within_days=1", "within_days=30", "within_days=29", "within_days=730")),
        (rules, ("country_code=gb", "country_code=DE", "country_code=zz")),
    ]
    by_project = [
        (deductions, ("status=remitted", "status=", f"regime_id={CIS}", f"regime_id={PLAIN}", "status=void")),
        (deductions, ("period_start=2026-03-01", "period_end=2026-03-01", "period_start=2026-04-06")),
        (decisions, ("country_code=de", "status=draft", "country_code=GB&status=confirmed")),
    ]
    refused = [
        f"{regimes}?country_code=DEU",
        f"{regimes}?country_code=",
        f"{regimes}?active_only=maybe",
        f"{parties}?party_id=nobody",
        f"{parties}?status={'a' * 25}",
        f"{parties}expiring?within_days=0",
        f"{parties}expiring?within_days=731",
        f"{deductions}&period_start=2026-13-01",
        f"{decisions}&country_code=G",
    ]
    rows = [
        ("scheme", "regimes", (BARE_SCHEME, PLAIN), None),
        ("standing", "party-status", (LAPSED, OPEN, MARKED, SOON), None),
        ("deduction", "deductions", (NOTHING, GROSS_ONLY), FOREIGN_TAKEN),
        ("determination", "reverse-charge", (ID.format(32),), FOREIGN_DECIDED),
    ]
    cases = [Case(f"narrowed {path} {query}", f"{path}?{query}") for path, queries in narrowed for query in queries]
    cases += [Case(f"narrowed {path} {query}", f"{path}&{query}") for path, queries in by_project for query in queries]
    cases += [Case(f"refused {path}", path, expect=422, by="python") for path in refused]
    for name, path, ids, foreign in rows:
        cases += [Case(f"{name} {id}", f"{ROOT}/{path}/{id}") for id in ids]
        cases.append(Case(f"{name} unknown", f"{ROOT}/{path}/{UNKNOWN}", expect=404, by="python"))
        if foreign:
            cases.append(Case(f"{name} of another company", f"{ROOT}/{path}/{foreign}", who="lead", expect=404))
    return cases


CASES = _cases()
EMPTY = [
    Case("no schemes", f"{ROOT}/regimes/", check=lambda body: body == []),
    Case("no deductions", f"{ROOT}/deductions/?project_id={{shared}}", check=lambda body: body == []),
]


SCHEMES = ROOT + "/regimes/"
SCHEME = SCHEMES + "{regime_id}"
STANDINGS = ROOT + "/party-status/"
STANDING = STANDINGS + "{status_id}"
BAND = {"code": " net ", "label": "Standard", "rate_pct": "20.00"}
NEW_SCHEME = {"country_code": "ie", "scheme_code": "RCT", "scheme_name": "Contracts tax", "currency_code": "eur"}
SAME_SCHEME = {"country_code": "GB", "scheme_code": "CIS", "scheme_name": "Scheme CIS", "currency_code": "GBP"}
EVERY_FIELD = {
    **NEW_SCHEME,
    "scheme_name": "  Relevant Contracts Tax  ",
    "legal_reference": "TCA 1997 s.530",
    "authority": "Revenue",
    "bands": [BAND, {"code": "zero", "rate_pct": 0, "requires_verification": True, "extra": 1}],
    "default_band_code": "net",
    "materials_excluded": False,
    "vat_excluded": False,
    "verification_validity_months": 12,
    "threshold_amount": "1000.005",
    "notes": 'Prüfen "x"',
    "is_active": False,
}
NEW_STANDING = {"party_id": PARTY, "regime_id": CIS, "band_code": "net", "valid_from": "2026-01-01"}
FULL_STANDING = {
    **NEW_STANDING,
    "party_type": "vendor",
    "party_name": "  Müller Bau  ",
    "verification_reference": "V123",
    "verified_on": "2026-01-02",
    "valid_to": "2099-12-31",
    "evidence_document_id": UNKNOWN,
    "evidence_reference": "scan",
    "status": "active",
    "notes": "n",
}
BASE |= {
    "DELETE " + SCHEME: SCHEMES + BARE_SCHEME,
    "DELETE " + STANDING: STANDINGS + OPEN,
}
BODY = {
    "POST " + SCHEMES: NEW_SCHEME,
    "PUT " + SCHEME: SAME_SCHEME,
    "POST " + STANDINGS: NEW_STANDING,
    "PUT " + STANDING: NEW_STANDING,
}
RECORDS = {
    "DELETE " + ROOT + "/deductions/{deduction_id}": True,
    "DELETE " + ROOT + "/reverse-charge/{determination_id}": True,
}
GERMAN = {"Accept-Language": "de"}


def post(name: str, path: str, body: Any, expect: int = 201, who: str = "manager", **how: Any) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, who=who, **how)


def put(name: str, path: str, body: Any, expect: int = 200, who: str = "manager", **how: Any) -> Case:
    return Case(name, path, method="PUT", body=body, expect=expect, who=who, **how)


def delete(name: str, path: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, who=who, **how)


SCHEME_WRITES = [
    post("a scheme with every field", SCHEMES, EVERY_FIELD, check=lambda body: body["threshold_amount"] == "1000.005"),
    post(
        "a scheme with defaults",
        SCHEMES,
        NEW_SCHEME,
        check=lambda body: (body["country_code"], body["bands"], body["materials_excluded"]) == ("IE", [], True),
    ),
    post("a scheme with nulls", SCHEMES, {**NEW_SCHEME, "threshold_amount": None}),
    post("a band with a fraction", SCHEMES, {**NEW_SCHEME, "bands": [{**BAND, "rate_pct": 30.5}]}),
    post("a scheme that is there", SCHEMES, SAME_SCHEME, 409, leaves={}),
    post("a scheme that is there, German", SCHEMES, SAME_SCHEME, 409, headers=GERMAN, leaves={}),
    post("a scheme by an editor", SCHEMES, NEW_SCHEME, 403, "ann", leaves={}),
    post("a scheme twice", SCHEMES, NEW_SCHEME, again=409),
    post("a scheme four times at once", SCHEMES, NEW_SCHEME, 0, together=4, statuses=(201, 409, 500)),
    post("a rate above all", SCHEMES, {**NEW_SCHEME, "bands": [{**BAND, "rate_pct": 101}]}, 422, by="python"),
    post("a band without a rate", SCHEMES, {**NEW_SCHEME, "bands": [{"code": "x"}]}, 422, by="python"),
    post("too many bands", SCHEMES, {**NEW_SCHEME, "bands": [BAND] * 13}, 422, by="python"),
    post("a negative threshold", SCHEMES, {**NEW_SCHEME, "threshold_amount": "-1"}, 422, by="python"),
    post("a threshold beyond the column", SCHEMES, {**NEW_SCHEME, "threshold_amount": "1" * 20}, 0, by="python"),
    post("a long country", SCHEMES, {**NEW_SCHEME, "country_code": "IRL"}, 422, by="python"),
    post("a long life", SCHEMES, {**NEW_SCHEME, "verification_validity_months": 601}, 422, by="python"),
    put(
        "a scheme as it is",
        SCHEMES + PLAIN,
        {
            "country_code": "DE",
            "scheme_code": "ABZ",
            "scheme_name": "Scheme ABZ",
            "currency_code": "EUR",
            "threshold_amount": "0.0",
        },
        leaves={},
    ),
    put("a scheme rewritten", SCHEMES + CIS, EVERY_FIELD, leaves={"UPDATE oe_tax_withholding_regime": 1}),
    put(
        "a scheme with the same bands",
        SCHEMES + BARE_SCHEME,
        {
            "country_code": "DE",
            "scheme_code": "BAU",
            "scheme_name": "Another name",
            "currency_code": "EUR",
            "is_active": False,
        },
    ),
    put("a scheme renamed onto another", SCHEMES + BARE_SCHEME, SAME_SCHEME, 0, by="python"),
    put("an unknown scheme", SCHEMES + UNKNOWN, SAME_SCHEME, 404, leaves={}),
    put("an unknown scheme, German", SCHEMES + UNKNOWN, SAME_SCHEME, 404, headers=GERMAN, leaves={}),
    put("a scheme rewritten by an editor", SCHEMES + CIS, SAME_SCHEME, 403, "ann", leaves={}),
    put("a scheme rewritten twice", SCHEMES + CIS, EVERY_FIELD, again=200),
    put("a scheme rewritten four times at once", SCHEMES + CIS, EVERY_FIELD, together=4),
    delete("a scheme removed", SCHEMES + BARE_SCHEME, leaves={"DELETE oe_tax_withholding_regime": 1}),
    delete("a scheme removed with its standings", SCHEMES + PLAIN),
    delete("a scheme deducted under", SCHEMES + CIS, 0, by="python"),
    delete("an unknown scheme removed", SCHEMES + UNKNOWN, 404, leaves={}),
    delete("a scheme removed by an editor", SCHEMES + BARE_SCHEME, 403, "ann", leaves={}),
    delete("a scheme removed twice", SCHEMES + BARE_SCHEME, again=404),
    delete("a scheme removed four times at once", SCHEMES + BARE_SCHEME, 0, together=4, statuses=(204, 404)),
]
STANDING_WRITES = [
    post("a standing with every field", STANDINGS, FULL_STANDING, who="ann"),
    post("a standing with defaults", STANDINGS, NEW_STANDING, who="ann"),
    post("a standing that has run out", STANDINGS, {**FULL_STANDING, "valid_to": "2026-01-01", "status": "expired"}),
    post("a standing of an unknown scheme", STANDINGS, {**NEW_STANDING, "regime_id": UNKNOWN}, 404, leaves={}),
    post("a standing that ends first", STANDINGS, {**NEW_STANDING, "valid_to": "2025-12-31"}, 422, leaves={}),
    post("an unknown band", STANDINGS, {**NEW_STANDING, "band_code": "none"}, 422, leaves={}),
    post("an unknown band, German", STANDINGS, {**NEW_STANDING, "band_code": "none"}, 422, headers=GERMAN),
    post("a standing by a viewer", STANDINGS, NEW_STANDING, 403, "viewer", leaves={}),
    post("a standing twice", STANDINGS, NEW_STANDING, again=SUCCESS),
    post("a standing four times at once", STANDINGS, NEW_STANDING, together=4),
    post("no such day", STANDINGS, {**NEW_STANDING, "valid_from": "2026-02-30"}, 422, by="python"),
    post("no such kind", STANDINGS, {**NEW_STANDING, "party_type": "client"}, 422, by="python"),
    put("a standing rewritten", STANDINGS + CURRENT, FULL_STANDING, who="ann"),
    put("a standing emptied", STANDINGS + CURRENT, NEW_STANDING),
    put("an unknown standing", STANDINGS + UNKNOWN, NEW_STANDING, 404, leaves={}),
    put("a standing moved to an unknown scheme", STANDINGS + CURRENT, {**NEW_STANDING, "regime_id": UNKNOWN}, 404),
    put("a standing rewritten to end first", STANDINGS + CURRENT, {**NEW_STANDING, "valid_to": "2025-01-01"}, 422),
    put("a standing rewritten by a viewer", STANDINGS + CURRENT, NEW_STANDING, 403, "viewer", leaves={}),
    put("a standing rewritten twice", STANDINGS + CURRENT, FULL_STANDING, again=200),
    put("a standing rewritten four times at once", STANDINGS + CURRENT, FULL_STANDING, together=4),
    delete("a standing removed", STANDINGS + OPEN),
    delete("a standing a deduction quotes removed", STANDINGS + CURRENT),
    delete("an unknown standing removed", STANDINGS + UNKNOWN, 404, leaves={}),
    delete("a standing removed by an editor", STANDINGS + OPEN, 403, "ann", leaves={}),
    delete("a standing removed twice", STANDINGS + OPEN, again=404),
    delete("a standing removed four times at once", STANDINGS + OPEN, 0, together=4, statuses=(204, 404)),
]
CASES += SCHEME_WRITES + STANDING_WRITES
for of, record, other in (
    (ROOT + "/deductions/{}", TAKEN, FOREIGN_TAKEN),
    (ROOT + "/reverse-charge/{}", DECIDED, FOREIGN_DECIDED),
):
    CASES += removal_cases(of, record, other)
    CASES.append(at_once(of, record))
