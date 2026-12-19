// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Markup amounts for a bill with section-scoped lines (`scope_position_id`).
 *
 * Mirrors `_calculate_markup_amounts_scoped` in
 * `backend/app/modules/boq/service.py`, which is the authority: the direct
 * cost is split into buckets of leaves that see the same scoped lines, the
 * cascade runs once per bucket with that bucket's stack, and each line earns
 * the sum over the buckets it applies in. A scoped line therefore takes its
 * share of its own section's direct cost, not of the whole bill's.
 */
import { toNum } from '@/shared/lib/money';
import { isSection, type Markup, type Position } from './api';
import { isExcludedFromTotal, resourceAwareTotalInBase } from './boqHelpers';
import { bandedAmount } from './MarkupPanel';

export interface MarkupScope {
  /** Priced lines of the bill: section headers and lines without a total left out. */
  leaves: Array<{ id: string; amount: number; taxInclusive: boolean }>;
  /** Parent of every position of the bill, sections included. */
  parentOf: Map<string, string | null>;
}

type ScopePosition = Pick<Position, 'id' | 'parent_id' | 'unit' | 'total' | 'quantity' | 'unit_rate' | 'metadata'>;

/** Build the scope context from the bill's positions, with the same leaf amounts as the direct cost. */
export function markupScopeOf(
  positions: ReadonlyArray<ScopePosition>,
  baseCurrency: string | undefined | null,
  fxRates: Array<{ currency: string; rate: number }> | undefined | null,
): MarkupScope {
  const parentOf = new Map<string, string | null>();
  const leaves: MarkupScope['leaves'] = [];
  for (const p of positions) {
    parentOf.set(p.id, p.parent_id ?? null);
    const header = isSection(p) && !Number(p.quantity) && !Number(p.unit_rate);
    if (header || isExcludedFromTotal(p)) continue;
    leaves.push({
      id: p.id,
      amount: resourceAwareTotalInBase(p, baseCurrency, fxRates),
      taxInclusive: (p.metadata as Record<string, unknown> | null | undefined)?.tax_inclusive === true,
    });
  }
  return { leaves, parentOf };
}

export function hasActiveScopedLine(markups: ReadonlyArray<Markup>): boolean {
  return markups.some((m) => m.is_active !== false && Boolean(m.scope_position_id));
}

const isActive = (m: Markup) => m.is_active !== false;
const isFixed = (m: Markup) => (m.markup_type || 'percentage') === 'fixed';

function threshold(m: Markup): number | null {
  const raw = (m.metadata ?? {}).threshold_amount;
  if (raw === undefined || raw === null || raw === '') return null;
  const n = toNum(raw as string | number);
  return Number.isFinite(n) ? n : null;
}

function cascade(
  direct: number,
  stack: Markup[],
  inclusive: number,
  thresholdBases?: Map<Markup, number>,
  basesOut?: Map<Markup, number>,
  fixedShares?: Map<Markup, number>,
  bandedTotals?: Map<Markup, [number, number]>,
): Array<[Markup, number]> {
  let running = 0;
  const out: Array<[Markup, number]> = [];
  for (const m of stack) {
    if (!isActive(m)) {
      out.push([m, 0]);
      continue;
    }
    const cumulative = m.apply_to === 'cumulative' || m.apply_to === 'subtotal';
    let base = cumulative ? direct + running : direct;
    if (inclusive && m.category === 'tax') base -= inclusive;
    let amount = 0;
    const type = m.markup_type || 'percentage';
    if (type === 'percentage') amount = (base * (Number(m.percentage) || 0)) / 100;
    else if (type === 'fixed') amount = fixedShares?.get(m) ?? toNum(m.fixed_amount);
    else if (type === 'banded') {
      // Charged once on the line's whole base (premium, base); this bucket takes its pro-rata part.
      const whole = bandedTotals?.get(m);
      amount = whole === undefined ? bandedAmount(base, m.metadata) : whole[1] ? (whole[0] * base) / whole[1] : 0;
    } else if (type === 'escalation') {
      const factor = toNum(m.escalation_factor ?? 0);
      amount = factor > 0 ? base * (factor - 1) : 0;
    }
    basesOut?.set(m, base);
    const limit = threshold(m);
    if (limit !== null && (thresholdBases?.get(m) ?? base) <= limit) amount = 0;
    if ((m.metadata ?? {}).not_compounded !== true) running += amount;
    out.push([m, amount]);
  }
  return out;
}

function scopeChain(id: string, parentOf: Map<string, string | null>, scopeIds: Set<string>): string[] {
  const chain: string[] = [];
  const seen = new Set<string>();
  let current: string | null | undefined = id;
  while (current && !seen.has(current)) {
    seen.add(current);
    if (scopeIds.has(current)) chain.push(current);
    current = parentOf.get(current) ?? null;
  }
  return chain.reverse();
}

