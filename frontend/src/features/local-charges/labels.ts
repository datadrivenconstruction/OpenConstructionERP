// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { TFunction } from 'i18next';
import type { BaseCode, LineStatus, Method, RuleState } from './api';

export function baseLabel(t: TFunction, base: BaseCode): string {
  switch (base) {
    case 'construction_cost': return t('local_charges.base_construction_cost', { defaultValue: 'Construction cost' });
    case 'contract_value': return t('local_charges.base_contract_value', { defaultValue: 'Contract value' });
    case 'gross_receipts': return t('local_charges.base_gross_receipts', { defaultValue: 'Gross receipts' });
    case 'taxable_sales': return t('local_charges.base_taxable_sales', { defaultValue: 'Taxable sales' });
  }
}

export function methodLabel(t: TFunction, method: Method | null): string {
  switch (method) {
    case 'flat': return t('local_charges.method_flat', { defaultValue: 'One rate' });
    case 'whole_base': return t('local_charges.method_whole_base', { defaultValue: 'Brackets: the rate reached applies to the whole amount' });
    case 'marginal': return t('local_charges.method_marginal', { defaultValue: 'Brackets: each rate applies to its own part' });
    case 'fixed': return t('local_charges.method_fixed', { defaultValue: 'Fixed amount' });
    default: return t('local_charges.method_none', { defaultValue: 'Not known yet' });
  }
}

export function stateLabel(t: TFunction, state: RuleState): string {
  switch (state) {
    case 'in_force': return t('local_charges.state_in_force', { defaultValue: 'In force' });
    case 'upcoming': return t('local_charges.state_upcoming', { defaultValue: 'Upcoming' });
    case 'unreviewed': return t('local_charges.state_unreviewed', { defaultValue: 'Not reviewed' });
    case 'expired': return t('local_charges.state_expired', { defaultValue: 'Expired' });
    case 'replaced': return t('local_charges.state_replaced', { defaultValue: 'Replaced' });
    case 'withdrawn': return t('local_charges.state_withdrawn', { defaultValue: 'Withdrawn' });
  }
}

export function statusLabel(t: TFunction, status: LineStatus): string {
  switch (status) {
    case 'reviewed': return t('local_charges.status_reviewed', { defaultValue: 'Reviewed' });
    case 'exempt': return t('local_charges.status_exempt', { defaultValue: 'Exempt' });
    case 'provisional': return t('local_charges.state_unreviewed', { defaultValue: 'Not reviewed' });
    case 'missing': return t('local_charges.status_missing', { defaultValue: 'No rule' });
    case 'expired': return t('local_charges.state_expired', { defaultValue: 'Expired' });
    case 'place_incomplete': return t('local_charges.status_place_incomplete', { defaultValue: 'Place incomplete' });
    case 'conflict': return t('local_charges.status_conflict', { defaultValue: 'Two rules' });
    case 'incomplete': return t('local_charges.status_incomplete', { defaultValue: 'Incomplete' });
    case 'base_missing': return t('local_charges.status_base_missing', { defaultValue: 'Amount missing' });
    case 'currency': return t('local_charges.status_currency', { defaultValue: 'Other currency' });
  }
}

/** What to do about a charge that is not in the total; null when the status says it all. */
export function statusHint(t: TFunction, status: LineStatus): string | null {
  switch (status) {
    case 'provisional': return t('local_charges.hint_provisional', { defaultValue: 'Not in the total until the rule is reviewed.' });
    case 'missing': return t('local_charges.hint_missing', { defaultValue: 'Nobody has entered this charge for the place and date. Check whether it applies.' });
    case 'expired': return t('local_charges.hint_expired', { defaultValue: 'The last rule for this charge has ended. Enter the next version. If the charge was abolished, enter a version with a rate of 0 %.' });
    case 'place_incomplete': return t('local_charges.hint_place_incomplete', { defaultValue: 'A rule exists for part of this place. Enter the region and the municipality of the site.' });
    case 'conflict': return t('local_charges.hint_conflict', { defaultValue: 'More than one rule applies on this day. Withdraw one or end its period.' });
    case 'incomplete': return t('local_charges.hint_incomplete', { defaultValue: 'The rule has no method, rate or complete brackets yet.' });
    case 'base_missing': return t('local_charges.hint_base_missing', { defaultValue: 'Enter the amount this charge is based on.' });
    case 'currency': return t('local_charges.hint_currency', { defaultValue: 'The rule is in another currency and nothing is converted. Calculate in the currency of the rule.' });
    default: return null;
  }
}

/** A finding the state badge does not already show; null for those it does. */
export function issueLabel(t: TFunction, ruleId: string): string | null {
  switch (ruleId) {
    case 'local_charges.source_required': return t('local_charges.issue_source_required', { defaultValue: 'Source missing' });
    case 'local_charges.method_required': return t('local_charges.issue_method_required', { defaultValue: 'Calculation missing' });
    case 'local_charges.brackets_gap': return t('local_charges.issue_brackets_gap', { defaultValue: 'Brackets incomplete' });
    case 'local_charges.overlap': return t('local_charges.issue_overlap', { defaultValue: 'Overlaps another rule' });
    case 'local_charges.self_reviewed': return t('local_charges.issue_self_reviewed', { defaultValue: 'Reviewed by the person who entered it' });
    default: return null;
  }
}
