# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The data this server ships in its code, as files for the Rust front server.

    python -m app.core.registry_export DIR           # write them, part of a build
    python -m app.core.registry_export DIR --check   # fail when DIR is not what the code says

Exported are the JSON files below ``app/core`` and ``app/modules``, the locale files, and tables that
are Python code (``TABLES``), and whole answers of routes that read nothing but the code (``ANSWERS``).
A group is what one digest covers: ``locales``, ``tables`` or the first two parts of a path, such as
``modules/contracts``. The running server states its digests in the
permission export. The front server uses a group only when both digests are equal.

What depends on the installation, such as the active pack, is no registry and does not belong here.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import inspect
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import asdict
from itertools import groupby
from pathlib import Path
from typing import Any

FORMAT = 1
INDEX = "index.json"
APP = Path(__file__).resolve().parents[1]
#: The years whose holidays the front server knows. It leaves every other one to this server.
HOLIDAY_YEARS = range(2015, 2047)


def _country_formats() -> dict[str, Any]:
    """How a printed document writes numbers and dates: by country, else by currency, else ``default``."""
    from app.core import regional_format as regional
    from app.core.currency_registry import CURRENCIES
    from app.core.i18n_data import COUNTRY_DEFAULTS

    def style(found: regional.NumberStyle | None) -> dict[str, Any] | None:
        return found and {"group": found.group, "decimal": found.decimal, "pairs": found.indian_grouping}

    special = {"CHF", "INR"} | regional._SPACED_CURRENCIES | regional._COMMA_DECIMAL_CURRENCIES
    default = regional.style_for_currency("")
    return {
        "countries": {
            country: {
                "style": style(regional.style_for_country(country)),
                "date": regional.date_format_for_country(country),
                "digits": regional.digit_system_for_country(country),
            }
            for country in sorted(COUNTRY_DEFAULTS)
        },
        "currencies": {
            code: style(regional.style_for_currency(code))
            for code in sorted(special.union(CURRENCIES))
            if regional.style_for_currency(code) != default
        },
        "default": style(default),
        "date": regional.DEFAULT_DATE_FORMAT,
    }


def _currencies() -> dict[str, Any]:
    from app.core.currency_registry import CURRENCIES

    return CURRENCIES


def _agent_catalogue() -> list[dict[str, Any]]:
    """The agents a project can switch on, with the one another core module adds."""
    from app.modules.ai_agents.catalogue import CATALOGUE
    from app.modules.project_skills.document_controller import SPEC

    return [spec.to_dict() for spec in (CATALOGUE | {SPEC.name: SPEC}).values()]


def _certificate_types() -> list[dict[str, Any]]:
    from app.modules.procurement.certificates import certificate_types
    from app.modules.procurement.schemas import CertificateTypeResponse

    return [CertificateTypeResponse(**kind.as_dict()).model_dump(mode="json") for kind in certificate_types()]


def _contract_templates() -> list[dict[str, Any]]:
    """The built-in clause templates in their order, with the clauses as pairs of number and title."""
    from app.modules.contracts.service import get_contract_template, list_contract_templates

    return [
        {
            **{name: found[name] for name in ("code", "name", "family", "retention_release_event")},
            "clauses": [list(clause) for clause in get_contract_template(found["code"])["key_clauses"].items()],
        }
        for found in list_contract_templates()
    ]


def _crm_sample_words() -> dict[str, Any]:
    """What the demo seed composes the texts of its customers, deals and calls from."""
    from app.modules.crm import seed

    return {
        "industries": list(seed._INDUSTRIES),
        "roles": list(seed._SIZE_ROLE.values()),
        "countries": list(seed._COUNTRIES),
        "scopes": list(seed._OPP_SCOPES),
        "subjects": seed._ACTIVITY_SUBJECTS,
    }


def _dashboard_templates() -> dict[str, Any]:
    """Every prebuilt dashboard with its widgets laid out. An id of zeros stands for the project."""
    from uuid import UUID

    from app.modules.bi_dashboards.templates import TEMPLATES, resolve_widgets

    return {
        code: {"name": kind.name, "description": kind.description, "widgets": resolve_widgets(kind, UUID(int=0))}
        for code, kind in TEMPLATES.items()
    }


