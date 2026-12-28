// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for local charges. Amounts and rates are JSON strings (Decimal
 * on the backend) and stay strings here: the server does every calculation.
 */

import { apiDelete, apiGet, apiPost, type Page } from '@/shared/lib/api';
import { todayLocalISO } from '@/shared/lib/dates';

export const BASES = ['construction_cost', 'contract_value', 'gross_receipts', 'taxable_sales'] as const;
export type BaseCode = (typeof BASES)[number];
export const METHODS = ['flat', 'whole_base', 'marginal', 'fixed'] as const;
export type Method = (typeof METHODS)[number];
export type RuleState = 'in_force' | 'upcoming' | 'unreviewed' | 'expired' | 'replaced' | 'withdrawn';
export type LineStatus =
  | 'reviewed'
  | 'exempt'
  | 'provisional'
  | 'missing'
  | 'expired'
  | 'place_incomplete'
  | 'conflict'
  | 'incomplete'
  | 'base_missing'
  | 'currency';

export interface Bracket {
  up_to: string | null;
  rate_pct: string | null;
}

export interface RuleContent {
  base: BaseCode;
  currency: string;
  method: Method | null;
  rate_pct: string | null;
  fixed_amount: string | null;
  brackets: Bracket[];
  exempt_amount: string | null;
  minimum: string | null;
  maximum: string | null;
  exemptions: string[];
  valid_from: string;
  valid_until: string | null;
  source_title: string;
  source_article: string;
  source_url: string;
  notes: string;
}

export interface Place {
  country: string;
  region: string;
  municipality: string;
}

export interface RuleCreate extends RuleContent, Place {
  charge_name: string;
  charge_code: string;
}

export interface Rule extends RuleCreate {
  id: string;
  version: number;
  state: RuleState;
  issues: string[];
  created_at: string;
  entered_by: string | null;
  entered_by_name: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string | null;
  withdrawn_reason: string | null;
}

export interface Charge {
  chain_id: string;
  current: Rule;
  versions: Rule[];
}

export interface ChargeName {
  code: string;
  name: string;
  base: BaseCode | null;
}

export interface ChargeNames {
  names: ChargeName[];
  /** Bases that any version of the country's rules uses. */
  bases: BaseCode[];
}

export interface RuleSource {
  rule_id: string;
  version: number;
  place: string;
  source_title: string;
  source_article: string;
  source_url: string;
}

export interface ChargeLine {
  charge_code: string;
  charge_name: string;
  status: LineStatus;
  amount: string | null;
  method: Method | null;
  steps: { on: string; rate_pct: string; amount: string }[];
  limited_by: 'minimum' | 'maximum' | null;
  exemptions: string[];
  notes: string;
  pending_rule_id: string | null;
  /** Whether the rule behind the line is reviewed; absent when no single rule is. */
  reviewed?: boolean;
  /** Unreviewed rules for the same charge that wait beside the reviewed one. */
  duplicates?: RuleSource[];
  rules: RuleSource[];
}

export interface CalculationResult {
  charges: ChargeLine[];
  total: string;
  provisional_total: string;
  complete: boolean;
  currency: string;
}

export interface CalculateRequest extends Place {
  on: string;
  currency: string;
  bases: Partial<Record<BaseCode, string>>;
  exemptions: string[];
}

export interface SavedCalculation extends Place, CalculationResult {
  id: string;
  on_date: string;
  created_at: string;
  outdated: boolean;
}

export const localChargesApi = {
  list: (search: string) =>
    apiGet<Page<Charge>>(`/v1/local-charges/charges/?search=${encodeURIComponent(search)}&limit=500&today=${todayLocalISO()}`),
  names: (country: string) => apiGet<ChargeNames>(`/v1/local-charges/charge-names?country=${country}`),
  create: (body: RuleCreate) => apiPost<Rule>(`/v1/local-charges/charges/`, body),
  addVersion: (ruleId: string, body: RuleContent) => apiPost<Rule>(`/v1/local-charges/rules/${ruleId}/versions`, body),
  review: (ruleId: string) => apiPost<Rule>(`/v1/local-charges/rules/${ruleId}/review`, {}),
  withdraw: (ruleId: string, reason: string) => apiPost<Rule>(`/v1/local-charges/rules/${ruleId}/withdraw`, { reason }),
  calculate: (body: CalculateRequest) => apiPost<CalculationResult>(`/v1/local-charges/calculate`, body),
  saved: (projectId: string) =>
    apiGet<Page<SavedCalculation>>(`/v1/local-charges/calculations/?project_id=${projectId}&limit=50`),
  save: (projectId: string, body: CalculateRequest) =>
    apiPost<SavedCalculation>(`/v1/local-charges/calculations/`, { ...body, project_id: projectId }),
  deleteSaved: (id: string) => apiDelete(`/v1/local-charges/calculations/${id}`),
};
