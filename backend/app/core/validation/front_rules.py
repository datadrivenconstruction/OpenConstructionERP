# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The rule sets the Rust front server can run itself, and whether they are what this server runs.

The checks of a set in ``SETS`` are written a second time in the Rust module of the same name. All
else about its rules is exported from here: order, id, name, severity and where the texts are.
A country pack or a module can add a rule to a set at run time, or put its own in place of one.
``as_shipped`` then leaves the set out, and the front server leaves the writes to this server.
"""

from __future__ import annotations

import importlib
import json
from functools import cache
from pathlib import Path
from typing import Any

from app.core.validation.control_rules import SHARED_KEYS, ControlRule
from app.core.validation.engine import ValidationRule, rule_registry

#: Rule set, the module with its rules, and the name of the rule classes in the order of registration.
SETS: dict[str, tuple[str, str] | list[tuple[str, str]]] = {
    "accommodation": ("app.modules.accommodation.validators", "ACCOMMODATION_RULES"),
    "ai_agent_drafts": ("app.modules.ai_agents.validators", "AI_AGENT_DRAFTS_RULES"),
    "allowances": ("app.modules.allowances.validators", "ALLOWANCES_RULES"),
    "bundle": ("app.modules.central_purchasing.validators", "RULES"),
    "bid_day": ("app.modules.bid_day.validators", "RULES"),
    "commercial_control": ("app.core.validation.rules.commercial_control", "COMMERCIAL_CONTROL_RULE_CLASSES"),
    "payment_plan": ("app.modules.contracts.validators", "PAYMENT_PLAN_RULES"),
    "land_parcels": [
        ("app.modules.land_parcels.validators", "PARCEL_RULES"),
        ("app.modules.land_parcels.calc_validators", "CORNER_RULES"),
    ],
    "land_parcels_calc": [
        ("app.modules.land_parcels.calc_validators", "CALC_RULES"),
        ("app.modules.land_parcels.calc_validators", "CORNER_RULES"),
    ],
    "changeorders": ("app.modules.changeorders.validators", "CHANGEORDERS_RULES"),
    "capital_plan": ("app.modules.capital_plan.validators", "CAPITAL_PLAN_RULES"),
    "condition": ("app.modules.condition.validators", "_RULES"),
    "contracts.sov_breakdown": ("app.modules.contracts.sov_breakdown_rules", "SOV_BREAKDOWN_RULES"),
    "commissioning": ("app.modules.commissioning.validators", "COMMISSIONING_RULES"),
    "correspondence": ("app.modules.correspondence.validators", "CORRESPONDENCE_RULES"),
    "cost_recovery": ("app.modules.cost_recovery.validators", "COST_RECOVERY_RULES"),
    "credentials": ("app.modules.credentials.validators", "CREDENTIALS_RULES"),
    "framework_agreement": ("app.modules.framework_agreements.validators", "RULES"),
    "document_tables": ("app.modules.document_tables.validators", "DOCUMENT_TABLES_RULES"),
    "fieldreports": ("app.modules.fieldreports.validators", "FIELDREPORTS_RULES"),
    "issue_anchors": ("app.modules.issue_anchors.validators", "ISSUE_ANCHOR_RULES"),
    "norm_expansion": ("app.modules.norm_expansion.validators", "NORM_EXPANSION_RULES"),
    "moc": ("app.modules.moc.validators", "MOC_RULES"),
    "openings": ("app.modules.openings.validators", "OPENINGS_RULES"),
    "ncr": ("app.modules.ncr.validators", "NCR_RULES"),
    "inspections": ("app.modules.inspections.validators", "INSPECTIONS_RULES"),
    "invoice_posting": ("app.modules.finance.commitment_rules", "POSTING_RULE_CLASSES"),
    "payroll_period": ("app.modules.payroll.validators", "PAYROLL_RULES"),
    "price_index": ("app.modules.price_index.validators", "PRICE_INDEX_RULES"),
    "stockpiles": ("app.modules.stockpiles.validators", "STOCKPILE_RULES"),
    "mine_survey": ("app.modules.mine_survey.validators", "MINE_RULES"),
    "mine_blast": ("app.modules.mine_survey.validators", "BLAST_RULES"),
    "surfaces_volumes": ("app.modules.surfaces_volumes.validators", "VOLUME_RULES"),
    "submittal": ("app.modules.submittals.rules", "SUBMITTAL_RULES"),
    "assemblies": ("app.modules.assemblies.validators", "ASSEMBLIES_RULES"),
    "cost_match": ("app.modules.cost_match.validators", "_COST_MATCH_RULES"),
    "formwork": ("app.modules.formwork.validators", "_FORMWORK_RULES"),
    "cost_benchmarks": ("app.modules.cost_benchmarks.validators", "_RULES"),
    "funding": ("app.modules.funding.validators", "FUNDING_RULES"),
    "fx": ("app.modules.fx.validators", "_FX_RULES"),
    "norms_registry": ("app.core.validation.rules.norms_registry", "NORMS_REGISTRY_RULES"),
    "project_catalogue": ("app.modules.project_catalogue.validators", "PROJECT_CATALOGUE_RULES"),
    "procurement": ("app.core.validation.rules", "PROCUREMENT_RULES"),
    "procurement_requisition": ("app.core.validation.rules", "PROCUREMENT_REQUISITION_RULES"),
    "tasks": ("app.modules.tasks.validators", "TASKS_RULES"),
    "temporary_works": ("app.modules.temporary_works.validators", "TEMPORARY_WORKS_RULES"),
    "transmittals": ("app.modules.transmittals.validators", "TRANSMITTALS_RULES"),
    "schedule_delay": ("app.modules.schedule_advanced.validators", "DELAY_RULES"),
    "haul_tickets": ("app.modules.haul_tickets.validators", "TICKET_RULE_CLASSES"),
    "leasing": ("app.modules.leasing.validators", "RULE_CLASSES"),
    "lessons_learned": ("app.modules.lessons_learned.validators", "RULE_CLASSES"),
    "measurement_book": ("app.modules.measurement_book.validators", "RULE_CLASSES"),
    "service_charges": ("app.modules.service_charges.validators", "RULE_CLASSES"),
    "setting_out_road": ("app.modules.setting_out.road_validators", "ROAD_RULES"),
    "stakeholders": ("app.modules.stakeholders.validators", "STAKEHOLDER_RULES"),
    "cutting": ("app.modules.cutting.validators", "RULES"),
    "bid_no_bid": ("app.modules.bid_no_bid.validators", "RULE_CLASSES"),
    "bar_bending_schedule": ("app.modules.rebar_schedule.bbs_validators", "RULE_CLASSES"),
    "geo_hub_survey": ("app.modules.geo_hub.validators", "SURVEY_RULES"),
    "risk": ("app.modules.risk.validators", "RISK_RULES"),
    "rebar_member": ("app.modules.rebar_schedule.member_validators", "RULE_CLASSES"),
    "guarantees": ("app.modules.guarantees.validators", "RULE_CLASSES"),
    "haul_invoice": ("app.modules.haul_tickets.validators", "INVOICE_RULE_CLASSES"),
    "punchlist": ("app.modules.punchlist.validators", "PUNCHLIST_RULES"),
    "solicitations": ("app.modules.solicitations.validators", "RULE_CLASSES"),
    "field_time": [
        ("app.core.validation.rules", "FIELD_TIME_RULES"),
        ("app.core.validation.rules.field_clock", "FIELD_CLOCK_RULE_CLASSES"),
    ],
    "bid_outcome": ("app.core.validation.rules", "BID_OUTCOME_RULES"),
    "subcontract": ("app.core.validation.rules", "SUBCONTRACT_RULES"),
    "subcontract_change": ("app.core.validation.rules", "SUBCONTRACT_CHANGE_RULES"),
    "subcontract_pay_app": ("app.core.validation.rules", "SUBCONTRACT_PAY_APP_RULES"),
    "subcontractor_insurance": ("app.modules.subcontractors.insurance_rules", "INSURANCE_RULES"),
    "bidder_search": ("app.core.validation.rules.subcontract_terms", "BIDDER_SEARCH_RULE_CLASSES"),
    "workforce": ("app.core.validation.rules.field_productivity", "WORKFORCE_RULES"),
    # A list is a set that several files register into, in the order they do.
    # Modules load before the built-in rules.
    "subcontract_terms": [
        ("app.modules.dach_pack.subcontract_rules", "GERMAN_SUBCONTRACT_RULES"),
        ("app.core.validation.rules.subcontract_terms", "SUBCONTRACT_TERMS_RULE_CLASSES"),
    ],
    "pay_application": [
        ("app.modules.contracts.vat_regime_rules", "CLAIM_VAT_RULE_CLASSES"),
        ("app.modules.contracts.validators", "PAY_APPLICATION_RULES"),
        ("app.modules.subcontractors.claim_rules", "SUB_ROLLUP_RULES"),
    ],
}


@cache
def shipped(rule_set: str) -> tuple[ValidationRule, ...]:
    """The rules of a set as the code has them, without a look at the registry."""
    sources = SETS[rule_set]
    if isinstance(sources, tuple):
        sources = [sources]
    rules = (rule for module, name in sources for rule in getattr(importlib.import_module(module), name))
    return tuple(rule() if isinstance(rule, type) else rule for rule in rules)


@cache
def _texts() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "messages" / "en.json").read_text(encoding="utf-8"))


def _own_keys(rule: Any) -> set[str]:
    """The keys with a text in the section of the rule. Empty where every key has."""
    if isinstance(rule, ControlRule):
        return set(_texts()[rule.message_section]) - SHARED_KEYS
    return set(getattr(rule, "own_message_keys", ()))


def _about(rule: Any) -> dict[str, Any]:
    # A rule that is no ``MoneyRule`` has its words in the code, and the front server writes them itself.
    return {
        "rule_id": rule.rule_id,
        "name": rule.name,
        "severity": rule.severity.value,
        "enabled": rule.enabled,
        # A rule that is no ``MoneyRule`` has its words in the code or the catalogue of this server.
        "messages": getattr(rule, "message_section", None),
        "own_messages": sorted(_own_keys(rule)),
        "suggestion": getattr(rule, "suggestion_key", None),
        "category": rule.category.value,
    }


def exported() -> dict[str, list[dict[str, Any]]]:
    """What the front server has to know about the rules of every set, in their order."""
    return {rule_set: [_about(rule) for rule in shipped(rule_set)] for rule_set in SETS}


def as_shipped() -> list[str]:
    """The sets that are registered in this process exactly as the code ships them."""

    def same(running: ValidationRule, ours: ValidationRule) -> bool:
        return type(running) is type(ours) and vars(running) == vars(ours)

    found = []
    for rule_set in SETS:
        running = rule_registry.get_rules_for_sets([rule_set])
        # A module that is switched off has no rules here, and is not imported for them.
        if running and len(running) == len(shipped(rule_set)) and all(map(same, running, shipped(rule_set))):
            found.append(rule_set)
    return found
