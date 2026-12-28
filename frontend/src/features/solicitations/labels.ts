// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Translated labels for the enum values the solicitations API returns. */

import type { TFunction } from 'i18next';
import {
  localeUsesDecimalComma,
  parseMoneyInput,
  resolveAmbiguousSeparator,
  stripCurrencySigns,
  toDecimalPayloadString,
} from '@/shared/lib/parseDecimal';
import { getNumberLocale } from '@/stores/usePreferencesStore';

type Labels = Record<string, readonly [key: string, english: string]>;

export const STATUS: Labels = {
  screening: ['solicitations.screening', 'Screening'],
  estimating: ['howto.cat.estimating', 'Estimating'],
  submitted: ['winloss.submitted', 'Submitted'],
  awarded: ['tenders.kpi_awarded', 'Awarded'],
  lost: ['winloss.lost', 'Lost'],
  no_bid: ['solicitations.no_bid', 'No bid'],
  cancelled: ['jobs.status_cancelled', 'Cancelled'],
};

export const DECISION: Labels = {
  pending: ['boq.pending', 'Pending'],
  bid: ['solicitations.bid', 'Bid'],
  no_bid: ['solicitations.no_bid', 'No bid'],
};

export const RESULT: Labels = {
  pending: ['boq.pending', 'Pending'],
  won: ['winloss.won', 'Won'],
  lost: ['winloss.lost', 'Lost'],
  not_submitted: ['solicitations.not_submitted', 'Not submitted'],
};

export const OFFER_STATUS: Labels = {
  submitted: ['winloss.submitted', 'Submitted'],
  withdrawn: ['tenders.bidder_withdrawn', 'Withdrawn'],
  disqualified: ['tenders.bidder_disqualified', 'Disqualified'],
  rejected: ['qms.status.rejected', 'Rejected'],
};

export const ESTIMATE_STATUS: Labels = {
  draft: ['boq.draft', 'Draft'],
  submitted: ['winloss.submitted', 'Submitted'],
  approved: ['boq.status_approved', 'Approved'],
  superseded: ['qms.status.superseded', 'Superseded'],
};

export const RELEASE: Labels = {
  held: ['solicitations.reserved', 'Reserved'],
  release_requested: ['commitment.status.release_requested', 'Release requested'],
  released_confirmed: ['commitment.grid.released', 'Released'],
};

export const FLAGS: Labels = {
  release_review: ['solicitations.flag_release_review', 'Release needs review'],
  decision_overdue: ['solicitations.flag_decision_overdue', 'Owner decision overdue'],
  followup_overdue: ['solicitations.flag_followup_overdue', 'Follow-up overdue'],
  expired_not_released: ['solicitations.flag_expired', 'Expired, release not confirmed'],
  expiry_before_validity: ['solicitations.flag_expiry_before_validity', 'Bond expires before the bid validity ends'],
};

/** Names of the `solicitations` validation rules (backend validators.py). */
export const RULE: Labels = {
  'solicitations.validity_after_due': ['solicitations.rule_validity_after_due', 'The bid validity ends before the bid due date'],
  'solicitations.currency_set': ['solicitations.rule_currency_set', 'The currency is missing'],
  'solicitations.proponent_once': ['solicitations.rule_proponent_once', 'The same bidder is entered more than once'],
  'solicitations.rank_once': ['solicitations.rule_rank_once', 'Several offers have the same rank'],
  'solicitations.award_offer_live': ['solicitations.rule_award_offer_live', 'The awarded offer is withdrawn or disqualified'],
  'solicitations.bond_expiry_covers_validity': FLAGS.expiry_before_validity!,
  'solicitations.result_matches_award': ['solicitations.rule_result_matches_award', 'Our result does not match the award'],
  'solicitations.own_offer_missing': ['solicitations.rule_own_offer_missing', 'Our own offer has no amount, so the result cannot be compared'],
  'solicitations.bond_expiring_soon': ['solicitations.rule_bond_expiring_soon', 'The bond expires soon'],
  'solicitations.mandatory_item_open': ['solicitations.rule_mandatory_item_open', 'A mandatory item is not checked yet'],
  'solicitations.item_due_after_bid': ['solicitations.rule_item_due_after_bid', 'The item is due after the bid due date'],
  'solicitations.bond_premium_line_current': ['solicitations.rule_bond_premium_line_current', 'The bond premium line no longer matches the quote'],
  'solicitations.item_self_checked': ['solicitations.rule_item_self_checked', 'Prepared and checked by the same person'],
  'solicitations.offer_line_amount': ['solicitations.rule_offer_line_amount', 'Quantity times unit price is not the line amount'],
  'solicitations.offer_lines_total': ['solicitations.rule_offer_lines_total', 'The itemized prices do not add up to the offer'],
};

