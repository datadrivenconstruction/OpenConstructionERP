"""Senegal pack: shared UEMOA/OHADA data, tax rows, identifiers, chart template, rule set and manifest."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.core import uemoa_ohada
from app.core.currency_registry import minor_units, money_quantum
from app.core.tax import get_vat_rate
from app.core.validation import rules as rules_pkg
from app.core.validation.engine import ValidationContext, rule_registry
from app.core.validation.identifiers import validate_identifier
from app.modules.accounting_sync import templates as charts
from app.modules.contracts.compliance_packs import RULE_PACKS, resolve_pack
from app.modules.legal_entities import tax_ids

_ROOT = Path(__file__).resolve().parents[3]
_TAX_SEED = _ROOT / "backend/app/modules/i18n_foundation/seed_data/tax_configurations.json"


def test_shared_region_data() -> None:
    assert set(uemoa_ohada.uemoa_members()) == {"BF", "BJ", "CI", "GW", "ML", "NE", "SN", "TG"}
    assert set(uemoa_ohada.uemoa_members()) <= set(uemoa_ohada.ohada_members())
    assert len(uemoa_ohada.ohada_members()) == 17
    assert uemoa_ohada.xof_per_eur() == Decimal("655.957")
    assert uemoa_ohada.is_uemoa(" sn ") and not uemoa_ohada.is_uemoa("GH")
    assert uemoa_ohada.is_ohada("CM") and not uemoa_ohada.is_uemoa("CM")


def test_xof_has_no_minor_unit() -> None:
    assert minor_units("XOF") == 0
    assert money_quantum("XOF") == Decimal("1")


def test_senegal_tax_rows_sit_inside_the_uemoa_bands() -> None:
    rows = [r for r in json.loads(_TAX_SEED.read_text(encoding="utf-8")) if r["country_code"] == "SN"]
    by_code = {r["tax_code"]: r for r in rows}
    assert Decimal(by_code["TVA"]["rate_pct"]) == Decimal("18")
    assert by_code["TVA"]["is_default"] is True
    assert Decimal(by_code["TVA_RED"]["rate_pct"]) == Decimal("10")
    low, high = uemoa_ohada.standard_rate_band()
    assert low <= Decimal(by_code["TVA"]["rate_pct"]) <= high
    low, high = uemoa_ohada.reduced_rate_band()
    assert low <= Decimal(by_code["TVA_RED"]["rate_pct"]) <= high
    assert all(
        r["metadata"]["review"]["status"] == "unconfirmed" and r["metadata"]["source"]["legal_reference"] for r in rows
    )
    assert get_vat_rate("SN") == Decimal("0.18")
    assert get_vat_rate("SN", "reduced") == Decimal("0.10")


def test_syscohada_template_is_offered_to_every_ohada_state() -> None:
    for country in ("SN", "ML", "CI", "CM"):
        found = {t["key"]: t for t in charts.list_templates(country)}
        assert found["OHADA-SYSCOHADA"]["country_code"] == country
    assert "OHADA-SYSCOHADA" not in {t["key"] for t in charts.list_templates("DE")}
    assert "OHADA-SYSCOHADA" not in {t["key"] for t in charts.list_templates(None)}
    tpl = charts.get_template("OHADA-SYSCOHADA")
    assert set(tpl["accounts"]) == set(charts.categories())
    assert tpl["review_status"] == "needs_expert_review"
    # Every account sits in the class its SYSCOHADA number says: 4 third parties, 5 cash, 6 charges, 7 income.
    assert tpl["accounts"]["ar_control"][0][0] == "4" and tpl["accounts"]["bank"][0][0] == "5"
    assert tpl["accounts"]["subcontract_cost"][0][0] == "6" and tpl["accounts"]["revenue"][0][0] == "7"
    assert charts.tax_rate("SN", "TVA") == Decimal("18.0")


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("tax_registration", "0012345672G3", True),
        ("tax_registration", "001 2345 672G3", True),
        ("tax_registration", "1234", False),
        ("tax_registration", "ABCDEFGHI", False),
        ("company_register", "SN-DKR-2015-B-1234", True),
        ("company_register", "sn.dkr.2015.b.1234", True),
        ("company_register", "1234", False),
    ],
)
def test_senegal_identifiers(kind: str, value: str, expected: bool) -> None:
    result = validate_identifier("SN", kind, value)
    assert result.passed is expected
    assert result.needs_expert_review


def test_entity_invoice_mentions() -> None:
    schemes = {s.scheme: s for s in tax_ids.schemes_for("SN")}
    assert set(schemes) == {"ninea", "rccm"}
    assert schemes["ninea"].mandatory_on_invoice and schemes["rccm"].mandatory_on_invoice
    assert schemes["ninea"].matches("0012345672G3") and not schemes["ninea"].matches("12")
    assert schemes["rccm"].matches("SNDKR2015B1234")


def _run(
    markups: list[dict], positions: list[dict] | None = None, currency: str | None = None
) -> dict[str, list[bool]]:
    rules_pkg.register_builtin_rules()
    data: dict = {"positions": positions or [], "markups": markups}
    if currency:
        data["currency"] = currency
    ctx = ValidationContext(data=data, metadata={"locale": "en"})
    return {
        r.rule_id: [x.passed for x in asyncio.run(r.validate(ctx))]
        for r in rule_registry.get_rules_for_sets(["senegal"])
    }


def test_senegal_rule_set_membership() -> None:
    rules_pkg.register_builtin_rules()
    assert {r.rule_id for r in rule_registry.get_rules_for_sets(["senegal"])} == {
        "senegal.dqe_item_numbering",
        "senegal.tva_line_present",
        "senegal.tva_rate_known",
        "senegal.xof_whole_amounts",
    }


def test_tva_line_and_rate() -> None:
    good = [{"name": "Frais generaux", "percentage": "10"}, {"name": "TVA", "percentage": "18"}]
    assert _run(good)["senegal.tva_line_present"] == [True]
    assert _run(good)["senegal.tva_rate_known"] == [True]
    assert _run([{"name": "TVA hotel", "percentage": "10"}])["senegal.tva_rate_known"] == [True]
    assert _run([{"name": "TVA", "percentage": "81"}])["senegal.tva_rate_known"] == [False]
    assert _run([{"name": "Frais generaux", "percentage": "10"}])["senegal.tva_line_present"] == [False]
    assert _run([])["senegal.tva_line_present"] == []


def test_xof_amounts_are_whole() -> None:
    whole = [{"id": "a", "ordinal": "1.1", "total": "1500000", "type": "position"}]
    cents = [{"id": "a", "ordinal": "1.1", "total": "1500000.50", "type": "position"}]
    assert _run([], whole, "XOF")["senegal.xof_whole_amounts"] == [True]
    assert _run([], cents, "XOF")["senegal.xof_whole_amounts"] == [False]
    assert _run([{"name": "TVA", "percentage": "18", "amount": "270000.5"}], [], "XOF")[
        "senegal.xof_whole_amounts"
    ] == [False]
    # A bill in another currency, or with none stated, is not judged by the franc rule.
    assert _run([], cents, "EUR")["senegal.xof_whole_amounts"] == []
    assert _run([], cents)["senegal.xof_whole_amounts"] == []


def test_dqe_item_numbering() -> None:
    def ordinals(*values: str) -> list[bool]:
        pos = [{"id": str(i), "ordinal": v, "type": "position"} for i, v in enumerate(values)]
        return _run([], pos)["senegal.dqe_item_numbering"]

    assert ordinals("1.1", "2.3.1") == [True, True]
    assert ordinals("1", "") == [False, False]


def test_compliance_pack_reaches_senegal() -> None:
    assert resolve_pack("SN", None) == "sn_compliance"
    assert resolve_pack(None, "Senegal") == "sn_compliance"
    assert RULE_PACKS["sn_compliance"]["rule_sets"] == ["boq_quality", "senegal"]


def test_pack_manifest_and_rule_pack_documents() -> None:
    path = _ROOT / "packs/senegal-sn/src/openconstructionerp_senegal_sn/manifest.py"
    spec = importlib.util.spec_from_file_location("_sn_manifest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest = module.MANIFEST
    assert manifest.slug == "senegal-sn"
    assert manifest.default_currency == "XOF"
    assert manifest.default_locale == "fr"
    assert manifest.cwicr_regions == []
    assert manifest.validation_rule_sets == ["senegal"]
    assert manifest.metadata["country"] == "SN"
    assert manifest.metadata["currency"]["minor_unit_digits"] == 0
    assert manifest.metadata["currency"]["peg_xof_per_eur"] == "655.957"
    assert manifest.metadata["review_status"] == "unconfirmed"
    assert set(manifest.metadata["shared_regions"]["uemoa_members"]) == set(uemoa_ohada.uemoa_members())
    docs = path.parent / "rule_packs"
    for name in manifest.validation_rule_packs:
        doc = json.loads((docs / f"{name}.json").read_text(encoding="utf-8"))
        assert doc["rule_pack_id"] == name
        assert doc["jurisdiction"] == "SN"
        assert doc["review_status"].startswith("unconfirmed")
        assert doc["sources"]