def _engineering_brief_words() -> dict[str, list[str]]:
    from app.modules.engineering_brief.service import catalogue_words

    return catalogue_words()


def _kpi_codes() -> list[str]:
    """The code of every KPI formula. They are read, not imported, which would register them."""
    named = re.compile(r'^@register_kpi\(\s*"(\w+)"', re.MULTILINE)
    files = (APP / "modules").glob("*/kpis*.py")
    return sorted({code for path in files for code in named.findall(path.read_text(encoding="utf-8"))})


def _lps_transitions() -> dict[str, dict[str, list[str]]]:
    from app.modules.schedule_advanced import service

    machines = {
        "phase": service._PHASE_TRANSITIONS,
        "look_ahead": service._LOOK_AHEAD_TRANSITIONS,
        "constraint": service._CONSTRAINT_TRANSITIONS,
        "commitment": service._COMMITMENT_TRANSITIONS,
        "weekly": service._WEEKLY_TRANSITIONS,
        "baseline": service._BASELINE_TRANSITIONS,
    }
    return {name: {state: sorted(next_) for state, next_ in moves.items()} for name, moves in machines.items()}


def _project_weeks() -> dict[str, Any]:
    """How the schedule finds the working week and the holiday country of a project from its region."""
    from app.core import calendar
    from app.core import classification_registry as regions
    from app.modules.schedule import service

    countries = {country: country for country in regions.COUNTRY_TO_STANDARD}
    own = calendar._canonical_holiday_country
    return {
        "weeks": {name: sorted(week["work_days"]) for name, week in service.WORK_CALENDARS.items()},
        # The first that fits answers.
        "labels": sorted(service._CALENDAR_BY_LABEL.items(), key=lambda label: len(label[0]), reverse=True),
        "heads": service._CALENDAR_BY_PICKER_REGION | service._CALENDAR_BY_LEGACY_HEAD | service._CALENDAR_BY_COUNTRY,
        "countries": countries | regions.REGION_ALIAS_TO_COUNTRY | dict(regions._catalogue_region_to_country()),
        "groups": sorted(regions.MACRO_REGION_TOKENS),
        # Codes that are answered with the holidays of a neighbour, which a project does not take.
        "borrowed": sorted(
            code for code in calendar._HOLIDAY_FUNCS if not calendar._same_jurisdiction(code, own(code))
        ),
    }


def _procurement_profiles() -> dict[str, Any]:
    from app.modules.procurement_concept.profile_service import exported_profiles

    return exported_profiles()


def _abort_parameter_fields() -> dict[str, Any]:
    """The form fields of every shipped abort basis, by its id."""
    from app.modules.commitment_release.catalogue import ABORT_BASIS_KIND, parameter_fields, register_kinds
    from app.modules.project_governance.catalogue_kinds import get_catalogue_kind

    register_kinds()
    return {basis.id: parameter_fields(basis) for basis in get_catalogue_kind(ABORT_BASIS_KIND).shipped()}


def _condition_scales() -> list[dict[str, Any]]:
    from app.modules.condition.scales import builtin_scales
    from app.modules.condition.schemas import ScaleResponse

    return [ScaleResponse(**scale).model_dump(mode="json") for scale in builtin_scales()]


def _pack_countries() -> list[str]:
    """Every country a regional pack speaks for."""
    from app.core.regional_packs import pack_configs

    named = (str(code).strip().upper() for config in pack_configs() for code in config.get("countries") or ())
    return sorted(filter(None, set(named)))


def _guarantee_defaults() -> dict[str, Any]:
    """By country, under ``""`` those of a country no pack speaks for."""
    from app.modules.guarantees.defaults import defaults_for

    return {"": defaults_for()} | {country: defaults_for(country) for country in _pack_countries()}


def _hse_frame_catalogues() -> dict[str, Any]:
    """Every shipped catalogue as a project that pins it reads it."""
    from app.modules.hse_frame.catalogue import resolved_shipped, shipped_catalogues
    from app.modules.hse_frame.links import known_kinds
    from app.modules.hse_frame.vocab import ITEM_STATUSES

    offered = {"link_kinds": list(known_kinds()), "item_statuses": list(ITEM_STATUSES)}
    return {name: resolved_shipped(name).model_dump(mode="json") | offered for name in shipped_catalogues()}


