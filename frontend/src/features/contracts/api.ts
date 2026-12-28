// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for the Contracts module (type-rich construction contracts).
 *
 * Backed by /api/v1/contracts/ — see backend/app/modules/contracts/router.py
 * and schemas.py. The shapes here mirror the Pydantic response models
 * exactly so the page can drop into the API once it's mounted.
 *
 * Backwards-compat: the older `Contract` / `ProgressClaim` / `FinalAccount`
 * names from the previous skeleton are re-exported under their original
 * aliases at the bottom so any in-flight call sites still type-check.
 */

import {
  activeLanguageTag,
  apiGet,
  apiPost,
  apiPatch,
  apiPut,
  apiDelete,
  getAuthToken,
  triggerDownload,
} from '@/shared/lib/api';
import type { ValuationGridData } from '@/shared/ui/ValuationGrid';
import type { Page } from '@/shared/lib/api';
import { downloadRecordPdf } from '@/shared/lib/documentExport';

/* ── Enums / unions ───────────────────────────────────────────────────── */

export type ContractType =
  | 'lump_sum'
  | 'gmp'
  | 'cost_plus'
  | 'tm'
  | 'unit_price'
  | 'design_build'
  | 'combination'
  | 'remeasurement'
  | 'framework'
  | 'call_off';

export type CounterpartyType = 'client' | 'subcontractor';

export type ContractStatus =
  | 'draft'
  | 'active'
  | 'suspended'
  | 'completed'
  | 'terminated';

/**
 * The events a contract releases retention on, as the server stores them.
 * It reads the older names (practical_completion, final_account, handover,
 * punch_list_complete...) and answers with these three.
 */
export type RetentionReleaseEvent =
  | 'substantial_completion'
  | 'final_completion'
  | 'defects_period_end';

/** A release row may also carry an event that is not a completion. */
export type RetentionReleaseRowEvent =
  | RetentionReleaseEvent
  | 'rate_step_down'
  | 'security_substituted';

export type ContractLineType =
  | 'work'
  | 'material'
  | 'labor'
  | 'fee'
  | 'contingency'
  | 'allowance';

export type ClaimStatus =
  | 'draft'
  | 'submitted'
  | 'approved'
  | 'certified'
  | 'paid'
  | 'rejected';

export type FinalAccountStatus = 'draft' | 'agreed' | 'disputed' | 'closed';

export type FeeType = 'percent_of_cost' | 'fixed' | 'sliding_scale';

export type OverrunResponsibility = 'contractor' | 'shared' | 'owner';

/* ── Domain models ────────────────────────────────────────────────────── */

