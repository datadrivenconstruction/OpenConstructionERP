// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** API helpers for /api/v1/solicitations/ (backend/app/modules/solicitations/router.py). */

import { apiGet, apiPost, apiPut } from '@/shared/lib/api';

const B = '/v1/solicitations';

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
}

export interface Offer {
  id: string;
  proponent_name: string;
  currency: string;
  /** null = unknown or not published, never zero. */
  amount: string | null;
  published_rank: number | null;
  status: string;
}

export interface Results {
  offer_count: number;
  unknown_amount_count: number;
  lowest_submitted: { offer_id: string; proponent_name: string; amount: string; currency: string }[];
  awards: { lot_code: string; awardee_name: string; amount: string | null; currency: string }[];
}

export interface Estimate {
  id: string;
  revision_no: number;
  status: string;
  currency: string;
  totals: { total?: string; unpriced_lines?: number };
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
    reserved_by_pursuits: string;
    available: string | null;
    confirmation_stale: boolean;
  }[];
}

export const solicitationsApi = {
  list: () => apiGet<Page<Solicitation>>(`${B}/`),
  create: (body: { title: string; owner_name: string; currency: string }) =>
    apiPost<Solicitation>(`${B}/`, body),
  approveEstimating: (id: string) => apiPost<Solicitation>(`${B}/${id}/approve-estimating/`, {}),
  bidDecision: (id: string, decision: 'bid' | 'no_bid', reason: string) =>
    apiPut<Solicitation>(`${B}/${id}/bid-decision/`, { decision, reason }),
  offers: (id: string) => apiGet<Page<Offer>>(`${B}/${id}/offers/`),
  addOffer: (id: string, body: { proponent_name: string; amount: string | null; currency: string }) =>
    apiPost<Offer>(`${B}/${id}/offers/`, body),
  results: (id: string) => apiGet<Results>(`${B}/${id}/results/`),
  setAward: (id: string, body: { lot_code: string; awardee_name: string; currency: string }) =>
    apiPut(`${B}/${id}/awards/`, body),
  estimates: (id: string) => apiGet<Page<Estimate>>(`${B}/${id}/estimates/`),
  newEstimate: (id: string) => apiPost<Estimate>(`${B}/${id}/estimates/`, {}),
  addLine: (estimateId: string, line: { kind: string; description: string; amount: string }) =>
    apiPost(`${B}/estimates/${estimateId}/lines/`, [line]),
  bonds: (id: string) => apiGet<Page<Bond>>(`${B}/bonds/?solicitation_id=${id}`),
  capacity: () => apiGet<Capacity>(`${B}/capacity/`),
};
