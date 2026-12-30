"""Tax withholding: schemes, party standings, deductions taken and reverse-charge determinations."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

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
