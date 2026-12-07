# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Supporting materials: coverage, waste, pack rounding, and parity with the assembly engine."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.assemblies.parametric import expand_assembly
from app.modules.boq.quantity_formula import FormulaSyntaxError, evaluate_formula, validate_formula
from app.modules.takeoff.materials.errors import MaterialsError
from app.modules.takeoff.materials.packaging import (
    SupportingMaterial,
    compute_order,
    material_from_dict,
    waste_pct_from_factors,
)
from app.modules.takeoff.materials.templates import PRESETS, preset_materials, supporting_assembly

D = Decimal


def paint(**kw):
    base = {
        "key": "paint",
        "label": "Paint",
        "pack_unit": "can",
        "rate": D("0.12"),
        "rate_unit": "L",
        "pack_size": D(10),
    }
    base.update(kw)
    return SupportingMaterial(**base)


class TestCeilFloorGrammar:
    @pytest.mark.parametrize(
        ("formula", "expected"),
        [("ceil(2.0001)", 3), ("ceil(2)", 2), ("floor(2.9999)", 2), ("ceil(0)", 0), ("floor(7)", 7), ("ceil(1/3)", 1)],
    )
    def test_values(self, formula, expected):
        assert evaluate_formula(formula, {}) == D(expected)

    def test_arity_and_unknown_function(self):
        with pytest.raises(FormulaSyntaxError):
            validate_formula("ceil(1, 2)")
        with pytest.raises(FormulaSyntaxError):
            validate_formula("floor()")
        with pytest.raises(FormulaSyntaxError):
            validate_formula("sqrt(4)")


class TestRounding:
    def test_rounds_up_to_whole_packs(self):
        # 100 m2 x 0.12 L/m2 = 12 L -> two 10 L cans
        line = compute_order(paint(), 100)
        assert line.packs == 2
        assert line.purchased_qty == D(20)
        assert line.surplus_qty == D(8)

    def test_exact_multiple_does_not_add_a_pack(self):
        # 10 L need exactly one can; float noise (0.1 * 100) must not buy a second
        line = compute_order(paint(rate=D("0.1")), 100)
        assert line.packs == 1

    def test_decimal_noise_in_waste_does_not_add_a_pack(self):
        # (1 + 10/100) * 100 * 0.1 = 11 exactly in Decimal -> 11 L over 11 L cans = 1
        line = compute_order(paint(rate=D("0.1"), pack_size=D(11), waste_pct=D(10)), 100)
        assert line.packs == 1

    def test_just_over_a_pack_buys_another(self):
        assert compute_order(paint(rate=D("0.1")), D("100.01")).packs == 2

    def test_waste_and_layers(self):
        line = compute_order(paint(layers=D(2), waste_pct=D(5)), 50)
        # 50 * 2 * 1.05 * 0.12 = 12.6 L
        assert line.gross_need == D("12.6")
        assert line.packs == 2

    def test_coverage_per_pack_form(self):
        line = compute_order(
            SupportingMaterial(key="adh", label="Adhesive", pack_unit="bag", coverage_per_pack=D(4), waste_pct=D(10)),
            50,
        )
        # 55 m2 / 4 m2 per bag = 13.75 -> 14
        assert line.packs == 14
        assert line.need_unit == "m2"

    def test_zero_quantity_orders_nothing_even_with_minimum(self):
        assert compute_order(paint(min_packs=3), 0).packs == 0

    def test_tiny_quantity_orders_the_minimum(self):
        assert compute_order(paint(min_packs=3), D("0.0001")).packs == 3

    def test_minimum_below_need_is_ignored(self):
        assert compute_order(paint(min_packs=1), 1000).packs == 12

    def test_pack_multiple_sells_in_cartons(self):
        line = compute_order(paint(pack_multiple=4), 100)  # 2 cans -> one carton of 4
        assert line.packs == 4
        assert compute_order(paint(pack_multiple=4), 400).packs == 8  # 5 cans -> two cartons

    def test_minimum_dominates_warning(self):
        line = compute_order(paint(min_packs=5), 1)
        assert line.packs == 5
        assert line.warnings

    def test_huge_quantity_stays_exact(self):
        line = compute_order(paint(rate=D("0.1"), pack_size=D(1)), D("123456789012"))
        assert line.packs == 12345678902  # 12345678901.2 -> up

    def test_trace_names_every_factor(self):
        line = compute_order(paint(layers=D(2), waste_pct=D(5)), 50)
        assert "2 layer(s)" in line.trace and "5%" in line.trace and "-> 2 can" in line.trace


