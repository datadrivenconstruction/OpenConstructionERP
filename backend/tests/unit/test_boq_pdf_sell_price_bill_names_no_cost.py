"""A bill without markups does not label its prices as direct cost.

A client version carries sell prices only. Its PDF printed "Direct Cost" over
the client's prices and a zero "Markups" row, which names the client's prices
as the contractor's cost. Without a non-tax markup the net total says it all.
"""

from __future__ import annotations

import io
from typing import Any

import pypdf

from app.modules.boq.pdf_export import generate_boq_pdf, generate_boq_pdf_simple
from tests.unit.test_boq_pdf_total_captions_stay_whole import _boq


def _text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(data)).pages)


def _sell_only() -> Any:
    boq = _boq()
    boq.markups = []
    boq.net_total = boq.grand_total = boq.direct_cost
    return boq


def test_sell_price_bill_prints_no_direct_cost_or_markup_row() -> None:
    for gen in (generate_boq_pdf, generate_boq_pdf_simple):
        text = _text(gen(_sell_only(), project_name="Patio", currency="USD", prepared_by="Estimator"))
        assert "Direct Cost" not in text and "Direct cost" not in text, (gen.__name__, text)
        assert "Markups" not in text, (gen.__name__, text)
        assert "36,422.10" in text, (gen.__name__, text)


def test_bill_with_a_markup_still_shows_its_cost_build_up() -> None:
    text = _text(generate_boq_pdf(_boq(), project_name="Patio", currency="USD", prepared_by="Estimator"))
    assert "Direct" in text, text
    assert "Gross profit (40" in text, text