def _local_charge_kinds() -> dict[str, Any]:
    """The charges the packs of a country name. Of two with one code the later one counts."""
    from app.core.regional_packs import packs_for_country

    kinds: dict[str, Any] = {}
    for country in _pack_countries():
        named = [kind for pack in packs_for_country(country) for kind in pack.get("local_charge_kinds") or ()]
        found = {k["code"]: {"code": k["code"], "name": k["name"], "base": k.get("default_base")} for k in named}
        if found:
            kinds[country] = list(found.values())
    return kinds


def _number_styles() -> dict[str, Any]:
    """How every interface language writes a number."""
    from app.core.i18n import SUPPORTED_LOCALES
    from app.core.regional_format import number_style_for_language

    return {language: asdict(number_style_for_language(language)) for language in SUPPORTED_LOCALES}


def _payment_forms() -> list[dict[str, Any]]:
    """The payment-application forms. ``names`` is null where the project gate is one no table can say."""
    from app.modules.contracts.pay_application_forms import forms
    from app.modules.us_pack.billing_forms import _AIA_COUNTRY_ALIASES, AIA_COUNTRY_CODES, is_aia_eligible

    return [
        {
            "slug": form.slug,
            "title": form.title,
            "module": form.module,
            "language": form.language,
            "xlsx": form.render_xlsx is not None,
            "markets": sorted(AIA_COUNTRY_CODES),
            "names": _AIA_COUNTRY_ALIASES if form.is_eligible is is_aia_eligible else None,
        }
        for form in forms()
    ]


def _payment_regimes() -> list[dict[str, Any]]:
    """The statutory payment regimes as they are stored, amounts and days as texts."""
    from app.modules.payment_clock.data import PAYMENT_REGIMES

    return [json.loads(json.dumps(regime, default=str)) for regime in PAYMENT_REGIMES]


def _phase_capabilities() -> list[str]:
    from app.modules.project_governance.catalogue_kinds import phase_capabilities

    return sorted(phase_capabilities())


def _site_logistics_catalogues() -> dict[str, Any]:
    """Every shipped catalogue as a project that pins it reads it, without the pin."""
    from app.modules.site_logistics.catalogue import resolved_shipped, shipped_catalogues

    merged = {name: resolved_shipped(name) for name in shipped_catalogues()}
    return {
        name: {
            "body": catalogue.model_dump(mode="json"),
            "resolved_thresholds": catalogue.resolved_thresholds().model_dump(mode="json"),
        }
        for name, catalogue in merged.items()
    }


def _subcontract_documents() -> dict[str, Any]:
    """What a subcontract needs on file until a company says otherwise, and what the packs propose.

    ``by_region`` is read for a project without a country only.
    """
    from app.core.regional_packs import pack_configs, resolve_progress_billing
    from app.modules.subcontractors.schemas import RequiredDocument
    from app.modules.subcontractors.validators import DEFAULT_REQUIRED_DOCUMENTS, DOCUMENT_ROLES

    def presets(**project: str) -> list[dict[str, Any]]:
        block = (resolve_progress_billing(**project) or {}).get("sub_payment_requirements")
        found = block.get("document_presets") if isinstance(block, dict) else None
        return [preset for preset in found if isinstance(preset, dict)] if isinstance(found, list) else []

    regions = sorted({str(config.get("region_code") or "").strip().upper() for config in pack_configs()})
    by_country = {country: presets(country_code=country) for country in _pack_countries()}
    by_region = {region: presets(region=region) for region in regions}
    return {
        "required": [RequiredDocument(**document).model_dump(mode="json") for document in DEFAULT_REQUIRED_DOCUMENTS],
        "roles": list(DOCUMENT_ROLES),
        "by_country": {country: found for country, found in by_country.items() if found},
        "by_region": {region: found for region, found in by_region.items() if found},
    }


def _submission_profiles() -> list[dict[str, str]]:
    """What tells a built-in profile of an authority submission from the others."""
    from app.modules.authority_submission.profiles import BUILTIN_PROFILES

    return [{"name": profile["name"], "format_key": profile["format_key"]} for profile in BUILTIN_PROFILES]


