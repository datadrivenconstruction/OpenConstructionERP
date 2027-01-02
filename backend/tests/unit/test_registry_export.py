"""The exported registries are exactly what the code ships, and a difference is told."""

from __future__ import annotations

import asyncio
import inspect
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.core import registry_export
from app.core.currency_registry import CURRENCIES


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("registries")
    registry_export.write(target)
    return target


def test_the_export_is_what_the_code_says(export: Path) -> None:
    assert registry_export.differences(export) == []
    groups = json.loads((export / "index.json").read_text(encoding="utf-8"))["groups"]
    assert {group: about["digest"] for group, about in groups.items()} == registry_export.digests()
    assert {"locales", "tables", "core/country_data", "modules/project_governance"} <= groups.keys()
    # The front server searches them by their bytes.
    assert all(about["files"] == sorted(about["files"], key=str.encode) for about in groups.values())


def test_rust_writes_amounts_into_messages_as_python_does(export: Path) -> None:
    from app.core.currency_registry import sentence_amount

    example = Path(__file__).parents[3] / "rust/crates/oe-core/src/sentence_amounts.json"
    sample = json.loads(example.read_text(encoding="utf-8"))
    assert sample["styles"] == json.loads((export / "tables/number_styles.json").read_text(encoding="utf-8"))
    assert sample["currencies"].items() <= CURRENCIES.items()
    assert sample["said"] == {
        language: [
            sentence_amount(Decimal(value), currency, decimals, locale=language)
            for value, currency, decimals in sample["asked"]
        ]
        for language in sample["styles"]
    }


def test_every_file_is_json_and_listed(export: Path) -> None:
    groups = json.loads((export / "index.json").read_text(encoding="utf-8"))["groups"]
    listed = {name for about in groups.values() for name in about["files"]}
    assert {path.relative_to(export).as_posix() for path in export.rglob("*.json")} == {*listed, "index.json"}
    for name in listed:
        json.loads((export / name).read_text(encoding="utf-8"))


def test_tables_say_what_python_says(export: Path) -> None:
    from app.core.classification_registry import normalise_region
    from app.core.payment_taxes.tables import rows_for
    from app.core.regional_format import number_style
    from app.core.regional_packs import resolve_progress_billing
    from app.core.tax import get_vat_rate
    from app.core.vat_regimes import regimes_for
    from app.modules.bi_dashboards.kpis import KPI_FORMULAS
    from app.modules.bi_dashboards.templates import TEMPLATES
    from app.modules.condition.scales import builtin_scales
    from app.modules.contracts.hakedis_layout import DEFAULT_LAYOUTS
    from app.modules.guarantees.defaults import defaults_for
    from app.modules.hse_frame.catalogue import shipped_catalogues
    from app.modules.project_governance.catalogue_kinds import phase_capabilities
    from app.modules.schedule.service import WORK_CALENDARS

    def table(name: str) -> Any:
        return json.loads((export / f"tables/{name}.json").read_text(encoding="utf-8"))

    assert table("currencies") == CURRENCIES
    # Rust answers for a country that is not in the table with the entry without one.
    defaults = table("guarantee_defaults")
    assert defaults["DE"] == defaults_for("de")
    assert defaults[""] | {"country": "ZZ"} == defaults_for("ZZ")
    assert [scale["key"] for scale in table("condition_scales")] == [scale["key"] for scale in builtin_scales()]
    assert {"DE", "PR"} <= defaults.keys()
    assert [kind["code"] for kind in table("local_charge_kinds")["PR"]][0] == "arbitrio_construccion"
    proposed = resolve_progress_billing(country_code="US")["sub_payment_requirements"]["document_presets"]
    assert table("subcontract_documents")["by_country"]["US"] == proposed
    assert table("vat_rates")["ZA"]["standard"] == str(get_vat_rate("ZA"))
    egypt = table("vat_regimes")["countries"]["EG"]
    assert {regime["code"] for regime in egypt} == {regime.code for regime in regimes_for("EG")}
    assert {regime["tax_code"] for regime in egypt} == {"VAT_CONSTR"}
    assert table("hse_frame_catalogues").keys() == shipped_catalogues().keys()
    assert {body["body"]["id"] for body in table("site_logistics_catalogues").values()} >= {"neutral"}
    rows = table("payment_tax_rows")["TR"]
    assert [row["code"] for row in rows] == [row.code for row in rows_for("TR")]
    assert {row["rate_pct"] for row in rows} == {
        None if row.rate_pct is None else str(row.rate_pct) for row in rows_for("TR")
    }
    formats = table("country_formats")
    for country, currency in (("TR", "TRY"), ("IN", "INR"), ("CH", "CHF"), ("ZZ", "PLN"), ("ZZ", "USD")):
        style = formats["countries"].get(country, {}).get("style")
        style = style or formats["currencies"].get(currency, formats["default"])
        known = number_style(country, currency)
        assert (style["group"], style["decimal"], style["pairs"]) == (known.group, known.decimal, known.indian_grouping)
    certificate = table("progress_certificate")
    assert [line["key"] for line in certificate["layouts"]["TR"]] == [line.key for line in DEFAULT_LAYOUTS["TR"]]
    assert certificate["labels"]["tr"].keys() == certificate["labels"]["en"].keys()
    rules = table("validation_rules")["temporary_works"]
    assert [rule["rule_id"] for rule in rules][:2] == [
        "temporary_works.independent_check",
        "temporary_works.coordinator_assigned",
    ]
    assert {rule["suggestion"] for rule in rules} == {"temporary_works.suggestion"}
    assert set(KPI_FORMULAS) <= set(table("kpi_codes"))
    templates = table("dashboard_templates")
    assert templates.keys() == TEMPLATES.keys()
    assert templates["site_control"]["widgets"][0]["config_json"]["project_id"] == str(UUID(int=0))
    assert table("phase_capabilities") == sorted(phase_capabilities())
    assert [rule["rule_id"] for rule in table("validation_rules")["workforce"]] == [
        "workforce.activity_labour_without_trade"
    ]
    days = table("working_days")
    assert days["weeks"]["DE"] == [0, 1, 2, 3, 4]
    assert "0501" in days["holidays"]["DE"][2026 - days["from"]]
    assert table("abort_parameter_fields").keys() == {item["id"] for item in table("catalogues/abort_basis")["items"]}
    weeks = table("project_weeks")
    assert weeks["weeks"]["GULF"] == sorted(WORK_CALENDARS["GULF"]["work_days"])
    assert weeks["weeks"].keys() >= {*weeks["heads"].values(), *(week for _, week in weeks["labels"]), "DEFAULT"}
    assert all(weeks["countries"][region] == normalise_region(region) for region in weeks["countries"])


