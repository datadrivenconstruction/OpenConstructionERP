# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Charges on the final price: the solver, and the markup engine around it.

Worked example (illustrative tariff). A bill comes to 1,000,000 before a bond
premium, a 5 % levy and a 0.5 % revenue tax, all three on the contract value.
Solved together the price is 1,073,262.43: bond 14,233 (whole dollars), levy
53,663.12 and tax 5,366.31. Charged one after another on the running total they
would come to less than the contract value calls for.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.boq import final_price as fp
from app.modules.boq.models import BOQMarkup, Position
from app.modules.boq.service import (
    _banded_amount,
    _calculate_markup_amounts,
    _calculate_markup_amounts_scoped,
)

VECTORS = json.loads((Path(__file__).parents[1] / "fixtures" / "final_price_vectors.json").read_text("utf-8"))
TARIFF = VECTORS["tariff"]
BOND = {"bands": TARIFF, "rounding_step": "1"}


def _charge(raw: dict[str, Any]) -> fp.Charge:
    if "percentage" in raw:
        bands = ((None, Decimal(raw["percentage"])),)
    else:
        bands = tuple((Decimal(b["up_to"]) if b["up_to"] else None, Decimal(b["percentage"])) for b in TARIFF)
    return fp.Charge(
        bands=bands,
        deduction=Decimal(raw.get("base_deduction", "0")),
        minimum=Decimal(raw.get("minimum_amount", "0")),
        threshold=Decimal(raw["threshold_amount"]) if "threshold_amount" in raw else None,
        step=Decimal(raw["rounding_step"]) if "rounding_step" in raw else None,
    )


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["name"])
def test_worked_examples(case: dict[str, Any]) -> None:
    result = fp.solve(Decimal(case["before"]), [_charge(c) for c in case["charges"]], Decimal(case["step"]))

    assert [str(a) for a in result.amounts] == case["amounts"]
    assert result.total == Decimal(case["total"])
    assert result.total == Decimal(case["before"]) + sum(result.amounts)


@pytest.mark.parametrize("case", VECTORS["refused"], ids=lambda c: c["name"])
def test_a_price_that_cannot_exist_is_refused(case: dict[str, Any]) -> None:
    with pytest.raises(fp.FinalPriceError):
        fp.solve(Decimal("1000"), [_charge(c) for c in case["charges"]])


def test_the_exact_solution_satisfies_the_equation_everywhere() -> None:
    charges = [_charge({"bands": "tariff"}), _charge({"percentage": "5", "base_deduction": "250000"})]
    for before in ("1", "97499.99", "97500", "97500.01", "480000", "2400000", "4900000", "7300000", "123456789.01"):
        exact = fp.solve(Decimal(before), charges).exact_total
        premium = fp.tariff(charges[0], exact)
        levy = max(Fraction(0), exact - 250000) * Fraction(5, 100)
        assert exact == Fraction(Decimal(before)) + premium + levy


@pytest.mark.parametrize(("value", "expected"), [("13.49", "13"), ("13.50", "14"), ("13.51", "14"), ("-13.5", "-14")])
def test_half_up_rounding(value: str, expected: str) -> None:
    assert fp.round_to_step(Fraction(Decimal(value)), Decimal("1")) == Decimal(expected)


def test_rounded_charges_agree_with_the_printed_price_around_every_boundary() -> None:
    charges = [_charge({"bands": "tariff", "rounding_step": "1"}), _charge({"percentage": "7.35"})]
    for cents in range(9_749_000, 9_751_000, 7):
        before = Decimal(cents) / 100
        result = fp.solve(before, charges)
        assert result.amounts[0] == fp.round_to_step(fp.tariff(charges[0], Fraction(result.total)), Decimal("1"))
        assert result.amounts[1] == fp.round_to_step(Fraction(result.total) * Fraction(735, 10000), Decimal("0.01"))


# ── In the bill ─────────────────────────────────────────────────────────────