def _vat_regimes() -> dict[str, Any]:
    """The VAT regimes of every country that ships some, in the order a project is offered them."""
    from app.core.vat_regimes import countries_with_regimes, regimes_for
    from app.modules.contracts.country_defaults import COUNTRY_ALIASES

    def entry(regime: Any) -> dict[str, Any]:
        rules = regime.eligibility

        def day(value: Any) -> str | None:
            return value.isoformat() if value else None

        return {
            **{
                name: getattr(regime, name)
                for name in ("code", "activity", "tax_code", "input_credit", "is_default", "review_status")
            },
            "legal_reference": regime.legal_reference,
            "source_url": regime.source_url,
            "labels": dict(regime.labels),
            "conditions": dict(regime.conditions),
            "base_fraction": str(regime.base_fraction),
            "effective_from": day(regime.effective_from),
            "effective_to": day(regime.effective_to),
            "contract_signed_before": day(rules.contract_signed_before) if rules else None,
            "required_evidence": list(rules.required_evidence) if rules else [],
            "subcontract_evidence": list(rules.subcontract_evidence) if rules else [],
            "evidence_dated_before": day(rules.evidence_dated_before) if rules else None,
            "scope_increase_ends_regime": bool(rules and rules.scope_increase_ends_regime),
        }

    return {
        "aliases": COUNTRY_ALIASES,
        "countries": {
            country: [
                entry(regime)
                for regime in sorted(regimes_for(country), key=lambda r: (r.activity, not r.is_default, r.code))
                if regime.country_code.strip().upper() == country
            ]
            for country in countries_with_regimes()
        },
    }


def _vat_rates() -> dict[str, dict[str, str]]:
    """The rates of every country by kind, as text."""
    from app.core import tax

    rates: dict[str, dict[str, str]] = {}
    for country in tax.list_covered_countries():
        for kind in ("standard", "reduced", "zero"):
            with contextlib.suppress(tax.VATNotApplicable):
                rates.setdefault(country, {})[kind] = str(tax.get_vat_rate(country, kind))
    return rates


def _working_days() -> dict[str, Any]:
    """The working week of every country, Monday as 0, and its holidays as ``MMDD`` by year.

    A subdivision without holidays of its own has those of its country. ``null`` is a year that could
    not be computed.
    """
    from app.core import calendar
    from app.core.seeded_holidays import SEEDED_HOLIDAY_COUNTS

    def holidays(code: str, year: int) -> list[str] | None:
        known = (code, year) in calendar._holiday_cache
        try:
            dates = calendar.resolve_holidays(code, year)["dates"]
        except calendar.HolidayCalculationError:
            return None
        if not known:
            # The running server would keep every year of every country.
            calendar._holiday_cache.pop((code, year), None)
        return sorted(f"{day.month:02}{day.day:02}" for day in dates)

    seeded = {country for country, _ in SEEDED_HOLIDAY_COUNTS}
    codes = sorted(calendar._HOLIDAY_FUNCS.keys() | calendar._SUBDIVISION_HOLIDAY_FUNCS.keys() | seeded)
    return {
        "from": HOLIDAY_YEARS.start,
        "weeks": {country: sorted(days) for country, days in calendar._WORKING_WEEK.items()},
        "holidays": {code: [holidays(code, year) for year in HOLIDAY_YEARS] for code in codes},
    }


def _payment_tax_rows() -> dict[str, list[dict[str, Any]]]:
    """The rate rows of every country that ships them, in the order of the table."""
    from app.core.payment_taxes.tables import RateRow, countries_with_rows, rows_for

    def entry(row: RateRow) -> dict[str, Any]:
        days = {name: getattr(row, name) for name in ("effective_from", "effective_to")}
        amounts = ("rate_pct", "threshold_amount", "cap_amount", "work_value_threshold")
        return {
            "country_code": row.country_code.strip().upper(),
            **{
                name: getattr(row, name)
                for name in (
                    "kind",
                    "code",
                    "base",
                    "numerator",
                    "denominator",
                    "threshold_currency",
                    "threshold_scope",
                    "threshold_measure",
                    "threshold_applies",
                    "legal_reference",
                    "source_url",
                    "read_date",
                    "review_status",
                    "buyer_scope",
                )
            },
            "labels": dict(row.labels),
            "conditions": dict(row.conditions),
            "payee_exemption_codes": list(row.payee_exemption_codes),
            **{name: None if (amount := getattr(row, name)) is None else str(amount) for name in amounts},
            **{name: day and day.isoformat() for name, day in days.items()},
        }

    return {country: [entry(row) for row in rows_for(country)] for country in countries_with_rows()}


