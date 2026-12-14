"""Deterministic documents the compliance golden tests and the official-validator runner share.

Every builder here is pure and database-free. The golden files under
``tests/fixtures/compliance`` are what these produce today; a validator run
(``scripts/compliance_validators.py``) checks the same bytes against the
published rule sets, so a golden file is only ever a document that passed them.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "compliance"


def einvoice_invoice() -> dict:
    """A two-line German progress invoice with both parties reachable electronically."""
    return {
        "invoice_number": "RE-2026-0007",
        "invoice_direction": "receivable",
        "invoice_date": "2026-07-05",
        "due_date": "2026-08-04",
        "currency_code": "EUR",
        "amount_subtotal": Decimal("1000.00"),
        "tax_amount": Decimal("190.00"),
        "retention_amount": Decimal("50.00"),
        "amount_total": Decimal("1140.00"),
        "notes": "Abschlagsrechnung 2",
        "metadata": {
            "einvoice": {
                "seller": {
                    "name": "Nordbau GmbH",
                    "vat_id": "DE123456789",
                    "line1": "Baustrasse 1",
                    "postcode": "10115",
                    "city": "Berlin",
                    "country_code": "DE",
                    "contact_name": "Anke Reimann",
                    "contact_phone": "+49 30 1234560",
                    "contact_email": "rechnung@nordbau.example",
                    "electronic_address": "rechnung@nordbau.example",
                },
                "buyer": {
                    "name": "Stadt Beispielstadt",
                    "postcode": "12345",
                    "city": "Beispielstadt",
                    "country_code": "DE",
                    "electronic_address": "04011000-1234512345-06",
                    "electronic_address_scheme": "0204",
                },
                "buyer_reference": "04011000-1234512345-06",
                "payee_iban": "DE02120300000000202051",
                "payee_account_name": "Nordbau GmbH",
                "delivery_date": "2026-06-30",
                "period_start": "2026-06-01",
                "period_end": "2026-06-30",
                "payment_terms": "Zahlbar innerhalb von 30 Tagen netto",
            }
        },
    }


def einvoice_lines() -> list[dict]:
    return [
        {
            "description": "Stahlbeton C30/37",
            "unit": "m3",
            "quantity": Decimal("40"),
            "unit_rate": Decimal("20"),
            "amount": Decimal("800.00"),
        },
        {
            "description": "Schalung",
            "unit": "m2",
            "quantity": Decimal("100"),
            "unit_rate": Decimal("2"),
            "amount": Decimal("200.00"),
        },
    ]


def gaeb_bill():
    from tests.unit.test_gaeb_export_xsd import _build_demo_boq

    return _build_demo_boq()


_ID = re.compile(r'(\bID=")[^"]*(")')
_DATE = re.compile(r"<(Date)>\d{4}-\d{2}-\d{2}</\1>")


def normalize_gaeb(xml: str) -> str:
    """Strip what differs per run (minted ids, today's date) so the document can be pinned."""
    xml = _ID.sub(r"\1X\2", xml)
    return _DATE.sub(r"<\1>2026-01-01</\1>", xml)


def golden_path(*parts: str) -> Path:
    return GOLDEN_DIR.joinpath(*parts)


