// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure helpers behind the price comparison: which lines are in view (sections,
 * search, ticked lines, unpriced only), the cheapest price per line, and each
 * bid's total over the lines in view with its distance to the lowest complete
 * bid and to our own estimate. Sums use exact decimal strings.
 */

import { unpricedLineCount } from './analysis';
import { isDecimalString, sumMoneyStrings, subtractDecimalStrings } from '@/shared/lib/exactDecimal';
import { fmtNumberForInput } from '@/shared/lib/formatters';

type Money = number | string | null | undefined;

export interface CmpCell {
  bid_id: string;
  unit_rate: Money;
  total: Money;
  priced?: boolean;
}

export interface CmpRow {
  position_id: string | null;
  ordinal?: string;
  description: string;
  unit: string;
  budget_total: Money;
  section_id?: string;
  section_ordinal?: string;
  section_title?: string;
  provis?: string;
  bids: CmpCell[];
}

export interface CmpBid {
  bid_id: string;
  company_name: string;
  currency?: string | null;
}

export interface ComparisonFilter {
  /** Section ids to show; null shows every section. */
  sections: Set<string> | null;
  search: string;
  onlyUnpriced: boolean;
  /** Ticked line keys; null or empty means none ticked. */
  selected: Set<string> | null;
  onlySelected: boolean;
}

export interface SectionOption {
  id: string;
  ordinal: string;
  title: string;
  lines: number;
}

export interface BidScopeTotal {
  bid_id: string;
  company_name: string;
  /** The bid's own currency, empty when it states none. */
  currency: string;
  total: string;
  priced: number;
  missing: number;
  /** Priced every line in view that any bidder priced. */
  complete: boolean;
  deltaToLowest: number | null;
  deltaToLowestPct: number | null;
  deltaToBudget: number | null;
  deltaToBudgetPct: number | null;
}

export interface ScopeTotals {
  budget: string;
  lines: number;
  /** Lowest complete bid with a positive total; null when no bid qualifies. */
  lowestBidId: string | null;
  bids: BidScopeTotal[];
}

export function rowKey(row: Pick<CmpRow, 'position_id'>, idx: number): string {
  return row.position_id ?? `row-${idx}`;
}

function wire(v: Money): string | null {
  if (v === null || v === undefined || v === '') return null;
  if (typeof v === 'string') return isDecimalString(v) ? v : null;
  if (!Number.isFinite(v)) return null;
  const s = String(v);
  return isDecimalString(s) ? s : fmtNumberForInput(v, 2);
}

function isPriced(c: CmpCell): boolean {
  return c.priced !== false && c.unit_rate !== null && c.unit_rate !== undefined && c.unit_rate !== '';
}

/** A Bedarfsposition without total is in no total, on either side. */
function inTotals(row: CmpRow): boolean {
  return (row.provis ?? '').toLowerCase() !== 'withouttotal';
}

export function sectionOptions(rows: readonly CmpRow[]): SectionOption[] {
  const out = new Map<string, SectionOption>();
  for (const r of rows) {
    const id = r.section_id ?? '';
    const cur = out.get(id);
    if (cur) cur.lines += 1;
    else out.set(id, { id, ordinal: r.section_ordinal ?? '', title: r.section_title ?? '', lines: 1 });
  }
  return [...out.values()];
}

export function filterRows<R extends CmpRow>(rows: readonly R[], f: ComparisonFilter): { row: R; key: string; idx: number }[] {
  const q = f.search.trim().toLowerCase();
  const ticked = f.selected && f.selected.size > 0 ? f.selected : null;
  const out: { row: R; key: string; idx: number }[] = [];
  rows.forEach((row, idx) => {
    const key = rowKey(row, idx);
    if (f.sections && !f.sections.has(row.section_id ?? '')) return;
    if (f.onlySelected && ticked && !ticked.has(key)) return;
    if (f.onlyUnpriced && row.bids.every(isPriced)) return;
    if (q && !`${row.ordinal ?? ''} ${row.description}`.toLowerCase().includes(q)) return;
    out.push({ row, key, idx });
  });
  return out;
}

const code = (c: string | null | undefined) => (c ?? '').trim().toUpperCase();

/**
 * Bids whose figures may be ranked against each other: those in the currency
 * most bids use, and those that state none. Amounts are never converted here.
 */
export function comparableBidIds(bids: readonly CmpBid[]): Set<string> {
  const counts = new Map<string, number>();
  for (const b of bids) if (code(b.currency)) counts.set(code(b.currency), (counts.get(code(b.currency)) ?? 0) + 1);
  const main = [...counts].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))[0]?.[0] ?? '';
  return new Set(bids.filter((b) => !code(b.currency) || code(b.currency) === main).map((b) => b.bid_id));
}

/** Bids holding the lowest positive rate of a line; a missing price is never the cheapest. */
export function cheapestBidIds(row: CmpRow, comparable?: ReadonlySet<string>): Set<string> {
  let min = Infinity;
  for (const c of row.bids) {
    if (!isPriced(c) || (comparable && !comparable.has(c.bid_id))) continue;
    const r = Number(c.unit_rate);
    if (r > 0 && r < min) min = r;
  }
  const out = new Set<string>();
  if (min === Infinity) return out;
  for (const c of row.bids) {
    if (isPriced(c) && Number(c.unit_rate) === min && (!comparable || comparable.has(c.bid_id))) out.add(c.bid_id);
  }
  return out;
}