function effectiveStack(billWide: Markup[], byScope: Map<string, Markup[]>, chain: string[]): Markup[] {
  if (!chain.length) return [...billWide];
  const ids = new Set(billWide.map((m) => m.id));
  const replacement = new Map<string, Markup>();
  const additions: Markup[] = [];
  for (const scopeId of chain) {
    for (const scoped of byScope.get(scopeId) ?? []) {
      if (scoped.overrides_id && ids.has(scoped.overrides_id)) replacement.set(scoped.overrides_id, scoped);
      else additions.push(scoped);
    }
  }
  const entries: Array<[number, number, Markup]> = billWide.map((m, i) => [m.sort_order, i, replacement.get(m.id) ?? m]);
  additions.forEach((m, i) => entries.push([m.sort_order, billWide.length + i, m]));
  entries.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return entries.map((e) => e[2]);
}

/** Amount each markup line earns, keyed by markup id, honouring section scopes as the server does. */
export function scopedMarkupAmounts(markups: Markup[], directCost: number, scope: MarkupScope): Map<string, number> {
  const scopeIds = new Set(markups.filter((m) => isActive(m) && m.scope_position_id).map((m) => m.scope_position_id!));
  const billWide = markups.filter((m) => !m.scope_position_id);
  const byScope = new Map<string, Markup[]>();
  for (const m of markups) {
    if (m.scope_position_id && isActive(m)) byScope.set(m.scope_position_id, [...(byScope.get(m.scope_position_id) ?? []), m]);
  }

  const buckets = new Map<string, { chain: string[]; cost: number; inclusive: number }>();
  let walked = 0;
  for (const leaf of scope.leaves) {
    const chain = scopeChain(leaf.id, scope.parentOf, scopeIds);
    const key = chain.join('|');
    const bucket = buckets.get(key) ?? { chain, cost: 0, inclusive: 0 };
    bucket.cost += leaf.amount;
    if (leaf.taxInclusive) bucket.inclusive += leaf.amount;
    buckets.set(key, bucket);
    walked += leaf.amount;
  }
  const residual = directCost - walked;
  if (residual !== 0 || buckets.size === 0) {
    const bucket = buckets.get('') ?? { chain: [], cost: 0, inclusive: 0 };
    bucket.cost += residual;
    buckets.set('', bucket);
  }

  const billBases = new Map<Markup, number>();
  const allInclusive = [...buckets.values()].reduce((s, b) => s + b.inclusive, 0);
  cascade(directCost, billWide, allInclusive, undefined, billBases);

  const stacks = new Map<string, Markup[]>();
  const costUnder = new Map<Markup, number>();
  const firstBucket = new Map<Markup, string>();
  for (const [key, bucket] of buckets) {
    const stack = effectiveStack(billWide, byScope, bucket.chain);
    stacks.set(key, stack);
    for (const m of stack) {
      if (!isActive(m) || !isFixed(m)) continue;
      costUnder.set(m, (costUnder.get(m) ?? 0) + bucket.cost);
      if (!firstBucket.has(m)) firstBucket.set(m, key);
    }
  }

  const sharesBy = new Map<string, Map<Markup, number>>();
  for (const [key, bucket] of buckets) {
    const shares = new Map<Markup, number>();
    for (const m of stacks.get(key)!) {
      const under = costUnder.get(m);
      if (under === undefined) continue;
      const lump = toNum(m.fixed_amount);
      shares.set(m, under !== 0 ? (lump * bucket.cost) / under : firstBucket.get(m) === key ? lump : 0);
    }
    sharesBy.set(key, shares);
  }

  // A banded line applies its rate card once, to its whole base (bill or section), not per bucket.
  // Each pass fixes the base of the next banded line in the stack, so it settles in n + 1.
  const banded = new Set<Markup>();
  for (const stack of stacks.values()) for (const m of stack) if (isActive(m) && m.markup_type === 'banded') banded.add(m);
  let bandedTotals = new Map<Markup, [number, number]>();
  let earned = new Map<Markup, number>();
  for (let pass = 0; pass < banded.size + 2; pass++) {
    earned = new Map<Markup, number>();
    const baseSum = new Map<Markup, number>();
    for (const [key, bucket] of buckets) {
      const bases = new Map<Markup, number>();
      const stack = stacks.get(key)!;
      const shares = sharesBy.get(key);
      for (const [m, amount] of cascade(bucket.cost, stack, bucket.inclusive, billBases, bases, shares, bandedTotals)) {
        earned.set(m, (earned.get(m) ?? 0) + amount);
      }
      for (const m of banded) if (bases.has(m)) baseSum.set(m, (baseSum.get(m) ?? 0) + bases.get(m)!);
    }
    const settled = new Map<Markup, [number, number]>();
    for (const [m, base] of baseSum) settled.set(m, [bandedAmount(base, m.metadata), base]);
    const same =
      settled.size === bandedTotals.size &&
      [...settled].every(([m, [a, b]]) => bandedTotals.get(m)?.[0] === a && bandedTotals.get(m)?.[1] === b);
    if (same) break;
    bandedTotals = settled;
  }
  return new Map(markups.map((m) => [m.id, earned.get(m) ?? 0]));
}