export interface ContractItem {
  id: string;
  code: string;
  title: string;
  contract_type: ContractType;
  counterparty_type: CounterpartyType;
  counterparty_id: string | null;
  project_id: string;
  parent_contract_id: string | null;
  start_date: string | null;
  end_date: string | null;
  total_value: number | string;
  original_contract_value: number | string | null;
  currency: string;
  retention_percent: number | string;
  retention_release_event: RetentionReleaseEvent;
  /** Payment is conditional on the payer being paid; void where a security-of-payment law says so. */
  pay_when_paid?: boolean;
  status: ContractStatus;
  signed_at: string | null;
  /**
   * The clause template the contract was drawn from, pinned as a pair. Version
   * 0 means a built-in standard form, which carries no versions of its own, so
   * zero is a complete answer here and not a missing one. Both are null on a
   * contract written from scratch.
   */
  template_code: string | null;
  template_version: number | null;
  terms: Record<string, unknown>;
  /**
   * The contract's own cost line: the whole value of a lump-sum contract
   * without a schedule, and the default of lines that name no other.
   */
  cost_line_id?: string | null;
  created_by: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ContractLine {
  id: string;
  contract_id: string;
  parent_line_id: string | null;
  code: string;
  description: string;
  scope_section: string | null;
  line_type: ContractLineType;
  unit: string | null;
  quantity: number | string;
  unit_rate: number | string;
  total_value: number | string;
  order_index: number;
  /**
   * The cost line the line is costed on. ``metadata.cost_line_source`` says
   * where it came from, ``metadata.cost_line_override`` holds a hand override.
   */
  cost_line_id?: string | null;
  metadata: Record<string, unknown>;
  /**
   * A progress claim has billed on this line. The server then refuses to
   * change or delete it whatever the contract's status, so the editor does
   * not offer either. Set by the line listing; absent elsewhere.
   */
  billed?: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProgressClaimItem {
  id: string;
  contract_id: string;
  claim_number: string;
  period_start: string | null;
  period_end: string | null;
  claim_date: string | null;
  /**
   * The three strings above read as ISO dates (YYYY-MM-DD). Null when the
   * string is empty or could not be read; the claim's validation report says
   * which. These are what order a contract's claims, so prefer them for
   * display and fall back to the string only to show what was typed.
   */
  period_from?: string | null;
  period_to?: string | null;
  application_date?: string | null;
  gross_amount: number | string;
  retention_amount: number | string;
  prior_claims_total: number | string;
  net_due: number | string;
  /**
   * G702 lines 4 and 5 as this claim certified them: work and stored
   * materials to date, and the retention held after the releases billed on
   * it. Null on a claim generated before the retention engine.
   */
  completed_stored_to_date?: number | string | null;
  retention_held_to_date?: number | string | null;
  /** What was applied for, when certification reduced the claim; null otherwise. */
  submitted_gross_amount?: number | string | null;
  submitted_net_due?: number | string | null;
  status: ClaimStatus;
  submitted_at: string | null;
  approved_at: string | null;
  paid_at: string | null;
  currency: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ProgressClaimLine {
  id: string;
  progress_claim_id: string;
  contract_line_id: string;
  period_completed_qty: number | string;
  period_completed_value: number | string;
  period_completed_pct: number | string;
  cumulative_completed_value: number | string;
  /**
   * G703 column D as stored when the line was written: what the claims
   * before this one billed on the line. Null on a line written before the
   * column existed.
   */
  prior_completed_value?: number | string | null;
  /** G703 column F: materials delivered and not yet built in. */
  materials_stored_value?: number | string | null;
  /**
   * G703 column I as the retention engine worked it out for this claim: what
   * is held on the line's work and on its stored materials, and the effective
   * rate over both. Null on a claim from before the engine.
   */
  retention_to_date?: number | string | null;
  retention_stored_to_date?: number | string | null;
  /** The payer's assessed and certified quantity; submitted is ``period_completed_qty``. */
  assessed_qty?: number | string;
  certified_qty?: number | string;
  /** False while the quantity is only the default zero and nobody valued the line. */
  assessed_recorded?: boolean;
  /** What was submitted on a line certified lower; null when it was not reduced. */
  submitted_qty?: number | string | null;
  submitted_value?: number | string | null;
  certified_recorded?: boolean;
  /** Translated ``valuation.*`` findings for this line (assessed above submitted, and so on). */
  findings?: Array<{ rule_id: string; severity: string; element_ref: string | null; message: string; suggestion: string | null }>;
  retention_rate?: number | string | null;
  created_at: string;
  updated_at: string;
}

export interface FinalAccountItem {
  id: string;
  contract_id: string;
  final_contract_value: number | string;
  total_paid: number | string;
  retention_held: number | string;
  retention_released: number | string;
  final_balance: number | string;
  sign_off_date: string | null;
  sign_off_by: string | null;
  status: FinalAccountStatus;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface RetentionScheduleItem {
  id: string;
  contract_id: string;
  accrual_rule: Record<string, unknown>;
  release_rule: Record<string, unknown>;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface FeeStructureItem {
  id: string;
  contract_id: string;
  fee_type: FeeType;
  fee_percent: number | string;
  fee_fixed_amount: number | string | null;
  sliding_scale: Record<string, unknown>[];
  max_fee: number | string | null;
  created_at: string;
  updated_at: string;
}

export interface GainshareConfigurationItem {
  id: string;
  contract_id: string;
  target_cost: number | string;
  gmp_cap: number | string;
  savings_split_owner_pct: number | string;
  savings_split_contractor_pct: number | string;
  overrun_responsibility: OverrunResponsibility;
  created_at: string;
  updated_at: string;
}

export interface LDClauseItem {
  id: string;
  contract_id: string;
  per_day_amount: number | string;
  currency: string;
  max_amount: number | string | null;
  milestone_id: string | null;
  enforcement_status: 'active' | 'waived';
  created_at: string;
  updated_at: string;
}

export interface ContractDashboard {
  contract_id: string;
  total_value: number | string;
  original_contract_value: number | string | null;
  agreed_variations: number | string;
  current_contract_value: number | string;
  pending_variations: number | string;
  forecast_contract_value: number | string;
  paid_to_date: number | string;
  retention_held: number | string;
  outstanding: number | string;
  claims_count: number;
  change_orders_count: number;
  gainshare_estimate: number | string | null;
  status: ContractStatus;
}

export interface ContractTypeConfiguration {
  id: string;
  contract_type: ContractType;
  display_name: string;
  allowed_fields: string[];
  default_fee_structure: Record<string, unknown>;
  schema_version: string;
}

/* ── Payloads ─────────────────────────────────────────────────────────── */

export interface ContractCreatePayload {
  code: string;
  title?: string;
  contract_type: ContractType;
  counterparty_type?: CounterpartyType;
  counterparty_id?: string | null;
  project_id: string;
  parent_contract_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  total_value?: number;
  currency?: string;
  /**
   * Left out, the server fills it from the usual figure of the project's
   * country (see {@link getContractCountryDefaults}) and records that it did.
   * Send only what the person actually set, or every figure reads as theirs.
   */
  retention_percent?: number;
  retention_release_event?: RetentionReleaseEvent;
  retention_cap_percent?: number | null;
  retention_release_split?: ReleaseSplitStep[] | null;
  payment_period_days?: number | null;
  pay_when_paid?: boolean;
  valuation_interval?: ValuationInterval | null;
  certificate_name?: string | null;
  status?: ContractStatus;
  signed_at?: string | null;
  /**
   * The clause template this contract is drawn from, if any. Only the code is
   * sent: the server resolves the version and stores the pair, so the contract
   * keeps naming the version it actually used after a later one is published.
   */
  template_code?: string | null;
  terms?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
}

export type ContractUpdatePayload = Partial<Omit<ContractCreatePayload, 'project_id'>>;

export interface ContractLineCreatePayload {
  contract_id: string;
  parent_line_id?: string | null;
  code?: string;
  description?: string;
  scope_section?: string | null;
  line_type?: ContractLineType;
  unit?: string | null;
  quantity?: number;
  unit_rate?: number;
  order_index?: number;
  metadata?: Record<string, unknown>;
}

/** Everything a SoV line can be corrected to. The server takes each field on
 *  its own, so an untouched one is left out rather than sent back unchanged. */
export type ContractLineUpdatePayload = Partial<
  Omit<ContractLineCreatePayload, 'contract_id'>
>;

export interface ProgressClaimCreatePayload {
  contract_id: string;
  claim_number?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  claim_date?: string | null;
  currency?: string;
  metadata?: Record<string, unknown>;
}

export interface FinalAccountCreatePayload {
  contract_id: string;
  final_contract_value?: number;
  total_paid?: number;
  retention_held?: number;
  retention_released?: number;
  final_balance?: number;
  sign_off_date?: string | null;
  sign_off_by?: string | null;
  status?: FinalAccountStatus;
  notes?: string | null;
}

/* ── List filters ─────────────────────────────────────────────────────── */

export interface ContractFilters {
  project_id: string;
  status?: ContractStatus | '';
  contract_type?: ContractType | '';
  counterparty_type?: CounterpartyType | '';
  offset?: number;
  limit?: number;
}

/* ── Internal helpers ─────────────────────────────────────────────────── */

function normaliseList<T>(res: T[] | { items: T[] } | null | undefined): T[] {
  if (!res) return [];
  if (Array.isArray(res)) return res;
  return res.items ?? [];
}

async function safeGetList<T>(path: string): Promise<T[]> {
  try {
    const res = await apiGet<T[] | { items: T[] }>(path);
    return normaliseList(res);
  } catch (err: unknown) {
    if (err && typeof err === 'object' && 'status' in err) {
      const status = (err as { status: number }).status;
      if (status === 404 || status === 501) return [];
    }
    throw err;
  }
}

/**
 * The paged counterpart of `safeGetList`, for the routes that answer with an
 * envelope. It is a separate helper rather than a widening of that one because
 * the two cannot share a return type: `safeGetList` exists to flatten the
 * envelope away, which is the thing this programme is undoing.
 *
 * It takes the request rather than the path, so the caller writes its own
 * `apiGet<Page<Row>>` and names the row type at the point of the request. That
 * reads better, and it is also what lets a caller be checked: a helper that
 * takes a path hides both the type argument and the URL inside itself, and
 * `scripts/check_page_envelope_consumers.py` binds a URL literal to the call
 * it stands next to. Through a path-taking helper the two are never adjacent
 * and every caller is invisible to the gate.
 *
 * The absent-module fallback reports zero of zero. That is a statement about
 * the module not being mounted rather than a count of the register, so nothing
 * should read a zero from here as evidence that a project has no contracts.
 */
async function safePage<T>(request: Promise<Page<T>>): Promise<Page<T>> {
  try {
    return await request;
  } catch (err: unknown) {
    if (err && typeof err === 'object' && 'status' in err) {
      const status = (err as { status: number }).status;
      if (status === 404 || status === 501) {
        return { items: [], total: 0, offset: 0, limit: 0 };
      }
    }
    throw err;
  }
}

/* ── Contracts ────────────────────────────────────────────────────────── */

export function listContracts(filters: ContractFilters): Promise<Page<ContractItem>> {
  const qs = new URLSearchParams();
  qs.set('project_id', filters.project_id);
  if (filters.status) qs.set('status', filters.status);
  if (filters.contract_type) qs.set('contract_type', filters.contract_type);
  if (filters.counterparty_type) qs.set('counterparty_type', filters.counterparty_type);
  if (filters.offset !== undefined) qs.set('offset', String(filters.offset));
  if (filters.limit !== undefined) qs.set('limit', String(filters.limit));
  return safePage(apiGet<Page<ContractItem>>(`/v1/contracts/contracts/?${qs.toString()}`));
}

export function getContract(id: string): Promise<ContractItem> {
  return apiGet<ContractItem>(`/v1/contracts/contracts/${id}`);
}

export function createContract(data: ContractCreatePayload): Promise<ContractItem> {
  return apiPost<ContractItem>('/v1/contracts/contracts/', data);
}

/* ── Country payment-term defaults ────────────────────────────────────── */

/** How often work is valued for an interim payment. */
export type ValuationInterval = 'monthly' | 'four_weekly' | 'fortnightly' | 'weekly' | 'milestone';

/**
 * One step of how retention is paid back. `release_percent_of_held` is the
 * percent of what is held AT that event, so "half at completion, the rest at
 * the end of the defects period" is 50 then 100.
 */
export interface ReleaseSplitStep {
  event: RetentionReleaseEvent;
  release_percent_of_held: string;
}

/** The payment terms a contract states beside its retention rate (`terms.payment_terms`). */
export interface ContractPaymentTerms {
  retention_cap_percent?: string | null;
  retention_release_split?: ReleaseSplitStep[] | null;
  payment_period_days?: number | null;
  valuation_interval?: ValuationInterval | null;
  certificate_name?: string | null;
}

/** The fields a country default can fill. */
export type CountryDefaultField =
  | 'retention_percent'
  | 'retention_cap_percent'
  | 'retention_release_split'
  | 'payment_period_days'
  | 'valuation_interval'
  | 'certificate_name';

/** Where one default figure comes from. */
export interface CountryDefaultSource {
  source: 'statute' | 'standard_form' | 'industry_practice' | 'regional_pack' | string;
  /** A clause, form or law, shown as written. */
  reference: string;
  /**
   * The server's English sentence. Rendered through
   * `contracts.country_defaults.<CC>.<field>.note` with this as the fallback.
   */
  note: string;
  /** That key, as the server spells it; stamps written before it existed lack it. */
  note_key?: string;
  /** Values for the note's placeholders, where its key has any. */
  note_params?: Record<string, string>;
}

/** What a new contract on a project starts from. Never another country's row. */
export interface ContractCountryDefaults {
  project_id: string;
  country_code: string | null;
  /** The ISO 3166-2 row read over the country's, e.g. `CA-MB`, when the project records one. */
  subdivision_code?: string | null;
  /** How long that row keeps the holdback after the release event, with its source. */
  release_period?: (CountryDefaultSource & { value: number | null }) | null;
  /** The figures differ by province and the project records none. */
  subdivision_missing?: boolean;
  has_defaults: boolean;
  standard_form: string | null;
  values: Partial<{
    retention_percent: string | null;
    retention_cap_percent: string | null;
    retention_release_split: ReleaseSplitStep[] | null;
    payment_period_days: number | null;
    valuation_interval: ValuationInterval | null;
    certificate_name: string | null;
  }>;
  sources: Partial<Record<CountryDefaultField, CountryDefaultSource>>;
  release_split_source: 'table' | 'regional_pack' | null;
  /**
   * The flat rate a subcontract agreement on the project starts from. An
   * agreement has no retention cap, so where the country's rate runs above
   * its cap this is the cap, and `subcontract_retention_from` says so.
   */
  subcontract_retention_percent?: string | null;
  subcontract_retention_from?: 'retention_percent' | 'retention_cap_percent' | null;
}

/**
 * `counterpartyType` is the new contract's: a subcontract follows private-works
 * law whoever the project's client is, so where a country's law follows the
 * client (France) its figures cite that law and not the public one.
 */
export function getContractCountryDefaults(
  projectId: string,
  counterpartyType?: string,
): Promise<ContractCountryDefaults> {
  const counterparty = counterpartyType
    ? `&counterparty_type=${encodeURIComponent(counterpartyType)}`
    : '';
  return apiGet<ContractCountryDefaults>(
    `/v1/contracts/country-defaults/?project_id=${encodeURIComponent(projectId)}${counterparty}`,
  );
}

/** What a contract recorded about the defaults it was created from (`metadata.country_defaults`). */
export interface ContractDefaultsStamp {
  country_code: string | null;
  has_country_defaults: boolean;
  applied: Partial<Record<CountryDefaultField | 'retention_release_event', unknown>>;
  sources: Partial<Record<CountryDefaultField, CountryDefaultSource>>;
  release_split_source: 'table' | 'regional_pack' | null;
  /** Figures that took the platform's historical value because the country has none. */
  fallback?: string[];
}

export function updateContract(
  id: string,
  data: ContractUpdatePayload,
): Promise<ContractItem> {
  return apiPatch<ContractItem>(`/v1/contracts/contracts/${id}`, data);
}

/**
 * Delete a draft contract.
 *
 * The server refuses a contract that has left draft (`contract_not_draft`),
 * one whose claims have left draft (`contract_has_claims_past_draft`) and one
 * a claim has billed on (`contract_line_billed`), because the delete cascades
 * to every claim. {@link contractDeleteRefusal} reads the three.
 */
export function deleteContract(id: string): Promise<void> {
  return apiDelete(`/v1/contracts/contracts/${id}`);
}

/** Download the printable form of one contract (GET /contracts/{id}/export/pdf/). */
export function downloadContractPdf(id: string, locale: string, code?: string): Promise<void> {
  return downloadRecordPdf(
    `/v1/contracts/contracts/${encodeURIComponent(id)}/export/pdf/`,
    locale,
    code || 'contract',
  );
}

/** Why the server refused to delete a contract. */
export type ContractDeleteRefusal =
  | 'contract_not_draft'
  | 'contract_has_claims_past_draft'
  | 'contract_line_billed';

/**
 * Narrow a thrown ApiError to one of the contract delete refusals, with the
 * claim numbers it names, or null for anything else, so the caller can say
 * why in the reader's language instead of passing on the server's English.
 */
export function contractDeleteRefusal(
  err: unknown,
): { code: ContractDeleteRefusal; claimNumbers: string[] } | null {
  if (!err || typeof err !== 'object') return null;
  const body = (err as { body?: unknown }).body;
  const detail =
    body && typeof body === 'object'
      ? (body as { detail?: unknown }).detail
      : undefined;
  if (!detail || typeof detail !== 'object') return null;
  const { error, claim_numbers } = detail as { error?: unknown; claim_numbers?: unknown };
  if (
    error !== 'contract_not_draft' &&
    error !== 'contract_has_claims_past_draft' &&
    error !== 'contract_line_billed'
  ) {
    return null;
  }
  const claimNumbers = Array.isArray(claim_numbers)
    ? claim_numbers.filter((n): n is string => typeof n === 'string' && n.length > 0)
    : [];
  return { code: error, claimNumbers };
}

export function signContract(id: string): Promise<ContractItem> {
  return apiPost<ContractItem>(`/v1/contracts/contracts/${id}/sign`, {});
}

export function suspendContract(id: string): Promise<ContractItem> {
  return apiPost<ContractItem>(`/v1/contracts/contracts/${id}/suspend`, {});
}

export function resumeContract(id: string): Promise<ContractItem> {
  return apiPost<ContractItem>(`/v1/contracts/contracts/${id}/resume`, {});
}

export function terminateContract(id: string): Promise<ContractItem> {
  return apiPost<ContractItem>(`/v1/contracts/contracts/${id}/terminate`, {});
}

export function getContractDashboard(id: string): Promise<ContractDashboard> {
  return apiGet<ContractDashboard>(`/v1/contracts/contracts/${id}/dashboard`);
}

/* ── Contract lines (SoV) ─────────────────────────────────────────────── */

export function listContractLines(contractId: string): Promise<ContractLine[]> {
  return safeGetList<ContractLine>(`/v1/contracts/contracts/${contractId}/lines`);
}

export function createContractLine(
  contractId: string,
  data: ContractLineCreatePayload,
): Promise<ContractLine> {
  return apiPost<ContractLine>(`/v1/contracts/contracts/${contractId}/lines`, data);
}

/** Correct a line. The route is line-scoped, not contract-scoped: the server
 *  reads the contract off the line and checks access against that. */
export function updateContractLine(
  lineId: string,
  data: ContractLineUpdatePayload,
): Promise<ContractLine> {
  return apiPatch<ContractLine>(`/v1/contracts/contracts/lines/${lineId}`, data);
}

/**
 * Remove a line.
 *
 * The server refuses with 409 once the contract is signed
 * (`contract_lines_frozen`) or once a progress claim has billed on the line
 * (`contract_line_billed`), the second on a draft contract too, because a
 * draft can carry claims. The claim lines billed on a line would otherwise go
 * with it: the foreign key cascades. The same two refusals answer
 * {@link updateContractLine}; {@link sovLineRefusal} reads them.
 */
export function deleteContractLine(lineId: string): Promise<void> {
  return apiDelete(`/v1/contracts/contracts/lines/${lineId}`);
}

/** Why the server refused to change or remove a schedule of values line. */
export type SoVLineRefusal = 'contract_line_billed' | 'contract_lines_frozen';

/**
 * Narrow a thrown ApiError to one of the two schedule line refusals, or null
 * for anything else, so the caller can say why in the reader's language
 * instead of passing on the server's English sentence.
 */
export function sovLineRefusal(err: unknown): SoVLineRefusal | null {
  if (!err || typeof err !== 'object') return null;
  const body = (err as { body?: unknown }).body;
  const detail =
    body && typeof body === 'object'
      ? (body as { detail?: unknown }).detail
      : undefined;
  const code =
    detail && typeof detail === 'object'
      ? (detail as { error?: unknown }).error
      : undefined;
  return code === 'contract_line_billed' || code === 'contract_lines_frozen' ? code : null;
}

/* ── Progress claims ──────────────────────────────────────────────────── */

export function listProgressClaims(params: {
  contract_id: string;
  status?: ClaimStatus | '';
  offset?: number;
  limit?: number;
}): Promise<Page<ProgressClaimItem>> {
  const qs = new URLSearchParams();
  qs.set('contract_id', params.contract_id);
  if (params.status) qs.set('status', params.status);
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  return safePage(
    apiGet<Page<ProgressClaimItem>>(`/v1/contracts/progress-claims/?${qs.toString()}`),
  );
}

export function getProgressClaim(id: string): Promise<ProgressClaimItem> {
  return apiGet<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}`);
}

export function createProgressClaim(
  data: ProgressClaimCreatePayload,
): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>('/v1/contracts/progress-claims/', data);
}

export function submitClaim(id: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}/submit`, {});
}

export function approveClaim(id: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}/approve`, {});
}

/** What a certificate rests on: the recorded quantities, the submitted ones, or the amount. */
export type CertifyBasis = 'lines' | 'submitted_quantities' | 'amount';

/** Submitted against certified, as the server works it out before a reduced claim is certified. */
export interface ClaimReduction {
  basis: CertifyBasis;
  currency: string;
  lines: Array<{
    line_id: string;
    label: string;
    unit: string;
    /** Empty on a line billed by value alone. */
    submitted_qty: string;
    certified_qty: string;
    submitted: string;
    certified: string;
    difference: string;
  }>;
  totals: Record<
    'gross_amount' | 'retention_amount' | 'net_due',
    { submitted: string; certified: string; difference: string }
  >;
}

export function certifyClaim(
  id: string,
  basis: CertifyBasis = 'lines',
  reductionReason?: string,
): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}/certify`, {
    valuation_basis: basis,
    ...(reductionReason ? { reduction_reason: reductionReason } : {}),
  });
}

export function rejectClaim(id: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}/reject`, {});
}

export function markClaimPaid(id: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(`/v1/contracts/progress-claims/${id}/mark-paid`, {});
}

/** One finding of the pay_application rules on a claim. */
export interface ClaimValidationFinding {
  rule_id: string;
  rule_name: string;
  severity: 'error' | 'warning' | 'info';
  passed: boolean;
  message: string;
  element_ref: string | null;
  suggestion: string | null;
  details: Record<string, string>;
}

/**
 * The pay_application report for one claim. Errors block submission; the
 * submit endpoint runs the same rules, so this is what the button will do.
 */
export interface ClaimValidationReport {
  claim_id: string;
  status: string;
  score: number | null;
  summary: Record<string, unknown>;
  rule_sets: string[];
  unsupported_rule_sets: string[];
  errors: ClaimValidationFinding[];
  warnings: ClaimValidationFinding[];
}

export function getClaimValidation(claimId: string): Promise<ClaimValidationReport> {
  return apiGet<ClaimValidationReport>(
    `/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/validation`,
  );
}

export function listClaimLines(claimId: string): Promise<ProgressClaimLine[]> {
  return safeGetList<ProgressClaimLine>(`/v1/contracts/progress-claims/${claimId}/lines`);
}

/**
 * Bill a schedule-of-values line on this claim by hand.
 *
 * The route exists for the contract written by hand rather than measured from
 * site: "Populate from progress" needs the SoV linked to bid positions and
 * field observations, and a small job has neither. Column D and the running
 * total are the server's to work out, so they are not sent.
 */
export function createClaimLine(data: {
  progress_claim_id: string;
  contract_line_id: string;
  period_completed_qty?: number;
  period_completed_value?: string;
  period_completed_pct?: number;
  materials_stored_value?: string;
}): Promise<ProgressClaimLine> {
  return apiPost<ProgressClaimLine>('/v1/contracts/progress-claim-lines/', data);
}

export function updateClaimLine(
  lineId: string,
  data: {
    period_completed_qty?: number | string;
    period_completed_value?: string;
    period_completed_pct?: number;
    cumulative_completed_value?: number;
    materials_stored_value?: string;
  },
): Promise<ProgressClaimLine> {
  return apiPatch<ProgressClaimLine>(
    `/v1/contracts/progress-claim-lines/${lineId}`,
    data,
  );
}

/** Record the assessed and/or certified quantity of a claim line (open until approved / certified). */
export function updateClaimLineQuantities(
  lineId: string,
  data: { assessed_qty?: string; certified_qty?: string },
): Promise<ProgressClaimLine> {
  return apiPatch<ProgressClaimLine>(`/v1/contracts/progress-claim-lines/${lineId}/quantities`, data);
}

/** Submitted, assessed and certified quantity and amount per line, each with its source. */
export function getClaimValuationGrid(claimId: string): Promise<ValuationGridData> {
  return apiGet<ValuationGridData>(`/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/valuation-grid`);
}

/** Record the claim's valuation note (why a running total went down). */
export function setClaimValuationNote(claimId: string, note: string): Promise<ValuationGridData> {
  return apiPut<ValuationGridData>(
    `/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/valuation-note`,
    { note },
  );
}

/* ── Progress bridge (Gap I) ──────────────────────────────────────────── */

/** One BOQ position behind a line's percent, weighted by the amount mapped to the line. */
export interface ProgressClaimLineSource {
  boq_position_id: string;
  ordinal: string;
  amount: string;
  /** Null when the position has no progress reading yet; it counts as 0. */
  percent: string | null;
}

export interface ProgressClaimPopulatePreviewItem {
  contract_line_id: string;
  contract_line_code: string;
  contract_line_description: string;
  /** Null when the line covers several positions; `sources` lists them. */
  boq_position_id: string | null;
  sources?: ProgressClaimLineSource[];
  /** Sent back on commit, which refuses when the mapping or a reading moved. */
  sources_hash?: string;
  unit: string | null;
  contract_quantity: number | string;
  contract_line_value: number | string;
  observed_pct: number | string;
  period_label: string | null;
  recorded_at: string | null;
  period_completed_qty: number | string;
  /** What the observed percent to date adds over the earlier claims. */
  period_completed_value: number | string;
  prior_completed_value?: number | string;
  cumulative_completed_value: number | string;
  /**
   * The observed percent is below what earlier claims already billed; the
   * period value is held at zero and the claim's validation report says so.
   */
  percent_regressed?: boolean;
  /**
   * Set on a line a change order added beside the line it adjusts. It has no
   * BOQ position of its own and bills at the percent observed on that line's.
   */
  adjusts_contract_line_id?: string | null;
  adjusts_line_code?: string;
}

export interface ProgressClaimPopulatePreview {
  claim_id: string;
  contract_id: string;
  currency: string;
  items: ProgressClaimPopulatePreviewItem[];
  skipped_unlinked: number;
  skipped_no_progress: number;
  skipped_foreign_currency: number;
  /** Lines whose mapped positions were deleted; they bill again once a person maps them. */
  blocked_lines?: { contract_line_id: string; contract_line_code: string; reason: string; ordinals: string[] }[];
  has_project_level_progress?: boolean;
  gross: number | string;
  retention: number | string;
  prior_claims_total: number | string;
  net_due: number | string;
}

export interface ProgressClaimCommitLine {
  contract_line_id: string;
  period_completed_pct: number;
  period_completed_value?: number;
  sources_hash?: string;
}

/** Read-only preview of the claim lines derived from progress observations. */
export function populateClaimPreview(
  claimId: string,
  boqPositionIds?: string[],
): Promise<ProgressClaimPopulatePreview> {
  const qs = new URLSearchParams();
  (boqPositionIds ?? []).forEach((id) => qs.append('boq_position_ids', id));
  const query = qs.toString() ? `?${qs.toString()}` : '';
  return apiGet<ProgressClaimPopulatePreview>(
    `/v1/contracts/progress-claims/${claimId}/populate-from-progress${query}`,
  );
}

/** Commit a populated / edited set of claim lines; server re-rolls totals. */
export function commitClaimLines(
  claimId: string,
  lines: ProgressClaimCommitLine[],
): Promise<ProgressClaimItem> {
  return apiPut<ProgressClaimItem>(
    `/v1/contracts/progress-claims/${claimId}/commit-populated-lines`,
    { lines },
  );
}

/* ── Retention schedule ───────────────────────────────────────────────── */

export function getRetentionSchedule(scheduleId: string): Promise<RetentionScheduleItem> {
  return apiGet<RetentionScheduleItem>(
    `/v1/contracts/retention-schedules/${scheduleId}`,
  );
}

/* ── Retention releases ───────────────────────────────────────────────── */
//
// Retention is two ledgers. It accrues on the claims (each claim's
// retention_amount is what it added, retention_held_to_date what it
// certified), and it goes back through a release: proposed, approved once
// the documents the event needs are attached, then billed on a claim, where
// it lowers G702 line 5 and is paid with that claim.

export type RetentionReleaseStatus = 'proposed' | 'approved' | 'billed' | 'void';

export interface RetentionRelease {
  id: string;
  contract_id: string;
  event: RetentionReleaseRowEvent;
  status: RetentionReleaseStatus;
  amount: string;
  withheld_for_open_items: string;
  released_on?: string | null;
  /** The claim that bills it, once it is billed. */
  progress_claim_id?: string | null;
  document_ids: string[];
  created_by?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface RetentionReleasePreview {
  contract_id: string;
  event: RetentionReleaseRowEvent;
  currency: string;
  /** Held and not already committed to another release. */
  held: string;
  percent_of_held?: string | null;
  open_items_value: string;
  open_items_count: number;
  open_items_without_cost: number;
  /** punch_list, request, or unavailable when the module is not installed. */
  open_items_source: string;
  withheld_for_open_items: string;
  amount: string;
  remaining: string;
  /** retention_schedule, regional_pack or default. */
  rule_source: string;
  statute_reference?: string | null;
  required_documents: string[];
  bonded: boolean;
  already_released: boolean;
}

export interface RetentionSummary {
  contract_id: string;
  currency: string;
  accrued: string;
  released: string;
  held: string;
  pending_release: string;
  available_for_release: string;
  /** What the retention rate and its ceiling are taken on. */
  retention_basis?: 'net' | 'gross';
  /** The VAT added to the net on a gross basis. */
  retention_basis_vat_percent?: string | null;
  retention_basis_reason?: 'country_net' | 'vat_stated' | 'vat_not_stated' | 'claims_issued_on_net';
  releases: RetentionRelease[];
}

export interface RetentionReleaseRequest {
  event: RetentionReleaseRowEvent;
  /** For an event the rule gives no percentage for, or a figure agreed by hand. */
  amount?: string | number;
  open_items_value?: string | number;
  released_on?: string;
  document_ids?: string[];
  notes?: string;
}

export function getRetentionSummary(contractId: string): Promise<RetentionSummary> {
  return apiGet<RetentionSummary>(
    `/v1/contracts/contracts/${encodeURIComponent(contractId)}/retention`,
  );
}

/** What a release would pay; writes nothing. */
export function previewRetentionRelease(
  contractId: string,
  data: RetentionReleaseRequest,
): Promise<RetentionReleasePreview> {
  return apiPost<RetentionReleasePreview>(
    `/v1/contracts/contracts/${encodeURIComponent(contractId)}/retention/releases/preview`,
    data,
  );
}

/** Propose a release. It pays nothing until it is approved and billed. */
export function createRetentionRelease(
  contractId: string,
  data: RetentionReleaseRequest,
): Promise<RetentionRelease> {
  return apiPost<RetentionRelease>(
    `/v1/contracts/contracts/${encodeURIComponent(contractId)}/retention/releases`,
    data,
  );
}

export function approveRetentionRelease(
  releaseId: string,
  documentIds: string[] = [],
): Promise<RetentionRelease> {
  return apiPost<RetentionRelease>(
    `/v1/contracts/retention-releases/${encodeURIComponent(releaseId)}/approve`,
    { document_ids: documentIds },
  );
}

/** Bill an approved release on a draft or submitted claim of the contract. */
export function billRetentionRelease(
  releaseId: string,
  progressClaimId: string,
): Promise<RetentionRelease> {
  return apiPost<RetentionRelease>(
    `/v1/contracts/retention-releases/${encodeURIComponent(releaseId)}/bill`,
    { progress_claim_id: progressClaimId },
  );
}

export function voidRetentionRelease(releaseId: string): Promise<RetentionRelease> {
  return apiPost<RetentionRelease>(
    `/v1/contracts/retention-releases/${encodeURIComponent(releaseId)}/void`,
    {},
  );
}

/** Work a draft or submitted claim's retention out again from its policy. */
export function recalculateClaimRetention(claimId: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(
    `/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/retention/recalculate`,
    {},
  );
}

/**
 * The documents registered against a contract. A release is approved against
 * these: the certificate of substantial completion, the affidavits, the
 * surety's consent and the final waivers each sit here under their own role.
 */
export interface ContractDocument {
  id: string;
  contract_id: string;
  document_id?: string | null;
  doc_role: string;
  title: string;
  version: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export function listContractDocuments(
  contractId: string,
  docRole?: string,
): Promise<ContractDocument[]> {
  const qs = docRole ? `?doc_role=${encodeURIComponent(docRole)}` : '';
  return apiGet<ContractDocument[]>(
    `/v1/contracts/contracts/${encodeURIComponent(contractId)}/documents${qs}`,
  );
}

export function createContractDocument(
  contractId: string,
  data: { doc_role: string; title: string; version?: string },
): Promise<ContractDocument> {
  return apiPost<ContractDocument>(
    `/v1/contracts/contracts/${encodeURIComponent(contractId)}/documents`,
    { contract_id: contractId, ...data },
  );
}

/* ── Fee structure ────────────────────────────────────────────────────── */

export function getFeeStructure(feeId: string): Promise<FeeStructureItem> {
  return apiGet<FeeStructureItem>(`/v1/contracts/fee-structures/${feeId}`);
}

/* ── Gainshare ────────────────────────────────────────────────────────── */

export function getGainshareConfig(configId: string): Promise<GainshareConfigurationItem> {
  return apiGet<GainshareConfigurationItem>(
    `/v1/contracts/gainshare-configurations/${configId}`,
  );
}

/* ── LD clauses ───────────────────────────────────────────────────────── */

export function getLDClause(ldId: string): Promise<LDClauseItem> {
  return apiGet<LDClauseItem>(`/v1/contracts/ld-clauses/${ldId}`);
}

/* ── Final accounts ───────────────────────────────────────────────────── */

export function getFinalAccount(accountId: string): Promise<FinalAccountItem> {
  return apiGet<FinalAccountItem>(`/v1/contracts/final-accounts/${accountId}`);
}

export function createFinalAccount(
  data: FinalAccountCreatePayload,
): Promise<FinalAccountItem> {
  return apiPost<FinalAccountItem>('/v1/contracts/final-accounts/', data);
}

export function closeContract(
  contractId: string,
  data: FinalAccountCreatePayload,
): Promise<FinalAccountItem> {
  return apiPost<FinalAccountItem>(
    `/v1/contracts/contracts/${contractId}/close`,
    { ...data, contract_id: contractId },
  );
}

/* ── Type configurations ──────────────────────────────────────────────── */

export function listTypeConfigurations(): Promise<ContractTypeConfiguration[]> {
  return safeGetList<ContractTypeConfiguration>('/v1/contracts/type-configurations/');
}

/* ── Clone (deep-copy a contract into draft) ──────────────────────────── */

export interface ContractClonePayload {
  new_code: string;
  new_title?: string | null;
  target_project_id?: string | null;
  include_lines?: boolean;
  copy_subconfigs?: boolean;
}

export function cloneContract(
  contractId: string,
  data: ContractClonePayload,
): Promise<ContractItem> {
  return apiPost<ContractItem>(
    `/v1/contracts/contracts/${contractId}/clone`,
    data,
  );
}

export interface ContractSplitPayload {
  new_code: string;
  new_title?: string | null;
  line_ids: string[];
}

/** Carve a draft subcontract out of a client contract (needs contracts.split). */
export function splitContract(
  contractId: string,
  data: ContractSplitPayload,
): Promise<ContractItem> {
  return apiPost<ContractItem>(
    `/v1/contracts/contracts/${contractId}/split`,
    data,
  );
}

/* ── Clause templates (FIDIC / JCT / NEC / AIA / ConsensusDocs) ───────── */

/**
 * One row of the catalogue, from either half of the namespace.
 *
 * `source` says which half: `builtin` are the standard forms the platform
 * ships as constants, `authored` are the tenant's own versioned paper.
 * `editable` is the answer to "may the pencil be drawn", which is false for
 * both a built-in and a published version. `version` is 0 for a built-in
 * rather than null, so sorting on it never has to branch on the type.
 */
export interface ClauseTemplate {
  code: string;
  name: string;
  family: string;
  description?: string;
  retention_release_event: string;
  clause_count: number;
  source: 'builtin' | 'authored';
  editable: boolean;
  version: number;
  status: TemplateStatus;
  derived_from_builtin?: string | null;
  template_id?: string | null;
}

export type TemplateStatus = 'draft' | 'published' | 'archived';
export type ClauseRiskLevel = 'none' | 'low' | 'medium' | 'high';

export interface TemplateClause {
  id?: string | null;
  number: string;
  title: string;
  body: string;
  sort_order: number;
  risk_level: ClauseRiskLevel;
  risk_note: string;
  is_optional: boolean;
}

/** One template version. Built-ins answer in this shape too, at version 0. */
export interface ClauseTemplateDetail extends ClauseTemplate {
  id?: string | null;
  lineage_id?: string | null;
  published_at?: string | null;
  published_by?: string | null;
  clauses: TemplateClause[];
}

export interface ClauseTemplateCreatePayload {
  code: string;
  name: string;
  family?: string;
  description?: string;
  retention_release_event?: RetentionReleaseEvent;
  clauses?: TemplateClause[];
}

export interface ClauseTemplateUpdatePayload {
  name?: string;
  family?: string;
  description?: string;
  retention_release_event?: RetentionReleaseEvent;
}

export function listClauseTemplates(): Promise<ClauseTemplate[]> {
  return safeGetList<ClauseTemplate>('/v1/contracts/contract-templates/');
}

export function getClauseTemplate(
  code: string,
  version?: number,
): Promise<ClauseTemplateDetail> {
  const q = version === undefined ? '' : `?version=${version}`;
  return apiGet<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}${q}`,
  );
}

