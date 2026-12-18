"""The editor's "markups in unit prices" preview and the draft label of the offer PDF."""

from __future__ import annotations

import io
from decimal import Decimal

import pypdf
import pytest

from app.modules.offers import pack as pack_mod
from app.modules.offers import pdf, pricing

ITEMS = [
    {"kind": "item", "ordinal": "1", "description": "Tiling", "unit": "m2", "quantity": "7", "unit_rate": "3.33"},
    {"kind": "item", "ordinal": "2", "description": "Paint", "unit": "m2", "quantity": "3", "unit_rate": "1.11"},
    {"kind": "item", "ordinal": "3", "description": "Skip hire", "unit": "pcs", "quantity": "1", "unit_rate": "5.00"},
]
MARKUPS = [{"label": "Overhead", "amount": "1.37"}, {"label": "Contingency", "amount": "0.41"}]


def _both():
    net = sum((Decimal(i["quantity"]) * Decimal(i["unit_rate"]) for i in ITEMS), Decimal(0)) + Decimal("1.78")
    folded_items = [dict(i) for i in ITEMS]
    folded = pricing.build_lines(folded_items, currency="EUR", markups=MARKUPS, presentation="spread")
    itemised = pricing.build_lines(ITEMS, currency="EUR", markups=MARKUPS, presentation="lines")
    return folded, itemised, net


def test_both_pictures_reach_the_same_net_to_the_cent() -> None:
    folded, itemised, net = _both()
    cmp = pricing.markup_comparison(folded["lines"], itemised["lines"], currency="EUR")
    assert cmp["totals_match"] is True
    assert Decimal(cmp["net_folded"]) == Decimal(cmp["net_itemised"]) == net
    assert sum(Decimal(r["total_after"]) for r in cmp["rows"]) == net


def test_rows_pair_before_and_after_and_name_the_markups() -> None:
    folded, itemised, _ = _both()
    cmp = pricing.markup_comparison(folded["lines"], itemised["lines"], currency="EUR")
    assert [r["ordinal"] for r in cmp["rows"]] == ["1", "2", "3"]
    assert cmp["rows"][0]["unit_rate_before"] == "3.33"
    assert Decimal(cmp["rows"][0]["unit_rate_after"]) > Decimal("3.33")
    assert [m["label"] for m in cmp["markups"]] == ["Overhead", "Contingency"]


def test_the_rounding_residual_sits_on_the_largest_exact_line_and_is_reported() -> None:
    folded, itemised, _ = _both()
    cmp = pricing.markup_comparison(folded["lines"], itemised["lines"], currency="EUR")
    assert cmp["residual"] is not None
    assert cmp["residual"]["ordinal"] == "3"
    skip = cmp["rows"][2]
    assert skip["unit_rate_after"] == skip["total_after"]
    assert not any(ln.get("rounding") for ln in folded["lines"])


@pytest.mark.parametrize("seed", range(40))
def test_folded_lines_sum_exactly_for_awkward_figures(seed: int) -> None:
    rate = Decimal(1 + (seed * 37) % 997) / Decimal(97)
    items = [
        {"kind": "item", "ordinal": str(n), "description": f"L{n}", "quantity": str(n + seed % 5 + 1),
         "unit_rate": str(rate.quantize(Decimal("0.01")) + n)}
        for n in range(1, 7)
    ]  # fmt: skip
    markups = [{"label": "M", "amount": str(Decimal(seed * 13 % 700) / Decimal(7))}]
    folded = pricing.build_lines(items, currency="EUR", markups=markups, presentation="spread")
    itemised = pricing.build_lines(items, currency="EUR", markups=markups, presentation="lines")
    cmp = pricing.markup_comparison(folded["lines"], itemised["lines"], currency="EUR")
    assert cmp["totals_match"] is True
    assert sum(Decimal(r["total_after"]) for r in cmp["rows"]) == Decimal(cmp["net_folded"])


def _pdf_text(lines, *, draft: bool) -> str:
    built_totals = pricing.totals(lines, currency="EUR", estimate_net=None)
    data = {
        "number": "AN-1", "revision": "A", "locale": "en", "currency": "EUR", "title": "Offer",
        "issue_date": "2026-11-05", "valid_until": "2026-12-05", "pack": pack_mod.pack_for("DE", None),
        "tax_mode": "standard", "customer": {"name": "Client"}, "texts": {}, "schedule": [],
        "tax_label": "VAT", "lines": lines, "totals": built_totals, "project_name": "Site",
    }  # fmt: skip
    raw, _ = pdf.render_offer(data, draft=draft)
    return "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(raw)).pages)


def test_pdf_hides_markup_lines_when_folded_and_prints_them_when_itemised() -> None:
    folded, itemised, _ = _both()
    hidden = _pdf_text(folded["lines"], draft=False)
    shown = _pdf_text(itemised["lines"], draft=False)
    assert "Overhead" not in hidden and "Contingency" not in hidden
    assert "Overhead" in shown and "Contingency" in shown


def test_the_draft_label_is_printed_for_a_draft_and_never_for_a_sent_offer() -> None:
    folded, _, _ = _both()
    assert "DRAFT" in _pdf_text(folded["lines"], draft=True)
    assert "DRAFT" not in _pdf_text(folded["lines"], draft=False)
