# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Invoice text to carrier, quantity and period; site x carrier energy balance."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.carbon import site_energy as se

D = Decimal


def test_german_electricity_invoice_is_read() -> None:
    r = se.read_invoice_text("Stromrechnung Nr. SR-2025-0042\nAbrechnungszeitraum 03/2025\nVerbrauch 42.350,5 kWh")
    assert (r.carrier, r.unit, r.period) == ("electricity", "kWh", "2025-03")
    assert r.amount == D("42350.5")
    assert r.document_ref == "SR-2025-0042"
    assert r.confidence >= D("0.9")


def test_diesel_receipt_with_iso_period() -> None:
    r = se.read_invoice_text("Tankbeleg Diesel 2025-07 Menge 1.250 Liter")
    assert (r.carrier, r.unit, r.period, r.amount) == ("diesel", "L", "2025-07", D("1250"))


def test_unreadable_text_has_zero_confidence() -> None:
    r = se.read_invoice_text("hello")
    assert r.carrier == "" and r.amount is None and r.confidence == 0


def test_gas_m3_and_mwh_convert_to_kwh() -> None:
    amount, unit, kwh = se.to_canonical("natural_gas", D("100"), "m3")
    assert (amount, unit) == (D("1030.0"), "kWh") and kwh == amount
    amount, _, _ = se.to_canonical("electricity", D("2"), "MWh")
    assert amount == D("2000")


def test_unit_that_does_not_fit_the_carrier_is_rejected() -> None:
    with pytest.raises(ValueError):
        se.to_canonical("diesel", D("10"), "kWh")


def test_balance_groups_by_site_and_carrier() -> None:
    rows = [
        {
            "site_id": "a",
            "site_name": "Site B",
            "carrier": "diesel",
            "period": "2025-01",
            "amount": 100,
            "unit": "L",
            "energy_kwh": 1000,
            "co2e_kg": 266,
        },
        {
            "site_id": "a",
            "site_name": "Site B",
            "carrier": "electricity",
            "period": "2025-01",
            "amount": 500,
            "unit": "kWh",
            "energy_kwh": 500,
            "co2e_kg": 190,
        },
        {
            "site_id": "a",
            "site_name": "Site B",
            "carrier": "diesel",
            "period": "2025-02",
            "amount": 50,
            "unit": "L",
            "energy_kwh": 500,
            "co2e_kg": 133,
        },
        {
            "site_id": "b",
            "site_name": "Site A",
            "carrier": "electricity",
            "period": "2025-01",
            "amount": 10,
            "unit": "kWh",
            "energy_kwh": 10,
            "co2e_kg": 3.8,
        },
    ]
    out = se.energy_balance(rows)
    assert [s["site_name"] for s in out["sites"]] == ["Site A", "Site B"]
    b = out["sites"][1]
    assert [c["carrier"] for c in b["carriers"]] == ["electricity", "diesel"]
    assert D(b["carriers"][1]["amount"]) == 150 and D(b["energy_kwh"]) == 2000
    assert D(out["total"]["energy_kwh"]) == 2010 and D(out["by_carrier"]["diesel"]["co2e_kg"]) == 399
