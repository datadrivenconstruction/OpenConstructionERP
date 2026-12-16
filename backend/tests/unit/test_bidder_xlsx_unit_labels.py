"""The bill for bidders prints units as the editor and the bid portal do, and still imports back."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from app.modules.tendering.workbooks import bidder_lines, render_bidder_xlsx, unit_code
from app.modules.tendering.xlsx_import import check_rows, parse_bidder_xlsx


@pytest.mark.parametrize(
    ("token", "label"),
    [
        ("ft2", "sq ft"),
        ("ft3", "cu ft"),
        ("ft", "ft"),
        ("yd3", "cu yd"),
        ("yd2", "sq yd"),
        ("m2", "m²"),
        ("m3", "m³"),
        ("m", "m"),
        ("pcs", "pcs"),
    ],
)
def test_unit_label_matches_the_portal(token: str, label: str) -> None:
    assert unit_code(token, "en") == label


def test_german_trade_spelling_is_kept() -> None:
    assert unit_code("lsum", "de") == "psch"
    assert unit_code("ft2", "de") == "sq ft"


def _position(ordinal: str, unit: str, qty: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(), parent_id=None, ordinal=ordinal, description=f"Item {ordinal}", unit=unit, quantity=qty
    )


def test_export_prints_labels_and_round_trips_prices() -> None:
    positions = [_position("1", "ft2", "100"), _position("2", "yd3", "12.5"), _position("3", "m2", "8")]
    lines = bidder_lines(positions, positions)
    data = render_bidder_xlsx(lines, project_name="P", package_name="K", currency="USD", deadline="", locale="en")
    wb = load_workbook(io.BytesIO(data))
    ws = wb.worksheets[0]
    header = next(r for r in range(1, 10) if ws.cell(r, 1).value == "Item")
    assert [ws.cell(header + i, 3).value for i in (1, 2, 3)] == ["sq ft", "cu yd", "m²"]
    for i, price in enumerate(("2.5", "10", "4"), start=1):
        ws.cell(header + i, 5, value=Decimal(price))
    buf = io.BytesIO()
    wb.save(buf)

    parsed = parse_bidder_xlsx(buf.getvalue())
    checks, prices, _notes, missing = check_rows(parsed.rows, {str(p.id): p for p in positions})
    assert missing == []
    assert all(not c.issues for c in checks)
    total = sum(prices[str(p.id)] * Decimal(p.quantity) for p in positions)
    assert total == Decimal("100") * Decimal("2.5") + Decimal("12.5") * 10 + Decimal("8") * 4
