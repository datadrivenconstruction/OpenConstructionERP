"""Total captions in the exported bill are printed whole, not broken mid-word.

The captions of the subtotal, direct cost, markup, net, tax and gross rows sat in
the unit cell, the narrowest column of the table, so "Subtotal:" came out as
"Subto" over "tal:" and "Gross Total (USD):" over four lines. They now sit in the
description cell spanned up to the rate column.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pypdf

from app.modules.boq.pdf_export import generate_boq_pdf


def _boq() -> Any:
    position = SimpleNamespace(
        id=uuid.uuid4(),
        boq_id=uuid.uuid4(),
        ordinal="4.2",
        description="Arizona flagstone, sand-set, on a compacted Class II base",
        unit="SF",
        quantity=Decimal("849"),
        unit_rate=Decimal("42.90"),
        total=Decimal("36422.10"),
    )
    markup = SimpleNamespace(
        id=uuid.uuid4(),
        name="Gross profit",
        markup_type="percentage",
        category="profit",
        percentage=40.0,
        fixed_amount=Decimal("0"),
        apply_to="direct_cost",
        sort_order=0,
        is_active=True,
        amount=Decimal("14568.84"),
    )
    total = Decimal("50990.94")
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Patio",
        description="",
        status="draft",
        currency="USD",
        sections=[
            SimpleNamespace(
                id=uuid.uuid4(),
                ordinal="4",
                description="Pool flagstone patio",
                positions=[position],
                subtotal=position.total,
            )
        ],
        positions=[],
        direct_cost=position.total,
        markups=[markup],
        net_total=total,
        grand_total=total,
    )


def _lines(data: bytes) -> list[str]:
    reader = pypdf.PdfReader(io.BytesIO(data))
    return [line.strip() for page in reader.pages for line in page.extract_text().splitlines()]


def test_total_captions_are_printed_on_one_line() -> None:
    lines = _lines(generate_boq_pdf(_boq(), project_name="Patio", currency="USD", prepared_by="Estimator"))

    assert any(line.startswith("Subtotal:") for line in lines), lines
    assert any(line.startswith("Gross Total (USD):") for line in lines), lines
    assert any(line.startswith("Gross profit (40") for line in lines), lines
    # The broken forms the narrow cell produced.
    assert "Subto" not in lines
    assert "Gros" not in lines