/**
 * One entry of a version history. Deliberately narrower than ClauseTemplate:
 * a built-in answers here with a single frozen row that carries no family and
 * no clause count, so one history screen serves both halves of the catalogue.
 */
export interface TemplateVersionRow {
  code: string;
  version: number;
  status: TemplateStatus;
  name: string;
  source: 'builtin' | 'authored';
  editable: boolean;
  published_at?: string | null;
  published_by?: string | null;
}

export function listClauseTemplateVersions(
  code: string,
): Promise<TemplateVersionRow[]> {
  return safeGetList<TemplateVersionRow>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions`,
  );
}

export function createClauseTemplate(
  data: ClauseTemplateCreatePayload,
): Promise<ClauseTemplateDetail> {
  return apiPost<ClauseTemplateDetail>('/v1/contracts/contract-templates/', data);
}

export function forkClauseTemplate(
  code: string,
  data: { new_code: string; new_name?: string | null },
): Promise<ClauseTemplateDetail> {
  return apiPost<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/fork`,
    data,
  );
}

export function updateClauseTemplate(
  code: string,
  version: number,
  data: ClauseTemplateUpdatePayload,
): Promise<ClauseTemplateDetail> {
  return apiPatch<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions/${version}`,
    data,
  );
}

/**
 * Replace the whole clause set of a draft.
 *
 * Whole-set rather than per-clause because numbering and order are one
 * document: renumbering 14.3 to 14.4 while 14.4 still exists is a legal edit
 * of the document and an illegal sequence of row updates.
 */
export function setClauseTemplateClauses(
  code: string,
  version: number,
  clauses: TemplateClause[],
): Promise<ClauseTemplateDetail> {
  return apiPut<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions/${version}/clauses`,
    { clauses },
  );
}