def _progress_certificate() -> dict[str, Any]:
    """The lines, columns and printed words of a progress payment certificate."""
    from app.modules.contracts import hakedis_layout as layout

    return {
        "layouts": {country: [asdict(line) for line in lines] for country, lines in layout.DEFAULT_LAYOUTS.items()},
        "presets": {name: [asdict(line) for line in lines] for name, lines in layout.LAYOUT_PRESETS.items()},
        "signature_roles": layout.DEFAULT_SIGNATURE_ROLES,
        "columns": {
            flavour: [asdict(column) for column in columns] for flavour, columns in layout.WORKS_COLUMNS.items()
        },
        "default_columns": layout.WORKS_DEFAULT_COLUMNS,
        "labels": layout.HAKEDIS_LABELS,
        "locales": layout.LOCALES,
    }


def _validation_rules() -> dict[str, Any]:
    from app.core.validation.front_rules import exported

    return exported()


#: Name of the file and what makes its content.
TABLES: dict[str, Callable[[], Any]] = {
    "abort_parameter_fields": _abort_parameter_fields,
    "agent_catalogue": _agent_catalogue,
    "certificate_types": _certificate_types,
    "condition_scales": _condition_scales,
    "contract_templates": _contract_templates,
    "country_formats": _country_formats,
    "crm_sample_words": _crm_sample_words,
    "currencies": _currencies,
    "dashboard_templates": _dashboard_templates,
    "engineering_brief_words": _engineering_brief_words,
    "guarantee_defaults": _guarantee_defaults,
    "hse_frame_catalogues": _hse_frame_catalogues,
    "kpi_codes": _kpi_codes,
    "local_charge_kinds": _local_charge_kinds,
    "lps_transitions": _lps_transitions,
    "number_styles": _number_styles,
    "payment_forms": _payment_forms,
    "payment_regimes": _payment_regimes,
    "payment_tax_rows": _payment_tax_rows,
    "phase_capabilities": _phase_capabilities,
    "procurement_profiles": _procurement_profiles,
    "progress_certificate": _progress_certificate,
    "project_weeks": _project_weeks,
    "site_logistics_catalogues": _site_logistics_catalogues,
    "subcontract_documents": _subcontract_documents,
    "submission_profiles": _submission_profiles,
    "validation_rules": _validation_rules,
    "vat_rates": _vat_rates,
    "vat_regimes": _vat_regimes,
    "working_days": _working_days,
}


#: The ``GET`` handlers of a module whose answer is the same for every caller, language, setting and
#: moment. They are called without a value for the caller, and may not wait for anything.
ANSWERS: dict[str, tuple[str, ...]] = {
    "ai": ("list_ai_providers",),
    "ai_agents": ("list_event_triggers_endpoint",),
    "ai_estimator": ("get_meta", "list_catalogues", "list_project_types"),
    "bi_dashboards": ("get_dashboard_templates", "get_widget_types", "kpi_spec_catalog", "performance_presets"),
    "boq": ("list_price_analysis_presets",),
    "cde": ("list_functional_roles", "list_suitability_codes"),
    "china_pack": ("get_config", "get_tax"),
    "compliance_ai": ("module_health",),
    "contracts": ("list_compliance_rule_packs", "list_price_adjustment_regimes"),
    "cost_match": ("module_health",),
    "costs": ("list_available_databases",),
    "daily_diary": ("list_productivity_trades",),
    "enterprise_workflows": ("list_entity_types",),
    "field_time": ("list_working_time_regimes",),
    "locations": ("list_presets",),
    "methodology": ("list_templates",),
    "owner_schedule": ("get_profile_schema",),
    "payroll": ("rule_profiles",),
    "project_skills": ("list_presets",),
    "property_dev": ("list_jurisdictions", "list_payment_schedule_templates"),
    "record_publishing": ("list_kinds",),
    "rfi": ("list_request_type_presets",),
    "sa_pack": ("cidb_grades", "get_config", "list_provinces", "pppfa_reference"),
    "supplier_catalogs": ("list_import_presets",),
    "survey_core": ("calc_demo", "demo_field_book"),
    "teams": ("get_roster_vocabulary", "list_entity_types"),
    "users": ("get_onboarding_core_modules", "get_onboarding_presets", "get_onboarding_size_presets"),
    "voice": ("list_targets",),
}