class TestInputValidation:
    def test_needs_exactly_one_coverage_form(self):
        with pytest.raises(MaterialsError) as e:
            SupportingMaterial(key="x", label="x", pack_unit="u").validate()
        assert e.value.code == "coverage_ambiguous"
        with pytest.raises(MaterialsError):
            paint(coverage_per_pack=D(3)).validate()

    @pytest.mark.parametrize("bad", ["abc", "NaN", "Infinity", None])
    def test_rejects_non_numbers(self, bad):
        with pytest.raises(MaterialsError):
            compute_order(paint(), bad)

    def test_rejects_negative_quantity_and_pack(self):
        with pytest.raises(MaterialsError):
            compute_order(paint(), -1)
        with pytest.raises(MaterialsError):
            paint(pack_size=D(0)).validate()
        with pytest.raises(MaterialsError):
            paint(waste_pct=D(-1)).validate()

    def test_dict_rejects_unknown_and_missing_fields(self):
        with pytest.raises(MaterialsError) as e:
            material_from_dict({"key": "a", "label": "A", "pack_unit": "u", "rate": 1, "bogus": 1})
        assert e.value.code == "unknown_field"
        with pytest.raises(MaterialsError) as e:
            material_from_dict({"label": "A", "pack_unit": "u", "rate": 1})
        assert e.value.code == "missing_field"

    def test_dict_accepts_numeric_strings(self):
        m = material_from_dict({"key": "a", "label": "A", "pack_unit": "u", "rate": "0.5", "pack_size": "2"})
        assert compute_order(m, 10).packs == 3


class TestWasteLibrary:
    def test_factor_becomes_percent(self):
        assert waste_pct_from_factors("Tile", {"tile": D("1.08")}) == D("8.00")

    def test_unknown_category_uses_default(self):
        assert waste_pct_from_factors("Slate", {"tile": D("1.08")}, D(3)) == D(3)


class TestAssemblyParity:
    """The BOQ recomputes the engine's number from the assembly's own parameters."""

    @pytest.mark.parametrize("kind", sorted(PRESETS))
    @pytest.mark.parametrize("base", ["0.5", "37.25", "123.45", "5000"])
    def test_preset_assembly_matches_engine(self, kind, base):
        mats = preset_materials(kind)
        asm = supporting_assembly("A1", "Test", base, PRESETS[kind]["unit"], mats)
        res = expand_assembly(asm["parameters"], asm["components"])
        assert res.errors == []
        for mat, line in zip(mats, res.lines, strict=True):
            assert line.computed_quantity == D(compute_order(mat, base).packs)

    def test_changing_a_rate_in_the_assembly_moves_the_order(self):
        mats = [paint()]
        asm = supporting_assembly("A1", "Wall", 100, "m2", mats)
        first = expand_assembly(asm["parameters"], asm["components"]).lines[0].computed_quantity
        out = expand_assembly(asm["parameters"], asm["components"], {"base": 1000}).lines[0].computed_quantity
        assert first == D(2) and out == D(12)

    def test_every_component_formula_is_valid_grammar(self):
        for kind in PRESETS:
            asm = supporting_assembly("A", "n", 10, "m2", preset_materials(kind))
            for c in asm["components"]:
                validate_formula(c["quantity_formula"])
                assert len(c["quantity_formula"]) <= 512

    def test_duplicate_keys_rejected(self):
        with pytest.raises(MaterialsError):
            supporting_assembly("A", "n", 1, "m2", [paint(), paint()])