export function publishClauseTemplate(
  code: string,
  version: number,
): Promise<ClauseTemplateDetail> {
  return apiPost<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions/${version}/publish`,
    {},
  );
}

/** Open version N+1 as a draft. This is what editing published paper means. */
export function openNextClauseTemplateVersion(
  code: string,
): Promise<ClauseTemplateDetail> {
  return apiPost<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions`,
    {},
  );
}

export function archiveClauseTemplateVersion(
  code: string,
  version: number,
): Promise<ClauseTemplateDetail> {
  return apiPost<ClauseTemplateDetail>(
    `/v1/contracts/contract-templates/${encodeURIComponent(code)}/versions/${version}/archive`,
    {},
  );
}

/* ── Compliance gate (Item #27) ───────────────────────────────────────── */

export interface ComplianceViolation {
  rule_id: string;
  rule_name: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  element_ref: string | null;
  /** What a person calls the line or contract ``element_ref`` points at. */
  element_label?: string | null;
  suggestion: string | null;
}

export interface ComplianceGateReport {
  contract_id: string;
  contract_status: ContractStatus;
  rule_packs: string[];
  rule_sets: string[];
  status: 'passed' | 'warnings' | 'errors' | 'skipped';
  score: number | null;
  blocked: boolean;
  counts: { errors: number; warnings: number; passed: number };
  errors: ComplianceViolation[];
  warnings: ComplianceViolation[];
}