export function scopeTotals(rows: readonly CmpRow[], bids: readonly CmpBid[], budgetCurrency = ''): ScopeTotals {
  const comparable = comparableBidIds(bids);
  const counted = rows.filter(inTotals);
  const budget = sumMoneyStrings(counted.map((r) => wire(r.budget_total)));
  const lines = counted.map((r) => {
    const cells = new Map(r.bids.filter(isPriced).map((c) => [c.bid_id, c]));
    return { cells, pricedByAnyone: cells.size > 0 };
  });
  const result: BidScopeTotal[] = bids.map((b) => {
    const parts: (string | null)[] = [];
    let missing = 0;
    let complete = true;
    for (const { cells, pricedByAnyone } of lines) {
      const c = cells.get(b.bid_id);
      if (c) parts.push(wire(c.total));
      else {
        missing += 1;
        if (pricedByAnyone) complete = false;
      }
    }
    const priced = parts.length;
    return {
      bid_id: b.bid_id,
      company_name: b.company_name,
      currency: code(b.currency),
      total: sumMoneyStrings(parts),
      priced,
      missing,
      complete,
      deltaToLowest: null,
      deltaToLowestPct: null,
      deltaToBudget: null,
      deltaToBudgetPct: null,
    };
  });

  let lowest: BidScopeTotal | null = null;
  for (const b of result) {
    if (!b.complete || !comparable.has(b.bid_id) || Number(b.total) <= 0) continue;
    if (!lowest || Number(b.total) < Number(lowest.total)) lowest = b;
  }
  const budgetNum = Number(budget);
  for (const b of result) {
    if (b.priced === 0) continue;
    if (lowest && comparable.has(b.bid_id)) {
      const d = Number(subtractDecimalStrings(b.total, lowest.total) ?? NaN);
      b.deltaToLowest = Number.isFinite(d) ? d : null;
      b.deltaToLowestPct = b.deltaToLowest !== null ? (b.deltaToLowest / Number(lowest.total)) * 100 : null;
    }
    const sameAsBudget = !b.currency || !code(budgetCurrency) || b.currency === code(budgetCurrency);
    if (budgetNum > 0 && sameAsBudget) {
      const d = Number(subtractDecimalStrings(b.total, budget) ?? NaN);
      b.deltaToBudget = Number.isFinite(d) ? d : null;
      b.deltaToBudgetPct = b.deltaToBudget !== null ? (b.deltaToBudget / budgetNum) * 100 : null;
    }
  }
  return { budget, lines: counted.length, lowestBidId: lowest?.bid_id ?? null, bids: result };
}

/** A bid total as the comparison endpoint states it, for the whole bid. */
export interface WholeBid extends CmpBid {
  total: number | string;
  deviation_pct: number;
  deviation_known?: boolean;
  matched_lines?: number;
  total_lines?: number;
}

export interface ChartBid {
  bid_id: string;
  company_name: string;
  currency: string;
  total: number;
  /** Distance to the budget in percent; null when it cannot be stated. */
  deviation_pct: number | null;
  /** Lines the figure leaves out; above 0 the bar is marked incomplete. */
  unpriced: number;
  /** May be named the lowest: priced every line any bidder priced. */
  rankable: boolean;
}

/**
 * What the bar chart plots. A selection plots the sums of exactly its lines;
 * without one the chart plots the bid totals as submitted, the TOTAL row's figures.
 */
export function chartFigures(
  totals: ScopeTotals,
  whole: readonly WholeBid[],
  wholeBudget: number | string,
  partial: boolean,
): { bids: ChartBid[]; budget: number } {
  const byId = new Map(totals.bids.map((b) => [b.bid_id, b]));
  const bids = whole.map((w): ChartBid => {
    const s = byId.get(w.bid_id);
    const unpriced = partial ? (s?.missing ?? 0) : unpricedLineCount(w);
    return {
      bid_id: w.bid_id,
      company_name: w.company_name,
      currency: w.currency ?? '',
      total: Number(partial ? (s?.total ?? 0) : w.total),
      deviation_pct: partial ? (s?.deltaToBudgetPct ?? null) : w.deviation_known === false ? null : w.deviation_pct,
      unpriced,
      rankable: partial ? !!s?.complete && s.priced > 0 : unpriced === 0,
    };
  });
  return { bids, budget: Number(partial ? totals.budget : wholeBudget) };
}

export interface SectionSubtotal<R extends CmpRow = CmpRow> extends SectionOption {
  rows: R[];
  totals: ScopeTotals;
}

/** Rows grouped by section in bill order, each group with its own totals. */
export function sectionSubtotals<R extends CmpRow>(rows: readonly R[], bids: readonly CmpBid[], budgetCurrency = ''): SectionSubtotal<R>[] {
  const groups = new Map<string, R[]>();
  for (const r of rows) {
    const id = r.section_id ?? '';
    const g = groups.get(id);
    if (g) g.push(r);
    else groups.set(id, [r]);
  }
  return sectionOptions(rows).map((s) => {
    const g = groups.get(s.id) ?? [];
    return { ...s, rows: g, totals: scopeTotals(g, bids, budgetCurrency) };
  });
}
