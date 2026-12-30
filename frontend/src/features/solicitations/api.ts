// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** API helpers for /api/v1/solicitations/ (backend/app/modules/solicitations/router.py). */

import { API_BASE, ApiError, apiDelete, apiGet, apiPatch, apiPost, apiPut, downloadWithAuth, fetchWithAuth } from '@/shared/lib/api';
import type { BidOutcome } from '@/features/win-loss/api';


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
  bid_due_date?: string | null;
  bid_validity_until?: string | null;
  bond_required_pct?: string | null;
  /** Days before a bond expires at which it is reported; null = no reminder. */
  bond_notice_days?: number | null;
  estimating_approved_at: string | null;
  bid_decision: 'pending' | 'bid' | 'no_bid';
  bid_decision_reason: string;
  our_result?: string;
  our_result_reason?: string;
}

export interface RequirementInput {
  title: string;
  kind: string;
  mandatory: boolean;
  /** ISO instant with offset. */
  due_at: string | null;
  /** IANA zone the deadline was given in. */
  due_timezone: string;
  responsible: string;
  file_ref: string;
}

export interface Requirement extends RequirementInput {
  id: string;
  status: string;
  reason: string;
  prepared_by_name: string;
  checked_by_name: string;
  overdue: boolean;
  self_checked: boolean;
}

export interface Checklist extends Page<Requirement> {
  /** Mandatory items that apply; optional ones are not counted. */
  summary: { mandatory_total: number; mandatory_checked: number; mandatory_left: number; mandatory_overdue: number };
}