/** Shape of the structured 422 body returned when the sign gate blocks. */
export interface ComplianceGateError {
  error: 'compliance_gate_failed';
  message: string;
  rule_packs: string[];
  rule_sets: string[];
  status: 'passed' | 'warnings' | 'errors' | 'skipped';
  score: number | null;
  counts: { errors: number; warnings: number; passed: number };
  errors: ComplianceViolation[];
  warnings: ComplianceViolation[];
}

export interface ComplianceRulePack {
  id: string;
  name: string;
  description?: string;
  jurisdiction: string | null;
  enforced_workflows: string[];
  rule_sets: string[];
}

/** Read-only preview of the compliance gate (does not transition the contract). */
export function previewComplianceGate(
  contractId: string,
): Promise<ComplianceGateReport> {
  return apiGet<ComplianceGateReport>(
    `/v1/contracts/contracts/${contractId}/compliance-gate`,
  );
}

/** List the jurisdiction compliance rule-pack catalogue. */
export function listComplianceRulePacks(): Promise<ComplianceRulePack[]> {
  return safeGetList<ComplianceRulePack>('/v1/contracts/compliance-rule-packs/');
}

/**
 * Narrow a thrown {@link ApiError} body to a {@link ComplianceGateError}.
 *
 * The sign endpoint returns HTTP 422 with this structured detail when the
 * compliance gate blocks. Returns the parsed detail or `null` when the error
 * is something else (so the caller can fall back to a plain toast).
 */
export function asComplianceGateError(err: unknown): ComplianceGateError | null {
  if (!err || typeof err !== 'object') return null;
  const body = (err as { body?: unknown }).body;
  const detail =
    body && typeof body === 'object'
      ? (body as { detail?: unknown }).detail
      : undefined;
  if (
    detail &&
    typeof detail === 'object' &&
    (detail as { error?: unknown }).error === 'compliance_gate_failed'
  ) {
    return detail as ComplianceGateError;
  }
  return null;
}

/* ── AIA G702/G703 payment applications (US/CA/AU only) ───────────────── */
//
// These mirror the backend AIAApplicationResponse / AIAG702Summary /
// AIAG703Line / AIACertification schemas. The endpoints are country-gated on
// the server (404 for non-US/CA/AU projects), and the UI is additionally gated
// off project.is_aia_eligible so it never renders elsewhere.

export interface AIAG703Line {
  line_number: number;
  item_number: string;
  description: string;
  /** Null on the row for money no schedule line carries, and so are the
   *  percent and the balance: there is nothing to measure them against. */
  scheduled_value: string | null;
  previous_value: string;
  this_period_value: string;
  materials_stored: string;
  total_completed_stored: string;
  percent_complete: string | null;
  balance_to_finish: string | null;
  retainage: string;
  /** Column I split the way G702 lines 5a and 5b split it. */
  retainage_completed_work?: string;
  retainage_stored_materials?: string;
}

export interface AIAG702Summary {
  original_contract_sum: string;
  change_orders_net: string;
  contract_sum_to_date: string;
  total_completed_stored: string;
  retainage: string;
  /** Line 5a, retainage on completed work, and 5b, on stored material. */
  retainage_completed_work?: string;
  retainage_stored_materials?: string;
  total_earned_less_retainage: string;
  previous_certificates_total: string;
  /** "reconstructed" while line 7 is rebuilt from the prior claims' stored totals. */
  previous_certificates_basis?: string | null;
  current_payment_due: string;
  balance_to_finish: string;
}

export interface AIACertification {
  /** Who certified the claim and on which day. Null until it is certified. */
  certified_at?: string | null;
  certified_by?: string | null;
  architect_certified_at?: string | null;
  architect_certified_by?: string | null;
  owner_certified_at?: string | null;
  owner_certified_by?: string | null;
  certified_amount?: string | null;
}

export interface AIAApplication {
  claim_id: string;
  contract_id: string;
  project_id: string;
  application_number: string;
  period_start?: string | null;
  period_end?: string | null;
  claim_date?: string | null;
  currency: string;
  claim_status: ClaimStatus;
  retainage_percent: string;
  summary: AIAG702Summary;
  lines: AIAG703Line[];
  certification: AIACertification;
}

/**
 * Fetch the AIA G702 summary + G703 continuation for a progress claim.
 *
 * The backend raises 404 for non-US/CA/AU projects, so callers must only hit
 * this when {@link Project.is_aia_eligible} is true.
 */
export function getAiaApplication(claimId: string): Promise<AIAApplication> {
  return apiGet<AIAApplication>(
    `/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/aia-application`,
  );
}

/** Shared claim figures; this endpoint does not select a regional legal form. */
export type PaymentApplication = AIAApplication;