def test_answers_do_not_depend_on_the_caller() -> None:
    allowed = {"_perm", "_permission", "_user", "_user_id", "_current_user_id", "user_id"}
    for module in registry_export.ANSWERS:
        for name, route in registry_export.answer_routes(module).items():
            assert "GET" in route.methods
            assert not route.dependant.query_params
            assert not route.dependant.path_params
            assert set(inspect.signature(route.endpoint).parameters) <= allowed, f"{module}.{name}"


def test_an_answer_that_waits_is_refused() -> None:
    async def waits() -> None:
        await asyncio.sleep(0)

    with pytest.raises(ValueError, match="waits for something"):
        registry_export._answer(SimpleNamespace(endpoint=waits, path="/waits", response_model=None))


def test_catalogues_say_what_the_store_says(export: Path) -> None:
    from app.modules.permits.catalogue import shipped_catalogues
    from app.modules.project_governance.catalogue import default_catalogue_id_for_country
    from app.modules.project_governance.catalogue_store import default_catalogue_pin

    def table(name: str) -> dict:
        return json.loads((export / f"tables/catalogues/{name}.json").read_text(encoding="utf-8"))

    phases = table("phase_model")["defaults"]
    for country in ("DE", "GB", "US", "FR", "ZZ"):
        assert phases.get(country, phases[""]) == default_catalogue_id_for_country(country)
        pin = default_catalogue_pin("staffing_model", country)
        assert table("staffing_model")["defaults"].get(country) == (pin.catalogue_id if pin else None)
    assert [item["id"] for item in table("permit_type")["items"]] == list(shipped_catalogues())
    assert table("permit_type/de") == shipped_catalogues()["de"].model_dump(mode="json")


def test_a_changed_table_or_file_is_found(export: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setitem(registry_export.TABLES, "currencies", dict)
        assert registry_export.differences(export) == ["tables"]
    file = export / "locales" / "de.json"
    before = file.read_bytes()
    file.write_bytes(b"{}")
    assert registry_export.differences(export) == ["locales"]
    file.write_bytes(before)
    assert registry_export.differences(export) == []


def test_an_empty_directory_has_nothing(tmp_path: Path) -> None:
    assert registry_export.differences(tmp_path) == sorted(registry_export.digests())