def _answer(route: Any) -> bytes:
    """What the server sends for ``route``."""
    from fastapi.encoders import jsonable_encoder
    from pydantic import TypeAdapter

    asked = inspect.signature(route.endpoint).parameters
    # Only a check that somebody is signed in may look at it.
    found = route.endpoint(**dict.fromkeys(asked, "nobody"))
    if inspect.iscoroutine(found):
        try:
            found.send(None)
        except StopIteration as done:
            found = done.value
        else:
            found.close()
            raise ValueError(f"{route.path} waits for something, so it is no answer from the code")
    if route.response_model is not None:
        shape = TypeAdapter(route.response_model)
        found = shape.dump_python(shape.validate_python(found, from_attributes=True), mode="json", by_alias=True)
    # As starlette.responses.JSONResponse writes it.
    return json.dumps(jsonable_encoder(found), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def answer_routes(module: str) -> dict[str, Any]:
    """The routes of a module that ``ANSWERS`` names, by handler, also those of a nested router.

    A router that is included says nothing about its routes, so every router of the package is asked.
    """
    from fastapi import APIRouter

    importlib.import_module(f"app.modules.{module}.router")
    package = f"app.modules.{module}."
    files = [vars(file) for name, file in sorted(sys.modules.items()) if name.startswith(package) and file]
    routers = {id(value): value for file in files for value in file.values() if isinstance(value, APIRouter)}
    routes = [route for router in routers.values() for route in router.routes if hasattr(route, "response_model")]
    found = {}
    for name in ANSWERS[module]:
        handlers = {id(route.endpoint): route for route in routes if route.endpoint.__name__ == name}
        if len(handlers) != 1:
            raise ValueError(f"{module} has {len(handlers)} handlers called {name}")
        found[name] = next(iter(handlers.values()))
    return found


def _answers() -> Iterator[tuple[str, str, bytes]]:
    for module, names in sorted(ANSWERS.items()):
        routes = answer_routes(module)
        for name in sorted(names):
            yield f"answers/{module}", f"answers/{module}/{name}.json", _answer(routes[name])


def _catalogue_kinds() -> list[Any]:
    """Every catalogue kind the code ships, also of a module that has not started yet."""
    from app.modules.project_governance.catalogue_kinds import catalogue_kinds, get_catalogue_kind

    for path in sorted((APP / "modules").glob("*/catalogue.py")):
        if "register_catalogue_kind(" not in path.read_text(encoding="utf-8"):
            continue
        module = importlib.import_module(f"app.modules.{path.parent.name}.catalogue")
        for name, register in list(vars(module).items()):
            if re.fullmatch(r"register_(\w+_)?kinds?", name) and register.__module__ == module.__name__:
                register()
    kinds = [get_catalogue_kind(name) for name in catalogue_kinds()]
    return [kind for kind in kinds if kind.shipped_dir and kind.shipped_dir.is_relative_to(APP)]


def _catalogues() -> dict[str, Any]:
    """The shipped governance catalogues, checked and completed by the models of their kind.

    ``catalogues/<kind>`` is what a list says about them, ``catalogues/<kind>/<id>`` is one body.
    ``defaults`` names the catalogue a new project of a country starts with, under ``""`` the one of
    every other country, when the active pack says nothing.
    """
    from app.core import regional_packs
    from app.modules.project_governance.catalogue_store import shipped_default_pin, shipped_items

    tables: dict[str, Any] = {}
    for kind in _catalogue_kinds():
        items = shipped_items(kind.kind)
        named = [code for item in items for code in item["jurisdiction_countries"]]
        named += [code for config in regional_packs.pack_configs() for code in config.get("countries") or ()]
        countries = sorted({"", *(str(code).strip().upper() for code in named)})
        pins = {country: shipped_default_pin(kind.kind, country) for country in countries}
        tables[f"catalogues/{kind.kind}"] = {
            "diff_groups": list(kind.diff_groups),
            "items": items,
            "defaults": {country: pin.catalogue_id for country, pin in pins.items() if pin is not None},
        }
        for item in items:
            name = f"catalogues/{kind.kind}/{item['id']}"
            if name in tables:
                raise ValueError(f"two shipped catalogues are called {name}")
            tables[name] = kind.get_shipped(item["id"]).model_dump(mode="json")
    return tables


def _json_files(root: Path) -> Iterator[Path]:
    for folder, _, names in os.walk(root):
        yield from (Path(folder, name) for name in names if name.endswith(".json"))


def content() -> Iterator[tuple[str, str, bytes]]:
    """Group, name and bytes of every exported file, in the order of the names in their group."""
    from app.core.i18n import LOCALES_DIR

    files = [("locales", f"locales/{path.name}", path) for path in LOCALES_DIR.glob("*.json")]
    for area in ("core", "modules"):
        for path in _json_files(APP / area):
            name = path.relative_to(APP).as_posix()
            if name.count("/") > 1:
                files.append(("/".join(name.split("/")[:2]), name, path))
    for group, name, path in sorted(files):
        # A checkout on Windows may have other line ends than the build.
        yield group, name, path.read_bytes().replace(b"\r\n", b"\n")
    tables = {table: make() for table, make in TABLES.items()} | _catalogues()
    named = {f"tables/{table}.json": made for table, made in tables.items()}
    for name in sorted(named):
        yield "tables", name, json.dumps(named[name], ensure_ascii=False).encode()
    yield from _answers()


def _index(files: Iterator[tuple[str, str, bytes]], keep: Callable[[str, bytes], None]) -> dict[str, Any]:
    groups = {}
    for group, members in groupby(files, key=lambda file: file[0]):
        digest, names = hashlib.sha256(), []
        for _, name, data in members:
            digest.update(f"{name}\0{len(data)}\0".encode() + data)
            names.append(name)
            keep(name, data)
        groups[group] = {"digest": digest.hexdigest()[:32], "files": names}
    return {"format": FORMAT, "groups": groups}


def index() -> dict[str, Any]:
    """What the export of this code lists."""
    return _index(content(), lambda _name, _data: None)


def digests() -> dict[str, str]:
    """The digest of every group, as the running server states them."""
    return {group: about["digest"] for group, about in index()["groups"].items()}


def write(target: Path) -> dict[str, Any]:
    """Write the export. The index goes first and comes last: without it nobody reads the files."""

    def keep(name: str, data: bytes) -> None:
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    (target / INDEX).unlink(missing_ok=True)
    for area in ("answers", "core", "locales", "modules", "tables"):
        shutil.rmtree(target / area, ignore_errors=True)
    listed = _index(content(), keep)
    tmp = target / f"{INDEX}.tmp"
    tmp.write_text(json.dumps(listed), encoding="utf-8")
    tmp.replace(target / INDEX)
    return listed


def differences(target: Path) -> list[str]:
    """The groups in which ``target`` is not what the code says, by its index and by its files."""

    def written() -> Iterator[tuple[str, str, bytes]]:
        for group, about in stated.items():
            for name in about["files"]:
                path = target / name
                yield group, name, path.read_bytes() if path.is_file() else b""

    ours = index()["groups"]
    try:
        stated = json.loads((target / INDEX).read_text(encoding="utf-8"))["groups"]
    except (OSError, ValueError, KeyError):
        return sorted(ours)
    theirs = _index(written(), lambda _name, _data: None)["groups"]
    return sorted(group for group in {*ours, *stated} if not ours.get(group) == stated.get(group) == theirs.get(group))


def main() -> int:
    parser = argparse.ArgumentParser(description="Export the data in the code for the Rust front server.")
    parser.add_argument("target", type=Path)
    parser.add_argument("--check", action="store_true", help="change nothing, fail on a difference")
    args = parser.parse_args()
    # The models want an address when they are imported. Nothing here connects to it.
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://nobody@127.0.0.1:1/none")
    if args.check:
        wrong = differences(args.target)
        print(f"not what the code says: {', '.join(wrong)}" if wrong else "as the code says")
        return 1 if wrong else 0
    listed = write(args.target)
    print(f"{sum(len(group['files']) for group in listed['groups'].values())} files in {args.target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