export function getPaymentApplication(claimId: string): Promise<PaymentApplication> {
  return apiGet<PaymentApplication>(
    `/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/payment-application`,
  );
}

/**
 * Download the G702/G703 application as a PDF or as a workbook.
 *
 * Mirrors the blob-download pattern used by the BOQ / Daily-Diary exports:
 * fetch with the stored bearer token, then stream the response to a file.
 */
export async function downloadAiaApplication(
  claimId: string,
  format: 'pdf' | 'xlsx',
  applicationNumber?: string,
): Promise<void> {
  const token = getAuthToken();
  // A raw fetch carries the browser's language, not the interface's: ask for the interface's.
  const lang = activeLanguageTag();
  const query = lang ? `?locale=${encodeURIComponent(lang)}` : '';
  const res = await fetch(
    `/api/v1/contracts/progress-claims/${encodeURIComponent(claimId)}/aia-application/${format}${query}`,
    { headers: token ? { Authorization: `Bearer ${token}` } : {} },
  );
  if (!res.ok) {
    let message = `Export failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) message = String(body.detail);
    } catch {
      // Non-JSON error body — keep the status-code message.
    }
    throw new Error(message);
  }
  const blob = await res.blob();
  triggerDownload(blob, `AIA_G702_${applicationNumber || claimId}.${format}`);
}

/* ── Contract analytics (detail-view panels) ──────────────────────────── */
//
// Four read-only analytics endpoints that hang off a single contract. All are
// GET, permission `contracts.read`, path param `contract_id`. They mirror the
// backend shapes in contracts/router.py and contracts/service.py exactly. Money
// is a decimal STRING on the wire (the SoV router coerces Decimals to strings);
// we type money as `number | string` for parity with ContractItem and coerce at
// the call site.

/** One Schedule-of-Values line's billed-vs-earned-vs-paid position. */
export interface SovStatusLine {
  scheduled: number | string;
  billed: number | string;
  earned: number | string;
  paid: number | string;
  retained: number | string;
  net_paid: number | string;
  /** Earned / scheduled × 100, already rounded server-side (a plain number). */
  percent_complete: number;
}

/** Totals row for the SoV status table. Note: no `net_paid` at the total level. */
export interface SovStatusTotals {
  scheduled: number | string;
  billed: number | string;
  earned: number | string;
  paid: number | string;
  retained: number | string;
  percent_complete: number;
}

export interface SovStatusResponse {
  /** Keyed by contract-line id (UUID string), in contract-line order. */
  by_line: Record<string, SovStatusLine>;
  totals: SovStatusTotals;
}

/** Per-line scheduled/billed/earned/paid + totals for a contract's SoV. */
export function getSovStatus(contractId: string): Promise<SovStatusResponse> {
  return apiGet<SovStatusResponse>(
    `/v1/contracts/contracts/${contractId}/sov-status`,
  );
}

/** One approved change that moved the contract sum and has no SoV line yet. */
export interface SovReconcileItem {
  source_key: string;
  source_kind: 'change_order' | 'variation_order';
  source_id: string;
  source_code: string;
  title: string;
  amount: string;
  currency: string;
  approved_on: string | null;
  /**
   * How the amount is split over the schedule: one pooled new line, the
   * items as priced, pro rata to the items, or the items plus a balance line.
   * Absent on a set-aside change.
   */
  allocation_method?: 'pooled' | 'itemized' | 'pro_rata' | 'itemized_with_balance';
  /** Where each part of the amount lands, the same split the apply posts. */
  allocation?: SovReconcileAllocationRow[];
}

/** One share of a change: a line it moves in place, or a line it adds. */
export interface SovReconcileAllocationRow {
  /** Null for the change's own new line. */
  contract_line_id: string | null;
  code: string;
  description: string;
  delta: string;
  /**
   * new_line: the change's own line; linked_line: a new line beside the one
   * it adjusts (a measured line the change does not divide into whole
   * units); lump_sum / quantity: the line itself moves.
   */
  placement: 'new_line' | 'linked_line' | 'lump_sum' | 'quantity';
  total_before: string | null;
  total_after: string | null;
}

export interface SovReconcilePreview {
  contract_id: string;
  contract_status: string;
  can_apply: boolean;
  currency: string;
  contract_sum: string;
  scheduled_total: string;
  scheduled_total_after: string;
  items: SovReconcileItem[];
  /** Changes a person set aside as already on the schedule of values. */
  excluded?: SovReconcileExcludedItem[];
  /** Set on the apply response only. */
  posted?: number;
}

/** A change set aside from the reconcile, with who did it and why. */
export interface SovReconcileExcludedItem extends SovReconcileItem {
  excluded_by: string | null;
  excluded_at: string | null;
  reason: string;
}

/** Changes approved before they reached the schedule of values. */
export function getSovReconcilePreview(contractId: string): Promise<SovReconcilePreview> {
  return apiGet<SovReconcilePreview>(
    `/v1/contracts/contracts/${contractId}/sov/reconcile-change-orders`,
  );
}

/** Post the ticked changes; 409 when one of them is no longer on offer. */
export function applySovReconcile(
  contractId: string,
  sourceKeys: string[],
): Promise<SovReconcilePreview> {
  return apiPost<SovReconcilePreview>(
    `/v1/contracts/contracts/${contractId}/sov/reconcile-change-orders`,
    { source_keys: sourceKeys },
  );
}

/** Set a change aside as already on the schedule of values, or take that back. */
export function setSovReconcileExclusion(
  contractId: string,
  sourceKey: string,
  excluded: boolean,
  reason = '',
): Promise<SovReconcilePreview> {
  return apiPost<SovReconcilePreview>(
    `/v1/contracts/contracts/${contractId}/sov/reconcile-change-orders/exclusions`,
    { source_key: sourceKey, excluded, reason },
  );
}

/** One finding from the contracts completeness rule set (parties/security/EOT). */
export interface CompletenessFinding {
  rule_id: string;
  rule_name: string;
  severity: 'error' | 'warning' | 'info';
  passed: boolean;
  message: string;
  element_ref: string | null;
  suggestion: string | null;
}

/** Overall validation status (mirrors backend ValidationStatus enum). */
export type CompletenessStatus =
  | 'passed'
  | 'warnings'
  | 'errors'
  | 'info'
  | 'skipped'
  | 'unsupported';

export interface CompletenessReport {
  contract_id: string;
  status: CompletenessStatus;
  score: number | null;
  summary: {
    id?: string | null;
    status: string;
    score: number | null;
    counts: {
      total: number;
      passed: number;
      errors: number;
      warnings: number;
      infos: number;
      engine_errors: number;
    };
    rule_sets?: string[];
    supported_rule_sets?: string[];
    unsupported_rule_sets?: string[];
    duration_ms?: number;
  };
  errors: CompletenessFinding[];
  warnings: CompletenessFinding[];
}

/** Run the contracts rule set over a contract for a traffic-light panel. */
export function getContractCompleteness(
  contractId: string,
): Promise<CompletenessReport> {
  return apiGet<CompletenessReport>(
    `/v1/contracts/contracts/${contractId}/completeness`,
  );
}

/** Aggregate extension-of-time exposure for a contract. */
export interface EotSummary {
  contract_id: string;
  claims_count: number;
  pending_count: number;
  decided_count: number;
  total_days_claimed: number;
  total_days_granted: number;
  /** ISO date of the latest revised completion date, or null when none set. */
  latest_revised_completion_date: string | null;
}

export function getEotSummary(contractId: string): Promise<EotSummary> {
  return apiGet<EotSummary>(
    `/v1/contracts/contracts/${contractId}/eot-summary`,
  );
}

export type FinalAccountCheckStatus = 'pass' | 'fail' | 'not_applicable';

/** One close-out condition in the final-account readiness checklist. */
export interface FinalAccountCheckItem {
  /** Stable identifier, e.g. `progress_claims_settled` (safe for i18n wiring). */
  key: string;
  status: FinalAccountCheckStatus;
  reason: string;
  based_on: Record<string, string>;
}

export interface FinalAccountChecklist {
  contract_id: string;
  ready: boolean;
  /** Passed / applicable × 100 (a Decimal on the wire; coerce with toNum). */
  completion_percent: number | string;
  passed_count: number;
  applicable_count: number;
  total_count: number;
  items: FinalAccountCheckItem[];
}

/** Close-out readiness checklist for a contract. */
export function getFinalAccountChecklist(
  contractId: string,
): Promise<FinalAccountChecklist> {
  return apiGet<FinalAccountChecklist>(
    `/v1/contracts/contracts/${contractId}/final-account-checklist`,
  );
}

/* ── Gain-share preview (GMP target-cost) ─────────────────────────────── */
//
// GET /contracts/{id}/gainshare-preview?actual_cost=… returns the gain / pain
// split for a hypothetical out-turn cost. It is only valid for GMP contracts
// (400 otherwise) and needs a gain-share configuration (404 otherwise). Money
// fields are Decimal on the wire (typed number | string; coerce with toNum).
// Note: the response carries no currency, so callers pass the contract's.

/** GMP gain / pain split computed for a given out-turn cost. */
export interface GainshareCalculation {
  actual_cost: number | string;
  target_cost: number | string;
  gmp_cap: number | string;
  /** Under-run below target, shared between owner and contractor. */
  savings: number | string;
  owner_share: number | string;
  contractor_share: number | string;
  /** Over-run above target. */
  overrun: number | string;
  /** Who carries the over-run, e.g. `contractor` / `owner` / `shared`. */
  overrun_responsibility: string;
}

/** Preview the gain / pain split for a GMP contract at a given out-turn cost. */
export function getGainsharePreview(
  contractId: string,
  actualCost: number | string,
): Promise<GainshareCalculation> {
  const qs = new URLSearchParams({ actual_cost: String(actualCost) });
  return apiGet<GainshareCalculation>(
    `/v1/contracts/contracts/${contractId}/gainshare-preview?${qs.toString()}`,
  );
}

/* ── Security / bonds coverage ────────────────────────────────────────── */

/** Bonds / guarantees / insurance held against a contract, summarised. */
export interface SecurityCoverage {
  contract_id: string;
  currency: string;
  /** Total securities recorded, in any status. */
  count: number;
  /** How many are currently `active`. */
  active_count: number;
  /** Sum of active security amounts (Decimal on the wire; coerce with toNum). */
  total_active_amount: number | string;
  /** Count of securities per status, e.g. `{ required: 1, active: 2 }`. */
  by_status: Record<string, number>;
  /** Distinct security types among the active ones, sorted. */
  active_types: string[];
}

/** Summary of bonds / guarantees / insurance held on a contract. */
export function getSecurityCoverage(
  contractId: string,
): Promise<SecurityCoverage> {
  return apiGet<SecurityCoverage>(
    `/v1/contracts/contracts/${contractId}/security-coverage`,
  );
}

/* ── Security register (the rows behind the coverage summary) ─────────── */

/**
 * The instruments a contract can be secured with, ordered the way a commercial
 * manager reads them: the bonds, then the guarantees, then the insurance lines.
 * Mirrors SECURITY_TYPES in the module's schemas; a value outside this list is
 * refused by the API rather than stored.
 */
export const CONTRACT_SECURITY_TYPES = [
  'performance_bond',
  'payment_bond',
  'payment_performance_bond',
  'advance_payment_bond',
  'retention_bond',
  'parent_company_guarantee',
  'bank_guarantee',
  'insurance_pl',
  'insurance_car',
  'insurance_pi',
  'other',
] as const;

export type ContractSecurityType = (typeof CONTRACT_SECURITY_TYPES)[number];

/**
 * The life of one instrument, from the clause that demands it to the day it is
 * given back or called. Mirrors SECURITY_STATUSES in the module's schemas.
 */
export const CONTRACT_SECURITY_STATUSES = [
  'required',
  'received',
  'active',
  'expired',
  'released',
  'claimed',
] as const;

export type ContractSecurityStatus =
  (typeof CONTRACT_SECURITY_STATUSES)[number];

export interface ContractSecurity {
  id: string;
  contract_id: string;
  security_type: string;
  /** The instrument's own number, as the issuer wrote it. */
  reference: string | null;
  /** The issuer: the bank, surety or insurer standing behind the instrument. */
  provider_name: string;
  /** Face value. Decimal on the wire, so keep the string when round-tripping. */
  amount: number | string;
  /** Bond for both payment and performance only: the cover per kind, null for the face value. */
  performance_cover?: string | null;
  payment_cover?: string | null;
  /** Per row, not per contract: a bond can be issued in another currency. */
  currency: string;
  /** Decimal on the wire; null when the row was entered as a flat sum. */
  percent_of_contract: number | string | null;
  /** ISO YYYY-MM-DD, or null when the instrument has no stated start. */
  valid_from: string | null;
  /** ISO YYYY-MM-DD expiry, or null when it is open-ended. */
  valid_to: string | null;
  status: string;
  document_id: string | null;
  notes: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/**
 * Money and percent are typed `string` on the way in, never `number`. They are
 * Decimal columns and the wire form is the exact text that was typed; parsing
 * to a float here would send back a figure nobody entered. The date fields take
 * `YYYY-MM-DD` only — the schema rejects an empty string, so an unknown date is
 * omitted rather than blanked.
 */
export interface ContractSecurityCreate {
  contract_id: string;
  security_type: string;
  reference?: string | null;
  provider_name?: string;
  amount?: string;
  currency?: string;
  percent_of_contract?: string;
  valid_from?: string;
  valid_to?: string;
  status?: string;
  document_id?: string | null;
  notes?: string | null;
  performance_cover?: string;
  payment_cover?: string;
}

/**
 * PATCH body. Only the keys present are touched, and note the asymmetry the
 * service imposes: it drops nulls before writing, so a field cannot be cleared
 * by sending null. An empty string does clear the free-text fields; the dated
 * and numeric ones have no clear operation at all.
 */
export interface ContractSecurityUpdate {
  security_type?: string;
  reference?: string;
  provider_name?: string;
  amount?: string;
  currency?: string;
  percent_of_contract?: string;
  valid_from?: string;
  valid_to?: string;
  status?: string;
  document_id?: string | null;
  notes?: string;
}

/** Every bond, guarantee and insurance line recorded against a contract. */
export function listContractSecurities(
  contractId: string,
): Promise<ContractSecurity[]> {
  return apiGet<ContractSecurity[]>(
    `/v1/contracts/contracts/${contractId}/securities`,
  );
}

export function createContractSecurity(
  contractId: string,
  body: ContractSecurityCreate,
): Promise<ContractSecurity> {
  return apiPost<ContractSecurity>(
    `/v1/contracts/contracts/${contractId}/securities`,
    body,
  );
}

/**
 * Securities are addressed by their own id, not through the contract. Note the
 * doubled segment, as with the party register: the module router is mounted at
 * /v1/contracts and the route itself is /contracts/securities/{id}, so both
 * belong in the path.
 */
export function updateContractSecurity(
  securityId: string,
  body: ContractSecurityUpdate,
): Promise<ContractSecurity> {
  return apiPatch<ContractSecurity>(
    `/v1/contracts/contracts/securities/${securityId}`,
    body,
  );
}

export function deleteContractSecurity(securityId: string): Promise<void> {
  return apiDelete(`/v1/contracts/contracts/securities/${securityId}`);
}

/* ── Milestone payment schedule ───────────────────────────────────────── */

/** One resolved milestone in the payment schedule. */
export interface MilestoneScheduleItem {
  id: string;
  code: string;
  name: string;
  /** ISO date the milestone is planned for, or null when unscheduled. */
  planned_date: string | null;
  /** What releases the milestone, e.g. `date` / `completion` / `approval`. */
  trigger: string;
  /** One of `pending` / `reached` / `invoiced` / `paid`. */
  status: string;
  /** Resolved milestone value (Decimal on the wire; coerce with toNum). */
  value: number | string;
}

export interface MilestoneSchedule {
  contract_id: string;
  currency: string;
  count: number;
  /** Total scheduled milestone value (Decimal on the wire; coerce with toNum). */
  scheduled_value: number | string;
  milestones: MilestoneScheduleItem[];
}

/** Resolve each milestone's value and the total scheduled milestone value. */
export function getMilestoneSchedule(
  contractId: string,
): Promise<MilestoneSchedule> {
  return apiGet<MilestoneSchedule>(
    `/v1/contracts/contracts/${contractId}/milestone-schedule`,
  );
}

/* ── Payment plan: instalments that follow the schedule ───────────────── */

/** What an instalment is for. The statutory deposit limits read `deposit`. */
export const MILESTONE_KINDS = ['deposit', 'progress', 'final'] as const;
export type MilestoneKind = (typeof MILESTONE_KINDS)[number];

/** What makes an instalment payable. Only `date` ignores the schedule. */
export const MILESTONE_TRIGGERS = ['date', 'completion', 'approval'] as const;
export type MilestoneTrigger = (typeof MILESTONE_TRIGGERS)[number];

export type MilestoneStatus = 'pending' | 'reached' | 'invoiced' | 'paid';

/**
 * How an instalment reads to the client, decided by the server. The UI never
 * works out `overdue` itself: the server knows the payment terms and today.
 */
export type PaymentPlanClientStatus = 'upcoming' | 'due' | 'invoiced' | 'paid' | 'overdue';

/** One contract milestone as stored (mirror of ContractMilestoneResponse). */
export interface ContractMilestone {
  id: string;
  contract_id: string;
  code: string;
  name: string;
  planned_date: string | null;
  value: number | string | null;
  percent_of_contract: number | string | null;
  trigger: MilestoneTrigger | string;
  status: MilestoneStatus | string;
  kind: MilestoneKind | string;
  activity_id: string | null;
  schedule_id: string | null;
  lag_days: number;
  payment_terms_days: number | null;
  forecast_reached_date: string | null;
  forecast_due_date: string | null;
  reached_at: string | null;
  client_visible: boolean;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** One instalment as the plan reads today, with its live forecast. */
export interface PaymentPlanLine extends ContractMilestone {
  forecast_at: string | null;
  /** When the instalment would fall due on the contract's own date; the baseline the forecast moved from. */
  planned_due_date?: string | null;
  /** Resolved amount (Decimal on the wire). */
  amount: number | string;
  activity_name: string | null;
  /** The linked activity no longer exists; the line falls back to its date. */
  activity_missing: boolean;
  client_status: PaymentPlanClientStatus | string;
  /** Days the forecast moved against the contract's own date; null when either is unknown. */
  days_moved: number | null;
  claim_id: string | null;
  claim_status: string | null;
}

/** A failed `payment_plan` rule. `message` is worded by the server. */
export interface PaymentPlanFinding {
  rule_id: string;
  severity: string;
  message: string;
  element_ref: string | null;
  suggestion: string | null;
  details: Record<string, string>;
}

export interface PaymentPlan {
  contract_id: string;
  currency: string;
  contract_total: number | string;
  scheduled_total: number | string;
  percent_scheduled: number | string | null;
  default_payment_terms_days: number | null;
  lines: PaymentPlanLine[];
  findings: PaymentPlanFinding[];
}

export interface ContractMilestoneCreate {
  contract_id: string;
  code?: string;
  name: string;
  planned_date?: string | null;
  value?: string | null;
  percent_of_contract?: string | null;
  trigger?: MilestoneTrigger;
  status?: MilestoneStatus;
  kind?: MilestoneKind;
  lag_days?: number;
  payment_terms_days?: number | null;
  client_visible?: boolean;
}

/**
 * The service drops nulls before it writes, so a null here leaves the stored
 * value alone. The schedule link has its own route for exactly that reason.
 */
export type ContractMilestoneUpdate = Partial<Omit<ContractMilestoneCreate, 'contract_id'>>;

/** Codes the link route returns beside the milestone. */
export type MilestoneLinkWarning = 'date_trigger_ignores_schedule';

export interface ContractMilestoneLinkResult extends ContractMilestone {
  warnings: (MilestoneLinkWarning | string)[];
}

export function paymentPlanKey(contractId: string) {
  return ['contracts', 'payment-plan', contractId] as const;
}

export function getPaymentPlan(contractId: string): Promise<PaymentPlan> {
  return apiGet<PaymentPlan>(`/v1/contracts/contracts/${contractId}/payment-plan`);
}

export function createContractMilestone(
  contractId: string,
  body: ContractMilestoneCreate,
): Promise<ContractMilestone> {
  return apiPost<ContractMilestone>(`/v1/contracts/contracts/${contractId}/milestones`, body);
}

export function updateContractMilestone(
  milestoneId: string,
  body: ContractMilestoneUpdate,
): Promise<ContractMilestone> {
  return apiPatch<ContractMilestone>(`/v1/contracts/contracts/milestones/${milestoneId}`, body);
}

export function deleteContractMilestone(milestoneId: string): Promise<void> {
  return apiDelete(`/v1/contracts/contracts/milestones/${milestoneId}`);
}

/** Link an instalment to a schedule activity, or unlink it with `null`. */
export function linkMilestoneActivity(
  milestoneId: string,
  activityId: string | null,
): Promise<ContractMilestoneLinkResult> {
  return apiPut<ContractMilestoneLinkResult>(
    `/v1/contracts/contracts/milestones/${milestoneId}/activity`,
    { activity_id: activityId },
  );
}

/** Raise the draft claim for a reached instalment. Nothing is submitted. */
export function raiseMilestoneClaim(milestoneId: string): Promise<ProgressClaimItem> {
  return apiPost<ProgressClaimItem>(
    `/v1/contracts/contracts/milestones/${milestoneId}/raise-claim`,
    {},
  );
}

/** A schedule activity an instalment can follow. */
export interface ScheduleMilestoneCandidate {
  id: string;
  name: string;
  wbs_code: string;
  end_date: string | null;
  schedule_id: string;
  schedule_name: string;
  /** A milestone type in the schedule; anything else is offered only when already linked. */
  is_milestone: boolean;
}

/** The schedule's own milestone types (schedule/milestone_events.py MILESTONE_ACTIVITY_TYPES). */
const MILESTONE_ACTIVITY_TYPES: ReadonlySet<string> = new Set([
  'milestone',
  'start_milestone',
  'finish_milestone',
]);

interface ScheduleListPage {
  items: { id: string; name: string }[];
  total: number;
}

interface ScheduleActivityPage {
  items: {
    id: string;
    name: string;
    wbs_code?: string | null;
    end_date?: string | null;
    activity_type?: string | null;
  }[];
  total: number;
}

/**
 * The activities of a project's schedules an instalment can follow.
 *
 * Read from the schedule module's own list routes rather than a contracts
 * endpoint, so the picker shows what the schedule shows. The milestone test is
 * the one the link route enforces: the activity's type, not its duration.
 */
export async function listScheduleMilestoneCandidates(
  projectId: string,
): Promise<ScheduleMilestoneCandidate[]> {
  const schedules = await apiGet<ScheduleListPage>(
    `/v1/schedule/schedules/?project_id=${encodeURIComponent(projectId)}&limit=100`,
  );
  const pages = await Promise.all(
    schedules.items.map((s) =>
      apiGet<ScheduleActivityPage>(
        `/v1/schedule/schedules/${encodeURIComponent(s.id)}/activities/?limit=5000`,
      ).then((page) => ({ schedule: s, page })),
    ),
  );
  return pages.flatMap(({ schedule, page }) =>
    (page.items ?? []).map((a) => ({
      id: a.id,
      name: a.name,
      wbs_code: a.wbs_code ?? '',
      end_date: a.end_date ?? null,
      schedule_id: schedule.id,
      schedule_name: schedule.name,
      is_milestone: MILESTONE_ACTIVITY_TYPES.has(a.activity_type ?? ''),
    })),
  );
}

/* ── E-signature bridge ───────────────────────────────────────────────── */

/** One expected signatory on a session, derived from the party register. */
export interface ContractSignatory {
  name: string;
  role: string;
  required?: boolean;
  /** ERP user who signs this entry in-app; absent when someone else attests. */
  user_id?: string | null;
}

export interface SigningCertificate {
  document_content_hash: string;
  hash_algorithm: string;
  hash_covers: string;
  status: string;
  locked: boolean;
  signatures: {
    signatory_name: string;
    signatory_role: string;
    typed_name: string | null;
    method: string;
    status: string;
    signed_at: string | null;
    content_hash: string;
    valid: boolean;
    signer_ip: string | null;
  }[];
}

/** The named signer signs in-app: typed name plus explicit consent. */
export function signContractDocument(
  sessionId: string,
  body: { typed_name: string; consent: boolean; role?: string; content_hash?: string },
): Promise<unknown> {
  return apiPost(`/v1/signing/sessions/${sessionId}/sign`, body);
}

/** Download the signature certificate as a PDF appendix. */
export function downloadSigningCertificatePdf(sessionId: string): Promise<void> {
  return downloadRecordPdf(
    `/v1/signing/sessions/${encodeURIComponent(sessionId)}/certificate.pdf`,
    'en',
    'signature-certificate',
  );
}

export function fetchSigningCertificate(sessionId: string): Promise<SigningCertificate> {
  return apiGet<SigningCertificate>(`/v1/signing/sessions/${sessionId}/certificate`);
}

/**
 * A signing session opened against a contract.
 *
 * `content_hash_current` and `stale_signatories` are the two fields the screen
 * exists for. A contract can be edited while it is out for signature, and when
 * that happens everyone who already signed signed different paper. The flag
 * drives the banner, the names drive the list of who has to sign again.
 */
export interface ContractSigningSession {
  id: string;
  document_ref: string;
  document_content_hash: string;
  provider_capability: string;
  delivered_capability: string | null;
  status: string;
  signatory_map: ContractSignatory[];
  expires_at: string | null;
  created_at: string | null;
  content_hash_current: boolean;
  stale_signatories: string[];
  signed_roles: string[];
}

export interface ContractSigningSessionOpen {
  provider_capability?: string;
  expires_at?: string | null;
  /** Override the map derived from the contract's parties. Rarely needed. */
  signatories?: ContractSignatory[];
}

/**
 * Put the contract up for signature.
 *
 * Runs the compliance gate first, so this rejects with 422 on a contract that
 * would be blocked at activation. That is the point: finding out after every
 * party has signed is finding out too late.
 */
export function openContractSigningSession(
  contractId: string,
  body: ContractSigningSessionOpen = {},
): Promise<ContractSigningSession> {
  return apiPost<ContractSigningSession>(
    `/v1/contracts/contracts/${contractId}/signing-session`,
    body,
  );
}

/** Every session ever opened against this contract, newest first. */
export function listContractSigningSessions(
  contractId: string,
): Promise<ContractSigningSession[]> {
  return apiGet<ContractSigningSession[]>(
    `/v1/contracts/contracts/${contractId}/signing-sessions`,
  );
}

/**
 * Bring the contract's own status in line with its signing session.
 *
 * A partly signed contract stays in draft; a fully signed one is transitioned
 * to active through the normal path, gate and audit included.
 */
export function syncContractFromSigning(
  contractId: string,
): Promise<ContractItem> {
  return apiPost<ContractItem>(
    `/v1/contracts/contracts/${contractId}/signing-session/sync`,
    {},
  );
}

/* ── Party register ───────────────────────────────────────────────────── */

/**
 * The roles a party can hold on a contract, in the order a signature block
 * puts them. Mirrors PARTY_ROLES in the module's schemas; a value outside this
 * list is refused by the API rather than stored.
 */
export const CONTRACT_PARTY_ROLES = [
  'employer',
  'contractor',
  'subcontractor',
  'consultant',
  'architect',
  'engineer',
  'guarantor',
  'other',
] as const;

export type ContractPartyRole = (typeof CONTRACT_PARTY_ROLES)[number];

/**
 * The roles that are asked to sign. Kept in step with SIGNING_PARTY_ROLES on
 * the backend, which is what actually decides: this copy only lets the screen
 * say which rows matter before the server is asked.
 */
export const SIGNING_PARTY_ROLES: readonly ContractPartyRole[] = [
  'employer',
  'contractor',
  'subcontractor',
];

export interface ContractParty {
  id: string;
  contract_id: string;
  party_role: string;
  party_type: string;
  party_id: string | null;
  display_name: string;
  /**
   * The name resolved from the linked contact, subcontractor or user, which is
   * current where display_name is a copy taken when the row was written. Null
   * when there is no link or it no longer resolves, and the caller falls back
   * to display_name.
   */
  resolved_name: string | null;
  is_primary: boolean;
  contact_details: Record<string, unknown>;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ContractPartyCreate {
  contract_id: string;
  party_role: string;
  party_type?: string;
  party_id?: string | null;
  display_name: string;
  is_primary?: boolean;
}

/** The contract's parties, each with the live name resolved for it. */
export function listContractParties(
  contractId: string,
): Promise<ContractParty[]> {
  return apiGet<ContractParty[]>(
    `/v1/contracts/contracts/${contractId}/parties`,
  );
}

export function createContractParty(
  contractId: string,
  body: ContractPartyCreate,
): Promise<ContractParty> {
  return apiPost<ContractParty>(
    `/v1/contracts/contracts/${contractId}/parties`,
    body,
  );
}

/**
 * Parties are addressed by their own id, not through the contract. Note the
 * doubled segment: the module router is mounted at /v1/contracts and the route
 * itself is /contracts/parties/{id}, so both belong in the path. Dropping one
 * gives a 404 that looks like a missing row rather than a missing route.
 */
export function deleteContractParty(partyId: string): Promise<void> {
  return apiDelete(`/v1/contracts/contracts/parties/${partyId}`);
}

/* ── Back-compat aliases (old skeleton names) ─────────────────────────── */

export type Contract = ContractItem;
export type ProgressClaim = ProgressClaimItem;
export type FinalAccount = FinalAccountItem;
export type SoVLine = ContractLine;