def _mk(name: str, **kw: Any) -> BOQMarkup:
    markup = BOQMarkup(
        boq_id=None,
        name=name,
        markup_type=kw.get("kind", "percentage"),
        category=kw.get("category", "other"),
        percentage=kw.get("pct", "0"),
        fixed_amount=kw.get("fixed", "0"),
        apply_to=kw.get("on", "final_price"),
        sort_order=kw.get("order", 0),
        is_active=kw.get("active", True),
        scope_position_id=kw.get("scope"),
        overrides_id=kw.get("overrides"),
        metadata_=kw.get("meta", {}),
    )
    markup.id = uuid.uuid4()
    return markup


def _pos(total: str, parent: uuid.UUID | None = None, *, section: bool = False) -> Position:
    row = Position(
        boq_id=None,
        parent_id=parent,
        ordinal="1",
        description="x",
        unit="" if section else "m",
        quantity="0" if section else "1",
        unit_rate="0" if section else total,
        total="0" if section else total,
        metadata_={},
    )
    row.id = uuid.uuid4()
    return row


def _amounts(rows: list[tuple[BOQMarkup, Decimal]]) -> dict[str, Decimal]:
    return {m.name: a.quantize(Decimal("0.01")) for m, a in rows}


def _group() -> list[BOQMarkup]:
    return [
        _mk("Bond", kind="banded", category="bond", meta=BOND, order=5),
        _mk("Levy", pct="5", order=6),
        _mk("Revenue tax", pct="0.5", order=7),
    ]


def test_the_bill_prices_the_group_wherever_its_lines_stand() -> None:
    """Order must not matter: a charge added first still covers the overhead below it."""
    overhead = _mk("Overhead", pct="25", on="direct_cost", category="overhead", order=9)
    for stack in ([overhead, *_group()], [*_group(), overhead], [_group()[0], overhead, *_group()[1:]]):
        amounts = _amounts(_calculate_markup_amounts(Decimal("800000"), stack))
        assert amounts == {
            "Overhead": Decimal("200000.00"),
            "Bond": Decimal("14233.00"),
            "Levy": Decimal("53663.12"),
            "Revenue tax": Decimal("5366.31"),
        }


def test_vat_is_added_on_top_of_the_final_price() -> None:
    vat = _mk("VAT", pct="20", on="cumulative", category="tax", order=1)
    amounts = _amounts(_calculate_markup_amounts(Decimal("1000000"), [vat, *_group()]))

    assert amounts["Bond"] == Decimal("14233.00")
    assert amounts["VAT"] == Decimal("214652.49")  # 20 % of 1,073,262.43


@pytest.mark.asyncio
async def test_a_tax_on_the_direct_cost_beside_a_bond_is_named() -> None:
    """The bill comes to 1,215,657.00, the offer that taxes its whole net to 1,218,788.40."""
    from app.core.validation.engine import ValidationContext
    from app.modules.boq.validators import TaxCoversMarkups
    from app.modules.offers import pricing

    direct = Decimal("1000000")

    async def check(basis: str) -> tuple[Decimal, Decimal, list[Any]]:
        stack = [
            _mk("Bond", kind="banded", category="bond", meta=BOND, order=1),
            _mk("VAT", pct="20", on=basis, category="tax", order=2),
        ]
        amounts = _amounts(_calculate_markup_amounts(direct, stack))
        offer = pricing.compose(
            [{"kind": "item", "quantity": "1", "unit_rate": str(direct)}],
            currency="USD",
            markups=[{"label": "Bond", "amount": str(amounts["Bond"])}],
            tax_rate=Decimal("20"),
        )
        fields = ("name", "markup_type", "category", "percentage", "fixed_amount", "apply_to", "sort_order")
        rows = [{"id": str(m.id), "is_active": True} | {f: getattr(m, f) for f in fields} for m in stack]
        findings = await TaxCoversMarkups().validate(ValidationContext(data={"markups": rows}))
        return direct + sum(amounts.values()), Decimal(offer["totals"]["gross"]), findings

    bill, offered, findings = await check("direct_cost")
    assert (bill, offered) == (Decimal("1215657.00"), Decimal("1218788.40"))
    assert [(f.passed, f.details["markups"]) for f in findings] == [(False, ["Bond"])]
    assert "VAT" in findings[0].message
    assert "Bond" in findings[0].message

    bill, offered, findings = await check("cumulative")
    assert bill == offered == Decimal("1216363.20")
    assert findings == []


