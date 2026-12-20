# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""money columns: NUMERIC(18, 2) -> NUMERIC(20, 4) so three-decimal currencies store exactly.

KWD, BHD, OMR, JOD, TND, LYD and IQD have three minor units; a two-decimal column
stored 1250.125 KWD as 1250.13. Widening scale 2 -> 4 and precision 18 -> 20 keeps
all sixteen integer digits, so every existing value converts losslessly. Scale 4
matches the NUMERIC(18, 4) the contract and rate columns already use and covers
every ISO 4217 minor unit. Existing two-decimal amounts read back unchanged
(MoneyType trims to the currency's decimals, never under two).

Lock cost: a scale change rewrites the table under ACCESS EXCLUSIVE. All columns of
one table change in one ALTER TABLE, so each table is rewritten once, and the whole
upgrade runs in the migration's single transaction. Inspector-guarded: a table or
column that is missing, or already wider, is skipped.

Revision ID: vmon01_money_scale3
Revises: vres04_levelling_scenario
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vmon01_money_scale3"
down_revision: str | Sequence[str] | None = "vres04_levelling_scenario"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every column declared as a bare ``MoneyType()`` at this revision.
_MONEY_COLUMNS: dict[str, tuple[str, ...]] = {
    "oe_changeorders_item": ("cost_delta",),
    "oe_changeorders_order": (
        "cost_impact",
        "contractor_amount",
        "engineer_amount",
        "approved_amount",
    ),
    "oe_cost_recovery_apportionment": ("share_amount",),
    "oe_cost_recovery_back_charge": (
        "gross_amount",
        "recovered_amount",
    ),
    "oe_costmodel_control_account": ("own_amount",),
    "oe_costmodel_cost_control_settings": ("evidence_threshold_amount",),
    "oe_costmodel_forecast_override": ("amount",),
    "oe_einvoice_clearance_document": ("total_amount",),
    "oe_finance_budget": (
        "original_budget",
        "revised_budget",
        "committed",
        "actual",
        "forecast_final",
    ),
    "oe_finance_captured_invoice": (
        "amount_net",
        "amount_tax",
        "amount_gross",
    ),
    "oe_finance_invoice": (
        "amount_subtotal",
        "tax_amount",
        "retention_amount",
        "amount_total",
    ),
    "oe_finance_invoice_item": ("amount",),
    "oe_finance_ledger": (
        "debit_amount",
        "credit_amount",
    ),
    "oe_finance_payment": (
        "amount",
        "withholding_amount",
    ),
    "oe_finance_payment_run_item": (
        "amount",
        "open_at_proposal",
    ),
    "oe_funding_application": (
        "eligible_cost_base",
        "requested_amount",
        "own_share_amount",
        "approved_amount",
    ),
    "oe_funding_cost_allocation": (
        "amount",
        "eligible_amount",
    ),
    "oe_funding_disbursement": (
        "amount_requested",
        "amount_approved",
        "amount_received",
    ),
    "oe_funding_programme": (
        "min_amount",
        "max_amount",
    ),
    "oe_funding_proof_of_use": (
        "total_eligible_spent",
        "total_funding_used",
        "total_own_share",
    ),
    "oe_moc_entry": ("cost_impact",),
    "oe_moc_impact": ("cost_impact",),
    "oe_payment_release_invoice": (
        "net_deduction",
        "gross_deduction",
        "release_amount",
        "payable_amount",
        "retention_amount",
        "rounding_amount",
        "discount_amount",
    ),
    "oe_payment_release_posting": ("amount",),
    "oe_procurement_req_item": (
        "unit_cost",
        "extended_cost",
    ),
    "oe_rfq_award": ("awarded_amount",),
    "oe_rfq_bid_adjustment": ("amount",),
    "oe_rfq_bid_line": (
        "unit_rate",
        "amount",
    ),
    "oe_subcontractors_levy_catalogue": ("default_fixed_amount",),
    "oe_subcontractors_subcontract_levy": ("fixed_amount",),
    "oe_tax_withholding_deduction": (
        "gross_amount",
        "qualifying_materials",
        "vat_amount",
        "taxable_base",
        "tax_withheld",
    ),
    "oe_tax_withholding_regime": ("threshold_amount",),
    "oe_tax_withholding_reverse_charge": (
        "net_amount",
        "vat_amount",
    ),
    "oe_variations_cost_impact": ("total",),
    "oe_variations_daywork_line": ("total",),
    "oe_variations_daywork_sheet": (
        "subtotal_amount",
        "total_amount",
    ),
    "oe_variations_disruption_claim": (
        "cost_amount",
        "decided_amount",
    ),
    "oe_variations_final_account": (
        "original_contract_value",
        "variations_total",
        "daywork_total",
        "claims_total",
        "retention_held",
        "retention_released",
        "final_value",
    ),
    "oe_variations_order": ("final_cost_impact",),
    "oe_variations_request": (
        "estimated_cost_impact",
        "submitted_boq_total",
        "agreed_cost_impact",
    ),
}


def _alter(old: tuple[int, int], new: tuple[int, int]) -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    rows = bind.execute(
        sa.text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND data_type = 'numeric' "
            "AND numeric_precision = :p AND numeric_scale = :s"
        ),
        {"p": old[0], "s": old[1]},
    ).all()
    present = {(t, c) for t, c in rows}
    for table, columns in _MONEY_COLUMNS.items():
        todo = [c for c in columns if (table, c) in present]
        if not todo:
            continue
        clauses = ", ".join(f'ALTER COLUMN "{c}" TYPE NUMERIC({new[0]}, {new[1]})' for c in todo)
        op.execute(f'ALTER TABLE "{table}" {clauses}')


def upgrade() -> None:
    _alter((18, 2), (20, 4))


def downgrade() -> None:
    # Lossy for amounts with a third or fourth decimal: they round half away from zero.
    _alter((20, 4), (18, 2))