export interface HistoryEvent {
  kind: string;
  subject: string;
  from_value: string;
  to_value: string;
  reason: string;
  user_name: string;
  recorded_at: string | null;
  decided_on: string | null;
  /** Taken before the history was kept: only its day is known. */
  before_history: boolean;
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

/** A document of the solicitation, or of one bidder's offer when `offer_id` is set. */
export interface SolicitationDoc {
  id: string;
  offer_id: string | null;
  kind: string;
  title: string;
  file_ref: string;
  published_on: string | null;
  /** '' = no file is stored, the document is only referred to. */
  file_name: string;
  file_size: number | null;
}

export type Verification = 'unverified' | 'verified' | 'disputed';

/** null figures are unknown or not published, never zero. */
export interface OfferLineInput {
  item_code: string;
  description: string;
  unit: string;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  source_record_id: string | null;
  source_page: number | null;
  verification: Verification;
}

export interface OfferLine extends OfferLineInput {
  id: string;
  lot_code: string;
  currency: string;
  price_kind: 'submitted' | 'awarded';
}

export interface PriceSheet {
  lines: OfferLineInput[];
  notes: { code: string; row: number | null; sheet: string; column: string; text: string }[];
  existing: number;
}

export interface Results {
  offer_count: number;
  unknown_amount_count: number;
  lowest_submitted: { offer_id: string; proponent_name: string; amount: string; currency: string }[];
  awards: { id: string; lot_code: string; awardee_name: string; amount: string | null; currency: string }[];
}

export interface AwardInput {
  lot_code: string;
  awardee_name: string;
  offer_id?: string;
  amount?: string | null;
  currency?: string;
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
  /** The bid bond whose quoted premium this line prices. */
  source_bond_id?: string | null;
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
  /** The quoted premium also pays for the payment and performance bond after an award. */
  premium_covers_payment_performance?: boolean;
  /** A person's confirmation to save a bond that exceeds a surety limit. */
  confirm_over_limit?: boolean;
}

/** Only what changed: the server re-derives the face amount when the bid changes and the face is not sent. */
export type BondChanges = Partial<
  Pick<NewBond, 'program_id' | 'bid_amount' | 'face_amount' | 'premium' | 'reserved_amount' | 'premium_covers_payment_performance' | 'confirm_over_limit'>
> & { bid_validity_until?: string | null; next_followup_date?: string | null; last_owner_followup?: string | null };

/** A surety limit a bond exceeds, as refused (409 `bond_over_capacity`) until confirmed. */
export interface LimitWarning {
  code: 'over_single_job_limit' | 'over_aggregate_limit';
  limit: string;
  amount: string;
  over_by: string;
  currency: string;
}

/** One extension of a bond, as it was recorded; the validity only when it moved too. */
export interface BondExtension {
  from_expiry: string | null;
  to_expiry: string;
  from_validity?: string | null;
  to_validity?: string;
  note: string;
  recorded_on: string;
  recorded_by?: string;
}

export interface Bond {
  id: string;
  reference: string;
  currency: string;
  face_amount: string | null;
  program_id?: string | null;
  bid_amount?: string | null;
  premium?: string | null;
  premium_covers_payment_performance?: boolean;
  /** Guarantees of the contract that took over from this bond. */
  awarded_guarantee_ids?: string[];
  reserved_amount?: string | null;
  bid_validity_until?: string | null;
  expiry_date?: string | null;
  next_followup_date?: string | null;
  last_owner_followup?: string | null;
  extensions?: BondExtension[];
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

/** Send a file; a refusal keeps its code, so it is worded in the user's language. */
async function postForm<T>(path: string, body: FormData): Promise<T> {
  const response = await fetchWithAuth(`${API_BASE}${path}`, { method: 'POST', body });
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, response.statusText, payload);
  return payload as T;
}

export const solicitationsApi = {
  list: () => apiGet<Page<Solicitation>>(`/v1/solicitations/`),
  create: (body: { title: string; owner_name: string; currency: string }) =>
    apiPost<Solicitation>(`/v1/solicitations/`, body),
  update: (id: string, body: Partial<Pick<Solicitation, 'status' | 'bid_due_date' | 'bid_validity_until' | 'bond_required_pct' | 'bond_notice_days'>>) =>
    apiPatch<Solicitation>(`/v1/solicitations/${id}/`, body),
  checklist: (id: string) => apiGet<Checklist>(`/v1/solicitations/${id}/requirements/`),
  addRequirement: (id: string, body: RequirementInput) =>
    apiPost<Requirement>(`/v1/solicitations/${id}/requirements/`, body),
  updateRequirement: (itemId: string, body: Partial<RequirementInput> & { status?: string; reason?: string }) =>
    apiPatch<Requirement>(`/v1/solicitations/requirements/${itemId}/`, body),
  deleteRequirement: (itemId: string) => apiDelete(`/v1/solicitations/requirements/${itemId}/`),
  history: (id: string) => apiGet<Page<HistoryEvent>>(`/v1/solicitations/${id}/history/`),
  approveEstimating: (id: string) => apiPost<Solicitation>(`/v1/solicitations/${id}/approve-estimating/`, {}),
  bidDecision: (id: string, decision: 'bid' | 'no_bid', reason: string) =>
    apiPut<Solicitation>(`/v1/solicitations/${id}/bid-decision/`, { decision, reason }),
  offers: (id: string) => apiGet<Page<Offer>>(`/v1/solicitations/${id}/offers/`),
  addOffer: (
    id: string,
    body: { proponent_name: string; amount: string | null; currency: string; published_rank: number | null; is_ours: boolean },
  ) =>
    apiPost<Offer>(`/v1/solicitations/${id}/offers/`, body),
  documents: (id: string) => apiGet<Page<SolicitationDoc>>(`/v1/solicitations/${id}/documents/?limit=2000`),
  uploadDocument: (id: string, file: File, kind: string, offerId?: string) => {
    const form = new FormData();
    form.append('file', file);
    form.append('kind', kind);
    if (offerId) form.append('offer_id', offerId);
    return postForm<SolicitationDoc>(`/v1/solicitations/${id}/files/`, form);
  },
  downloadDocument: (doc: Pick<SolicitationDoc, 'id' | 'file_name'>) =>
    downloadWithAuth(`${API_BASE}/v1/solicitations/documents/${doc.id}/file/`, doc.file_name),
  deleteDocument: (docId: string) => apiDelete(`/v1/solicitations/documents/${docId}/`),
  offerLines: (offerId: string) => apiGet<Page<OfferLine>>(`/v1/solicitations/offers/${offerId}/lines/?limit=5000`),
  addOfferLine: (offerId: string, line: OfferLineInput) =>
    apiPost<OfferLine[]>(`/v1/solicitations/offers/${offerId}/lines/`, [line]),
  updateOfferLine: (lineId: string, body: Partial<OfferLineInput>) =>
    apiPatch<OfferLine>(`/v1/solicitations/offer-lines/${lineId}/`, body),
  deleteOfferLine: (lineId: string) => apiDelete(`/v1/solicitations/offer-lines/${lineId}/`),
  /** Without `apply` nothing is stored: the answer is what an import would add. */
  importOfferLines: (offerId: string, file: File, apply: boolean) => {
    const form = new FormData();
    form.append('file', file);
    form.append('apply', String(apply));
    return postForm<PriceSheet>(`/v1/solicitations/offers/${offerId}/lines/import/`, form);
  },
  results: (id: string) => apiGet<Results>(`/v1/solicitations/${id}/results/`),
  /** The entry of the bid outcome ledger that carries our result, or the reason there is none. */
  outcome: (id: string) =>
    apiGet<{
      entry: BidOutcome | null;
      reason: '' | 'own_price_missing' | 'not_submitted' | 'not_recorded' | 'hidden';
    }>(`/v1/solicitations/${id}/outcome/`),
  /** Null records the result as a new entry. */
  linkOutcome: (id: string, outcome_id: string | null) => apiPut(`/v1/solicitations/${id}/outcome/`, { outcome_id }),
  unlinkOutcome: (id: string) => apiDelete(`/v1/solicitations/${id}/outcome/`),
  /** Fields left out keep their recorded value when the lot already has an award. */
  setAward: (id: string, body: AwardInput) =>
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
  /** Hands the reserved capacity over to the bonds of the awarded contract. */
  linkAward: (bondId: string, guarantee_ids: string[]) =>
    apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/link-award/`, { guarantee_ids }),
  addBond: (body: NewBond) => apiPost<Bond>(`/v1/solicitations/bonds/`, body),
  updateBond: (bondId: string, body: BondChanges) => apiPatch<Bond>(`/v1/solicitations/bonds/${bondId}/`, body),
  extendBond: (bondId: string, body: { expiry_date: string; bid_validity_until?: string; note: string }) =>
    apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/extend/`, body),
  requestRelease: (bondId: string) => apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/request-release/`, {}),
  confirmRelease: (bondId: string) => apiPost<Bond>(`/v1/solicitations/bonds/${bondId}/confirm-release/`, {}),
  addBondPremium: (estimateId: string, bond_id: string) =>
    apiPost<EstimateLine>(`/v1/solicitations/estimates/${estimateId}/bond-premium/`, { bond_id }),
  addLine: (estimateId: string, line: NewLine) =>
    apiPost(`/v1/solicitations/estimates/${estimateId}/lines/`, [line]),
  deleteLine: (lineId: string) => apiDelete(`/v1/solicitations/estimate-lines/${lineId}/`),
  bonds: (id: string) => apiGet<Page<Bond>>(`/v1/solicitations/bonds/?solicitation_id=${id}`),
  capacity: () => apiGet<Capacity>(`/v1/solicitations/capacity/`),
};