export const DOC_KIND: Labels = {
  opening_minutes: ['solicitations.doc_opening_minutes', 'Opening minutes'],
  bid_tab: ['solicitations.doc_bid_tab', 'Bid tabulation'],
  evaluation_report: ['solicitations.doc_evaluation_report', 'Evaluation report'],
  award_notice: ['solicitations.doc_award_notice', 'Award notice'],
  offer: ['tendering.award_panel.offer', 'Offer'],
  itemized_schedule: ['solicitations.prices', 'Itemized prices'],
  cost_form: ['solicitations.doc_cost_form', 'Cost form'],
  other: ['boq.res_other', 'Other'],
};

export const VERIFICATION: Labels = {
  unverified: ['takeoff_materials.unverified', 'Not verified'],
  verified: ['punch.status_verified', 'Verified'],
  disputed: ['payment_clock.status.disputed', 'Disputed'],
};

export const ITEM_KIND: Labels = {
  form: ['forms.form', 'Form'],
  certificate: ['commissioning.certificate', 'Certificate'],
  signature: ['fieldreports.signature', 'Signature'],
  bid_security: ['guarantees.type_bid_bond', 'Bid bond'],
  site_visit: ['crm.kind_site_visit', 'Site visit'],
  addendum_receipt: ['solicitations.kind_addendum_receipt', 'Addendum receipt'],
  other: ['boq.res_other', 'Other'],
};

export const ITEM_STATUS: Labels = {
  open: ['payment_clock.status.open', 'Open'],
  ready: ['closeout.readiness_ready', 'Ready'],
  checked: ['measurement_book.status_checked', 'Checked'],
  not_applicable: ['site_prep.status_not_applicable', 'Not applicable'],
};

export const EVENT: Labels = {
  bid_decision: ['solicitations.event_bid_decision', 'Bid decision'],
  estimating_approved: ['solicitations.event_estimating_approved', 'Estimating approved'],
  estimate_approved: ['solicitations.event_estimate_approved', 'Estimate approved'],
  our_result: ['solicitations.our_result', 'Our result'],
  status: ['common.status', 'Status'],
  requirement_added: ['solicitations.event_item_added', 'Checklist item added'],
  requirement_status: ['solicitations.event_item_status', 'Checklist item'],
  requirement_mandatory: ['solicitations.event_item_mandatory', 'Mandatory changed'],
  requirement_due_at: ['solicitations.event_item_due', 'Due time changed'],
  requirement_removed: ['solicitations.event_item_removed', 'Checklist item deleted'],
};

const YES_NO: Labels = {
  yes: ['solicitations.mandatory', 'Mandatory'],
  no: ['closeout.insights.optional', 'Optional'],
};

/** Which words an event's old and new value are read with. */
export const EVENT_VALUES: Record<string, Labels> = {
  bid_decision: DECISION,
  our_result: RESULT,
  status: STATUS,
  requirement_status: ITEM_STATUS,
  requirement_removed: ITEM_STATUS,
  requirement_mandatory: YES_NO,
};

export const LINE_KIND: Labels = {
  allowance: ['data_paths.entity.allowance', 'Allowance'],
  assembly: ['data_paths.entity.assembly', 'Assembly'],
  labor: ['costs.labor', 'Labor'],
  equipment: ['costs.equipment', 'Equipment'],
  material: ['costs.material', 'Material'],
  subcontractor: ['boq.res_subcontractor', 'Subcontractor'],
  markup: ['bid_day.markup', 'Markup'],
  contingency: ['boq.markup_contingency', 'Contingency'],
  bond_premium: ['solicitations.kind_bond_premium', 'Bond premium'],
  other: ['boq.res_other', 'Other'],
};

export function label(t: TFunction, labels: Labels, value: string): string {
  const entry = labels[value];
  return entry ? t(entry[0], { defaultValue: entry[1] }) : value;
}

/** Empty form fields go to the API as null: unknown, never zero. */
export const orNull = (v: string): string | null => (v.trim() === '' ? null : v.trim());

/** A typed amount or quantity as the API's dot-decimal string: `1.250` is 1250 to a German user, 1.25 to a US one. */
export function decimalOrNull(v: string): string | null {
  const s = stripCurrencySigns(v);
  if (s === '') return null;
  return resolveAmbiguousSeparator(s, getNumberLocale()) ?? toDecimalPayloadString(s);
}

/** An API decimal as text for an input, exact and with the decimal mark `decimalOrNull` reads back. */
export function toInput(v: string | null | undefined): string {
  if (!v) return '';
  const s = v.includes('.') ? v.replace(/\.?0+$/, '') : v;
  return localeUsesDecimalComma(getNumberLocale()) ? s.replace('.', ',') : s;
}

/** Text that is there but is not a number of zero or more. */
export function notAnAmount(v: string): boolean {
  if (v.trim() === '') return false;
  const n = parseMoneyInput(v);
  return n === null || n < 0;
}