def test_results_keep_the_order_of_the_bill() -> None:
    stack = [_mk("VAT", pct="20", on="cumulative", category="tax"), *_group(), _mk("Off", pct="9", active=False)]
    assert [m for m, _ in _calculate_markup_amounts(Decimal("100"), stack)] == stack


def test_an_impossible_group_is_refused_not_priced() -> None:
    with pytest.raises(HTTPException) as caught:
        _calculate_markup_amounts(Decimal("100"), [_mk("A", pct="70"), _mk("B", pct="40")])
    assert caught.value.status_code == 409
    assert "110" in str(caught.value.detail)


def test_a_bill_with_section_lines_settles_the_group_once_on_the_whole_price() -> None:
    a, b = _pos("0", section=True), _pos("0", section=True)
    positions = [a, b, _pos("300000", a.id), _pos("600000", b.id)]
    extra = _mk("Access", fixed="100000", kind="fixed", on="direct_cost", scope=a.id)
    bases: dict[int, Decimal] = {}
    group = _group()
    vat = _mk("VAT", pct="20", on="cumulative", category="tax")
    reduced = _mk("VAT reduced", pct="10", on="cumulative", category="tax", scope=a.id, overrides=vat.id)

    rows = _calculate_markup_amounts_scoped(
        Decimal("900000"), [extra, vat, reduced, *group], positions, bases_out=bases
    )
    amounts = _amounts(rows)

    assert [amounts[m.name] for m in group] == [Decimal("14233.00"), Decimal("53663.12"), Decimal("5366.31")]
    assert bases[id(group[0])] == Decimal("1073262.43")
    # Both VAT rates together cover the final price once.
    assert (bases[id(vat)] + bases[id(reduced)]).quantize(Decimal("0.01")) == Decimal("1073262.43")


def test_a_bill_without_the_new_basis_does_not_move() -> None:
    """Full-precision amounts as before: no reordering, no early rounding."""
    stack = [
        _mk("Overhead", pct="7.35", on="direct_cost", category="overhead"),
        _mk("VAT", pct="19", on="cumulative", category="tax"),
        _mk("Bond", kind="banded", on="cumulative", category="bond", meta={"bands": TARIFF}),
    ]
    rows = _calculate_markup_amounts(Decimal("333333.33"), stack)
    overhead = Decimal("333333.33") * Decimal("7.35") / 100
    vat = (Decimal("333333.33") + overhead) * 19 / 100
    base = Decimal("333333.33") + overhead + vat
    assert [a for _, a in rows] == [overhead, vat, _banded_amount(base, {"bands": TARIFF})]


def test_a_rate_card_on_a_known_base_keeps_its_minimum_and_rounding() -> None:
    assert _banded_amount(Decimal("1000000"), BOND) == Decimal("13500")
    assert _banded_amount(Decimal("1000"), {**BOND, "minimum_amount": "250"}) == Decimal("250")
    assert _banded_amount(Decimal("0"), {**BOND, "minimum_amount": "250"}) == Decimal("0")


# ── The other places that show the number ───────────────────────────────────


def test_a_sealed_estimate_keeps_the_tiers_and_old_seals_keep_their_fingerprint() -> None:
    from app.modules.estimate_archive import engine

    def payload(pricing: dict[str, Any] | None) -> dict[str, Any]:
        row = {
            "id": "b",
            "name": "Bond",
            "category": "bond",
            "markup_type": "banded",
            "apply_to": "final_price",
            "sort_order": 1,
        }
        if pricing is not None:
            row["pricing"] = pricing
        return engine.build_payload(
            estimate={"currency": "USD"},
            positions=[{"ordinal": "1", "unit": "m", "quantity": "1", "unit_rate": "1000000"}],
            markups=[row],
            attachments=[],
        )

    assert engine.payload_totals(payload(BOND))["grand_total"] == Decimal("1013636.00")
    assert "pricing" not in payload({})["markups"][0]
    assert engine.seal_digest(payload({})) == engine.seal_digest(payload(None))


