// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Payment breakdown client. Money and percents are decimal strings; only
// `applyBreakdown` writes.

import {
  ApiError,
  apiGet,
  apiPost,
  downloadWithAuth,
  fetchWithAuth,
} from '@/shared/lib/api';

export type ShareBasis = 'percent' | 'amount' | 'rest';
export type GroupBy = 'existing' | 'position' | 'section' | 'classification';

export interface BreakdownShare {
  /** A line id, or the key of a new line. */
  line: string;
  boq_position_id: string;
  basis: ShareBasis;
  value: string | null;
}

export interface BreakdownNewLine {
  key: string;
  code: string;
  description: string;
  scope_section?: string;
  value?: string | null;
}

export interface BreakdownPayload {
  rows: BreakdownShare[];
  new_lines: BreakdownNewLine[];
  manual_lines: string[];
  new_line_values: 'mapped' | 'contract_sum';
  boq_ids: string[];
  /** Of the mapping this editor opened; the server refuses to replace a newer one. */
  mapping_hash: string;
}

export interface BreakdownSource {
  boq_position_id: string;
  ordinal: string;
  description: string;
  missing: boolean;
  basis: ShareBasis;
  value: string | null;
  percent: string;
  amount: string;
}

export interface BreakdownLine {
  id: string;
  code: string;
  description: string;
  total_value: string | null;
  mapped_amount: string;
  manual: boolean;
  changed: boolean;
  is_new: boolean;
  billed_on: string[];
  /** Code of the line a change order line bills with; it is not mapped itself. */
  adjusts: string;
  in_breakdown: boolean;
  sources: BreakdownSource[];
}

export interface BreakdownFinding {
  rule_id: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  key: string;
  params: Record<string, string>;
}

export interface BreakdownPosition {
  id: string;
  boq_id: string;
  ordinal: string;
  description: string;
  section: string;
  unit: string;
  quantity: string;
  total: string;
}

export interface Breakdown {
  currency: string;
  bill_currency: string;
  can_edit: boolean;
  can_add_lines: boolean;
  contract_sum: string;
  scheduled_total: string;
  difference: string;
  bill_total: string;
  bill_unmapped: string;
  line_count: number;
  pending_lines: number;
  position_count: number;
  pending_positions: number;
  lines: BreakdownLine[];
  findings: BreakdownFinding[];
  changed_lines: number;
  can_apply: boolean;
  fingerprint: string;
  mapping_hash: string;
  positions?: BreakdownPosition[];
}

/** Contract value to be earned per month; not cost, and not the day the money arrives. */
export interface SpendPlan {
  currency: string;
  months: { month: string; planned: string; cumulative: string }[];
  undated: string;
  undated_lines: string[];
  total: string;
}

export interface BreakdownProblem {
  row: number;
  key: string;
  params: Record<string, string>;
}

export interface BreakdownDraft {
  rows: BreakdownShare[];
  new_lines: BreakdownNewLine[];
  unmatched: number;
  problems: BreakdownProblem[];
}

export const breakdownKey = (contractId: string) => ['contracts', 'sov-breakdown', contractId] as const;

/** The stored mapping without the bill's positions: what the panel and the rows read. */
export const getBreakdown = (contractId: string) =>
  apiGet<Breakdown>(`/v1/contracts/contracts/${contractId}/sov/breakdown?positions=false`);

export const getBreakdownWithPositions = (contractId: string, boqId: string) =>
  apiGet<Breakdown>(`/v1/contracts/contracts/${contractId}/sov/breakdown${boqId ? `?boq_id=${encodeURIComponent(boqId)}` : ''}`);

export const spendPlanKey = (contractId: string) => [...breakdownKey(contractId), 'plan'] as const;

export const getSpendPlan = (contractId: string) =>
  apiGet<SpendPlan>(`/v1/contracts/contracts/${contractId}/sov/breakdown/plan`);

export const suggestBreakdown = (contractId: string, boqId: string, groupBy: GroupBy) =>
  apiPost<BreakdownDraft>(`/v1/contracts/contracts/${contractId}/sov/breakdown/suggest`, { boq_id: boqId, group_by: groupBy });

export const previewBreakdown = (contractId: string, payload: BreakdownPayload) =>
  apiPost<Breakdown>(`/v1/contracts/contracts/${contractId}/sov/breakdown/preview`, payload);

export const applyBreakdown = (contractId: string, payload: BreakdownPayload, fingerprint: string) =>
  apiPost<Breakdown>(`/v1/contracts/contracts/${contractId}/sov/breakdown/apply`, { ...payload, fingerprint });

export async function readBreakdownFile(
  contractId: string,
  boqId: string,
  file: File,
): Promise<BreakdownDraft> {
  const body = new FormData();
  body.append('file', file);
  if (boqId) body.append('boq_id', boqId);
  const response = await fetchWithAuth(`/api/v1/contracts/contracts/${contractId}/sov/breakdown/read`, { method: 'POST', body });
  const answer = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, response.statusText, answer);
  return answer as BreakdownDraft;
}

export const exportBreakdown = (contractId: string) =>
  downloadWithAuth(`/api/v1/contracts/contracts/${contractId}/sov/breakdown/export`, 'payment-breakdown.csv');
