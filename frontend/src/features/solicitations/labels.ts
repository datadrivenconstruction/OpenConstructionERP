// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Translated labels for the enum values the solicitations API returns. */

import type { TFunction } from 'i18next';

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

export const LINE_KIND: Labels = {
  allowance: ['data_paths.entity.allowance', 'Allowance'],
  assembly: ['data_paths.entity.assembly', 'Assembly'],
  labor: ['costs.labor', 'Labor'],
  equipment: ['costs.equipment', 'Equipment'],
  material: ['costs.material', 'Material'],
  subcontractor: ['boq.res_subcontractor', 'Subcontractor'],
  markup: ['bid_day.markup', 'Markup'],
  contingency: ['boq.markup_contingency', 'Contingency'],
  other: ['boq.res_other', 'Other'],
};

export function label(t: TFunction, labels: Labels, value: string): string {
  const entry = labels[value];
  return entry ? t(entry[0], { defaultValue: entry[1] }) : value;
}

/** Empty form fields go to the API as null: unknown, never zero. */
export const orNull = (v: string): string | null => (v.trim() === '' ? null : v.trim());