@pytest.mark.asyncio
async def test_validation_names_an_impossible_group_and_an_ended_card() -> None:
    from app.core.validation.engine import ValidationContext
    from app.modules.boq.validators import MarkupFinalPriceSolvable, MarkupRateCardCurrent

    def row(name: str, pct: str, **pricing: Any) -> dict[str, Any]:
        return {"id": name, "name": name, "percentage": pct, "apply_to": "final_price", "pricing": pricing}

    def context(*rows: dict[str, Any]) -> ValidationContext:
        return ValidationContext(data={"markups": list(rows)}, metadata={"locale": "en"})

    bad = await MarkupFinalPriceSolvable().validate(context(row("A", "70"), row("B", "40")))
    assert [r.passed for r in bad] == [False]
    assert "110" in bad[0].message
    assert [r.passed for r in await MarkupFinalPriceSolvable().validate(context(row("A", "5")))] == [True]
    assert await MarkupFinalPriceSolvable().validate(context()) == []

    ended = {"name": "Bond 2020", "version": 2, "valid_to": "2020-12-31"}
    stale = await MarkupRateCardCurrent().validate(context(row("A", "5", rate_card=ended)))
    assert "Bond 2020" in stale[0].message
    assert await MarkupRateCardCurrent().validate(context(row("A", "5", rate_card={"valid_to": None}))) == []


# ── One figure everywhere ───────────────────────────────────────────────────


def _fractional_bill() -> tuple[list[Position], list[BOQMarkup]]:
    """Two sections and percentages that leave fractions of a cent on every line."""
    a, b = _pos("0", section=True), _pos("0", section=True)
    positions = [a, b, _pos("12345.67", a.id), _pos("98765.43", b.id)]
    markups = [
        _mk("Overhead", pct="7.35", on="direct_cost", category="overhead", order=1),
        _mk("Risk", pct="1.115", on="cumulative", category="contingency", order=2),
        *_group(),
        _mk("VAT", pct="19", on="cumulative", category="tax", order=9),
    ]
    return positions, markups


@pytest.mark.parametrize("scoped", [False, True])
def test_printed_lines_add_up_to_the_price_the_charges_are_taken_on(scoped: bool) -> None:
    positions, markups = _fractional_bill()
    if scoped:
        access = _mk("Access", pct="3.333", on="direct_cost", category="overhead", scope=positions[0].id, order=3)
        markups.insert(2, access)
    direct = Decimal("111111.10")
    bases: dict[int, Decimal] = {}
    rows = _calculate_markup_amounts_scoped(direct, markups, positions, bases_out=bases)

    assert all(amount == amount.quantize(Decimal("0.01")) for _m, amount in rows)
    price = direct + sum(amount for m, amount in rows if m.name != "VAT")
    by_name = {m.name: (m, amount) for m, amount in rows}
    for name, rate, step in (("Levy", "0.05", "0.01"), ("Revenue tax", "0.005", "0.01")):
        line, amount = by_name[name]
        assert bases[id(line)] == price
        assert amount == fp.round_to_step(Fraction(price) * Fraction(Decimal(rate)), Decimal(step))
    assert by_name["Bond"][1] == fp.round_to_step(Fraction(_banded_amount(price, {"bands": TARIFF})), Decimal("1"))
    assert abs(by_name["VAT"][1] - price * Decimal("0.19")) <= Decimal("0.01")


def test_offer_and_list_show_the_total_of_the_bill() -> None:
    from app.modules.boq.repository import _final_price_markups

    _positions, markups = _fractional_bill()
    direct = Decimal("111111.10")
    bill = sum(a for _m, a in _calculate_markup_amounts_scoped(direct, markups))
    assert _final_price_markups(direct, markups, "USD") == bill


def test_a_received_invoice_is_checked_against_the_solved_charge() -> None:
    from app.modules.boq.gaeb_x89 import _final_price_expected

    levy = _mk("Levy", pct="10")
    assert _final_price_expected(Decimal("900"), [levy]) == {id(levy): Decimal("100.00")}
    assert _final_price_expected(Decimal("900"), [_mk("Overhead", pct="10", on="direct_cost")]) == {}
