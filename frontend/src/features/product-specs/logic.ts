// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers for the product-specs screens (unit-tested, no React). */

import type { BadgeVariant } from '@/shared/ui/Badge';
import type { Candidate, ParamCheck, ParamResult, ProductSpec, RequiredParam, SpecStatus } from './api';
import { fmtList } from '@/shared/lib/formatters';

export const STATUS_ORDER: SpecStatus[] = ['placeholder', 'candidates', 'approved', 'procured'];

export const STATUS_VARIANT: Record<SpecStatus, BadgeVariant> = {
  placeholder: 'warning',
  candidates: 'blue',
  approved: 'success',
  procured: 'purple',
};

export const RESULT_VARIANT: Record<ParamResult, BadgeVariant> = {
  pass: 'success',
  fail: 'error',
  unknown: 'neutral',
};

/** Whether a spec is still priced at its benchmark. */
export function isUnconfirmed(status: SpecStatus): boolean {
  return status === 'placeholder' || status === 'candidates';
}

/** Short text of a required value: "12.5", "EI30, EI60", "600-800". */
export function formatRequired(param: Pick<RequiredParam, 'constraint' | 'value'>): string {
  const v = param.value;
  if (param.constraint === 'exists') return '';
  if (Array.isArray(v)) return param.constraint === 'between' ? v.join('-') : fmtList(v.map(String));
  return v == null ? '' : String(v);
}

/** Text of a stated value, unwrapping {value, unit}. */
export function formatActual(actual: unknown): string {
  if (actual == null || actual === '') return '';
  if (typeof actual === 'object' && actual !== null && 'value' in actual) {
    return String((actual as { value: unknown }).value ?? '');
  }
  return String(actual);
}

/** The compliance row of one candidate for one required parameter (matched by name). */
export function checkFor(candidate: Candidate, paramName: string): ParamCheck | undefined {
  return candidate.compliance?.params?.find((p) => p.name === paramName);
}

/** Signed % of a rate versus the benchmark, or null when either is missing. */
export function rateDeltaPct(rate: string | null, benchmark: string | null): number | null {
  const r = rate == null ? NaN : Number(rate);
  const b = benchmark == null ? NaN : Number(benchmark);
  if (!Number.isFinite(r) || !Number.isFinite(b) || b === 0) return null;
  return Math.round(((r - b) / b) * 1000) / 10;
}

export type ApprovalNeed = 'none' | 'override' | 'change' | 'override_and_change';

/** Which written reasons an approval of ``candidate`` needs (mirrors the backend rule). */
export function approvalNeeds(spec: ProductSpec, candidate: Candidate): ApprovalNeed {
  const override =
    (candidate.compliance?.overall ?? 'unknown') !== 'pass' || (candidate.missing_evidence ?? []).length > 0;
  // Re-approving the accepted candidate at a new rate or FX is a change too: it needs a reason.
  const change = (spec.status === 'approved' || spec.status === 'procured') && !!spec.approved_candidate_id;
  if (override && change) return 'override_and_change';
  if (override) return 'override';
  if (change) return 'change';
  return 'none';
}

/** Whether the approve button may submit with the reasons typed so far. */
export function canSubmitApproval(need: ApprovalNeed, overrideReason: string, changeReason: string): boolean {
  const needsOverride = need === 'override' || need === 'override_and_change';
  const needsChange = need === 'change' || need === 'override_and_change';
  return (!needsOverride || overrideReason.trim() !== '') && (!needsChange || changeReason.trim() !== '');
}

/** Count specs per status, every status present. */
export function countByStatus(specs: ProductSpec[]): Record<SpecStatus, number> {
  const out: Record<SpecStatus, number> = { placeholder: 0, candidates: 0, approved: 0, procured: 0 };
  for (const s of specs) out[s.status] = (out[s.status] ?? 0) + 1;
  return out;
}

/** A candidate quoted in another currency needs an explicit exchange rate to be approved. */
export function needsFxRate(spec: Pick<ProductSpec, 'currency'>, candidate: Pick<Candidate, 'currency' | 'unit_rate'>): boolean {
  const a = (candidate.currency || '').toUpperCase();
  const b = (spec.currency || '').toUpperCase();
  return !!a && !!b && a !== b && candidate.unit_rate != null;
}

/** A positive decimal string the backend will accept as an FX rate. */
export function isValidFxRate(value: string): boolean {
  const n = Number(value.trim().replace(',', '.'));
  return value.trim() !== '' && Number.isFinite(n) && n > 0;
}

/** Whether an evidence row is expired on ``today`` (YYYY-MM-DD). */
export function isExpired(validUntil: string | null | undefined, today: string): boolean {
  return !!validUntil && validUntil.slice(0, 10) < today;
}

export interface MoneyFlow {
  /** Benchmark carried in the allowance: quantity x benchmark rate. */
  held: number | null;
  /** What the approved product commits: quantity x rate in the spec currency. */
  committed: number | null;
  /** Committed minus held: positive is over the allowance, negative is released back. */
  variance: number | null;
  /** Commitment already drawn before this approval (a change), else null. */
  previous: number | null;
  /** Rate in the spec currency after FX, or null when it cannot be known yet. */
  rate: number | null;
  /** Whether the client must sign off once this is approved. */
  clientSignOff: boolean;
}

const num = (v: string | number | null | undefined): number | null => {
  if (v == null || v === '') return null;
  const n = Number(String(v).replace(',', '.'));
  return Number.isFinite(n) ? n : null;
};
const money = (n: number) => Math.round(n * 100) / 100;

/** Benchmark held -> committed -> variance for one approval, and whether the client signs it off. */
export function moneyFlow(
  spec: Pick<ProductSpec, 'benchmark_unit_rate' | 'approved_unit_rate' | 'approved_candidate_id' | 'status' | 'spec_type' | 'currency'>,
  candidate: Pick<Candidate, 'unit_rate' | 'currency'>,
  quantity: string | number | null,
  fxRate: string | null,
  thresholdPct: string | number = 3,
): MoneyFlow {
  const qty = num(quantity);
  const bench = num(spec.benchmark_unit_rate);
  const quoted = num(candidate.unit_rate);
  const foreign = needsFxRate(spec, candidate);
  const fx = foreign ? num(fxRate) : 1;
  const rate = quoted != null && fx != null && fx > 0 ? quoted * fx : null;
  const held = qty != null && bench != null ? money(qty * bench) : null;
  const committed = qty != null && rate != null ? money(qty * rate) : null;
  const confirmed = (spec.status === 'approved' || spec.status === 'procured') && !!spec.approved_candidate_id;
  const prevRate = confirmed ? num(spec.approved_unit_rate) : null;
  const previous = qty != null && prevRate != null ? money(qty * prevRate) : null;
  const swapPct = prevRate && rate != null ? Math.abs(((rate - prevRate) / prevRate) * 100) : null;
  const threshold = num(thresholdPct) ?? 3;
  return {
    held,
    committed,
    variance: held != null && committed != null ? money(committed - held) : null,
    previous,
    rate,
    clientSignOff: spec.spec_type === 'proprietary' || (swapPct != null && swapPct > threshold),
  };
}
