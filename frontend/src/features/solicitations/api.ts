// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** API helpers for /api/v1/solicitations/ (backend/app/modules/solicitations/router.py). */

import { apiDelete, apiGet, apiPost, apiPut } from '@/shared/lib/api';


export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export interface Solicitation {
  id: string;
  title: string;
  owner_name: string;
  currency: string;
  status: string;
  estimating_approved_at: string | null;
  bid_decision: 'pending' | 'bid' | 'no_bid';
  bid_decision_reason: string;
  our_result?: string;
  our_result_reason?: string;
}

export interface Offer {
  id: string;
  proponent_name: string;
  currency: string;
  /** null = unknown or not published, never zero. */
  amount: string | null;
  published_rank: number | null;
  status: string;
  is_ours?: boolean;
}

export interface Results {
  offer_count: number;
  unknown_amount_count: number;
  lowest_submitted: { offer_id: string; proponent_name: string; amount: string; currency: string }[];
  awards: { id: string; lot_code: string; awardee_name: string; amount: string | null; currency: string }[];
}

/** A failing rule of the `solicitations` validation rule set. */
export interface Finding {
  rule_id: string;
  severity: string;
  message: string;
  element_ref: string | null;
}

export interface Estimate {
  id: string;
  revision_no: number;
  status: string;
  currency: string;
  totals: { total?: string; unpriced_lines?: number };
  promoted_boq_id?: string | null;
}

export interface EstimateLine {
  id: string;
  line_no: number;
  kind: string;
  description: string;
  unit: string;
  quantity: string | null;
  unit_cost: string | null;
  /** null = no amount and no quantity x unit cost yet. */
  computed_amount: string | null;
}

export interface NewLine {
  kind: string;
  description: string;
  unit: string;
  quantity: string | null;
  unit_cost: string | null;
  amount: string | null;
}

export interface NewProgram {
  surety_name: string;
  currency: string;
  aggregate_limit: string | null;
  single_job_limit: string | null;
  capacity_confirmed_on: string | null;
  /** Guarantee facility whose issued guarantees count as used capacity. */
  facility_id: string | null;
}

export interface Program extends NewProgram {
  id: string;
}

export interface NewBond {
  solicitation_id: string;
  program_id: string | null;
  reference: string;
  currency: string;
  bid_amount: string | null;
  face_amount: string | null;
  premium: string | null;
  reserved_amount: string | null;
  expiry_date: string | null;
  /** A person's confirmation to save a bond that exceeds a surety limit. */
  confirm_over_limit?: boolean;
}

/** A surety limit a bond exceeds, as refused (409 `bond_over_capacity`) until confirmed. */
export interface LimitWarning {
  code: 'over_single_job_limit' | 'over_aggregate_limit';
  limit: string;
  amount: string;
  over_by: string;
  currency: string;
}

export interface Bond {
  id: string;
  reference: string;
  currency: string;
  face_amount: string | null;
  outcome: string;
  release_status: string;
  review_flags: string[];
}

export interface Capacity {
  programs: {
    program_id: string;
    surety_name: string;
    currency: string;
    aggregate_limit: string | null;
    used_by_guarantees: string;
    reserved_by_pursuits: string;
    unconfirmed_reservations: number;
    available: string | null;
    over_committed: string | null;
    single_job_limit: string | null;
    bonds_over_single_job_limit: string[];
    bonds_single_job_unchecked: string[];
    confirmation_stale: boolean;
  }[];
  unassigned_bonds: Bond[];
}

export const solicitationsApi = {
  list: () => apiGet<Page<Solicitation>>(`/v1/solicitations/`),
  create: (body: { title: string; owner_name: string; currency: string }) =>
    apiPost<Solicitation>(`/v1/solicitations/`, body),
  approveEstimating: (id: string) => apiPost<Solicitation>(`/v1/solicitations/${id}/approve-estimating/`, {}),
  bidDecision: (id: string, decision: 'bid' | 'no_bid', reason: string) =>
    apiPut<Solicitation>(`/v1/solicitations/${id}/bid-decision/`, { decision, reason }),
  offers: (id: string) => apiGet<Page<Offer>>(`/v1/solicitations/${id}/offers/`),
  addOffer: (
    id: string,
    body: { proponent_name: string; amount: string | null; currency: string; published_rank: number | null; is_ours: boolean },
  ) =>
    apiPost<Offer>(`/v1/solicitations/${id}/offers/`, body),
  results: (id: string) => apiGet<Results>(`/v1/solicitations/${id}/results/`),
  /** Fields left out keep their recorded value when the lot already has an award. */
  setAward: (id: string, body: { lot_code: string; awardee_name: string; currency?: string }) =>
    apiPut(`/v1/solicitations/${id}/awards/`, body),
  deleteAward: (id: string, awardId: string) => apiDelete(`/v1/solicitations/${id}/awards/${awardId}/`),
  validation: (id: string) => apiGet<{ findings: Finding[] }>(`/v1/solicitations/${id}/validation/`),
  estimates: (id: string) => apiGet<Page<Estimate>>(`/v1/solicitations/${id}/estimates/`),
  newEstimate: (id: string) => apiPost<Estimate>(`/v1/solicitations/${id}/estimates/`, {}),
  setOurResult: (id: string, our_result: string, our_result_reason: string) =>
    apiPut<Solicitation>(`/v1/solicitations/${id}/our-result/`, { our_result, our_result_reason }),
  estimate: (estimateId: string) =>
    apiGet<{ lines: EstimateLine[] }>(`/v1/solicitations/estimates/${estimateId}/`),
  approveEstimate: (estimateId: string) => apiPost<Estimate>(`/v1/solicitations/estimates/${estimateId}/approve/`, {}),
  promoteEstimate: (estimateId: string, project_id: string, confirm_unpriced = false) =>
    apiPost<Estimate>(`/v1/solicitations/estimates/${estimateId}/promote/`, { project_id, confirm_unpriced }),
  programs: () => apiGet<Page<Program>>(`/v1/solicitations/surety-programs/`),
  addProgram: (body: NewProgram) => apiPost<Program>(`/v1/solicitations/surety-programs/`, body),
  addBond: (body: NewBond) => apiPost<Bond>(`/v1/solicitations/bonds/`, body),
  requestRelease: (bondId: string) => apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/request-release/`, {}),
  confirmRelease: (bondId: string) => apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/confirm-release/`, {}),
  addLine: (estimateId: string, line: NewLine) =>
    apiPost(`/v1/solicitations/estimates/${estimateId}/lines/`, [line]),
  deleteLine: (lineId: string) => apiDelete(`/v1/solicitations/estimate-lines/${lineId}/`),
  bonds: (id: string) => apiGet<Page<Bond>>(`/v1/solicitations/bonds/?solicitation_id=${id}`),
  capacity: () => apiGet<Capacity>(`/v1/solicitations/capacity/`),
};
