// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Worked example: a landscape bill, two sections. Hardscape (01): pavers
// 1200 sq ft budget 14,400, edging 300 lf budget 9,000. Softscape (02): trees
// 12 pcs budget 3,600. Alpha prices all three, Beta all three, Gamma leaves the
// edging unpriced. Gamma is cheapest on its total only because it left a line out.

import { describe, expect, it } from 'vitest';

import {
  chartFigures,
  cheapestBidIds,
  comparableBidIds,
  filterRows,
  scopeTotals,
  sectionOptions,
  sectionSubtotals,
  type CmpRow,
} from './comparisonView';

const BIDS = [
  { bid_id: 'a', company_name: 'Alpha' },
  { bid_id: 'b', company_name: 'Beta' },
  { bid_id: 'g', company_name: 'Gamma' },
];

function cell(bid: string, rate: number | null, qty: number) {
  return rate === null
    ? { bid_id: bid, company_name: bid, unit_rate: null, total: null, priced: false }
    : { bid_id: bid, company_name: bid, unit_rate: rate, total: String((rate * qty).toFixed(2)), priced: true };
}

const ROWS: CmpRow[] = [
  {
    position_id: 'p1', ordinal: '01.01', description: 'Concrete pavers', unit: 'ft2', budget_total: '14400.00',
    section_id: 's1', section_ordinal: '01', section_title: 'Hardscape',
    bids: [cell('a', 11, 1200), cell('b', 12, 1200), cell('g', 10, 1200)],
  },
  {
    position_id: 'p2', ordinal: '01.02', description: 'Steel edging', unit: 'lf', budget_total: '9000.00',
    section_id: 's1', section_ordinal: '01', section_title: 'Hardscape',
    bids: [cell('a', 85, 300), cell('b', 90, 300), cell('g', null, 300)],
  },
  {
    position_id: 'p3', ordinal: '02.01', description: 'Trees', unit: 'pcs', budget_total: '3600.00',
    section_id: 's2', section_ordinal: '02', section_title: 'Softscape',
    bids: [cell('a', 320, 12), cell('b', 280, 12), cell('g', 300, 12)],
  },
];

const ALL = { sections: null, search: '', onlyUnpriced: false, selected: null, onlySelected: false };

describe('comparison filters', () => {
  it('lists each section once, in bill order, with its line count', () => {
    expect(sectionOptions(ROWS)).toEqual([
      { id: 's1', ordinal: '01', title: 'Hardscape', lines: 2 },
      { id: 's2', ordinal: '02', title: 'Softscape', lines: 1 },
    ]);
  });

  it('keeps every line when nothing is narrowed', () => {
    expect(filterRows(ROWS, ALL).map((r) => r.key)).toEqual(['p1', 'p2', 'p3']);
  });

  it('narrows to the chosen sections', () => {
    expect(filterRows(ROWS, { ...ALL, sections: new Set(['s2']) }).map((r) => r.key)).toEqual(['p3']);
  });

  it('finds a line by its text or its number, ignoring case', () => {
    expect(filterRows(ROWS, { ...ALL, search: 'EDGING' }).map((r) => r.key)).toEqual(['p2']);
    expect(filterRows(ROWS, { ...ALL, search: '02.01' }).map((r) => r.key)).toEqual(['p3']);
  });

  it('shows only the lines some bidder left unpriced', () => {
    expect(filterRows(ROWS, { ...ALL, onlyUnpriced: true }).map((r) => r.key)).toEqual(['p2']);
  });

  it('shows only the ticked lines when asked to', () => {
    const selected = new Set(['p1', 'p3']);
    expect(filterRows(ROWS, { ...ALL, selected, onlySelected: false }).map((r) => r.key)).toEqual(['p1', 'p2', 'p3']);
    expect(filterRows(ROWS, { ...ALL, selected, onlySelected: true }).map((r) => r.key)).toEqual(['p1', 'p3']);
  });
});

describe('cheapest and totals', () => {
  it('marks the lowest priced rate of a line, never a missing one', () => {
    expect([...cheapestBidIds(ROWS[0]!)]).toEqual(['g']);
    expect([...cheapestBidIds(ROWS[1]!)]).toEqual(['a']);
  });

  it('totals each bid over the lines in view and counts what it left out', () => {
    const t = scopeTotals(ROWS, BIDS);
    expect(t.budget).toBe('27000.00');
    const by = Object.fromEntries(t.bids.map((b) => [b.bid_id, b]));
    expect(by.a!.total).toBe('42540.00');
    expect(by.b!.total).toBe('44760.00');
    expect(by.g!.total).toBe('15600.00');
    expect(by.g!.missing).toBe(1);
    expect(by.g!.complete).toBe(false);
  });

  it('ranks only complete bids as cheapest and measures the others against it', () => {
    const t = scopeTotals(ROWS, BIDS);
    const by = Object.fromEntries(t.bids.map((b) => [b.bid_id, b]));
    expect(t.lowestBidId).toBe('a');
    expect(by.a!.deltaToLowest).toBe(0);
    expect(by.b!.deltaToLowest).toBeCloseTo(2220, 2);
    expect(by.b!.deltaToLowestPct).toBeCloseTo(5.22, 2);
    expect(by.a!.deltaToBudget).toBeCloseTo(15540, 2);
    expect(by.a!.deltaToBudgetPct).toBeCloseTo(57.56, 2);
  });

  it('subtotals each section with its own cheapest bid', () => {
    const subs = sectionSubtotals(ROWS, BIDS);
    expect(subs.map((s) => [s.id, s.totals.lowestBidId])).toEqual([
      ['s1', 'a'],
      ['s2', 'b'],
    ]);
    expect(subs[0]!.totals.budget).toBe('23400.00');
  });

  it('totals only the ticked lines when some are ticked', () => {
    const rows = filterRows(ROWS, { ...ALL, selected: new Set(['p3']), onlySelected: true }).map((r) => r.row);
    const t = scopeTotals(rows, BIDS);
    expect(t.lowestBidId).toBe('b');
    expect(t.bids.find((b) => b.bid_id === 'g')!.complete).toBe(true);
  });

  it('never ranks a bid quoted in another currency, and gives it no distance', () => {
    const bids = [
      { ...BIDS[0]!, currency: 'USD' },
      { ...BIDS[1]!, currency: 'USD' },
      { ...BIDS[2]!, currency: 'EUR' },
    ];
    const t = scopeTotals([ROWS[0]!], bids, 'USD');
    expect(t.lowestBidId).toBe('a');
    expect(t.bids[2]).toMatchObject({ currency: 'EUR', deltaToLowest: null, deltaToBudget: null });
    expect([...cheapestBidIds(ROWS[0]!, comparableBidIds(bids))]).toEqual(['a']);
  });
});

describe('selection to chart', () => {
  const WHOLE = [
    { ...BIDS[0]!, total: '42540.00', currency: 'USD', deviation_pct: 41.8, matched_lines: 3, total_lines: 3 },
    { ...BIDS[1]!, total: '44760.00', currency: 'USD', deviation_pct: 49.2, matched_lines: 3, total_lines: 3 },
    { ...BIDS[2]!, total: '15600.00', currency: 'USD', deviation_pct: -48, matched_lines: 2, total_lines: 3 },
  ];
  const plot = (rows: CmpRow[], partial: boolean) => chartFigures(scopeTotals(rows, WHOLE, 'USD'), WHOLE, '30000.00', partial);

  it('plots the submitted totals and the budget in force when nothing is narrowed', () => {
    const c = plot(ROWS, false);
    expect(c.budget).toBe(30000);
    expect(c.bids.map((b) => b.total)).toEqual([42540, 44760, 15600]);
    expect(c.bids.map((b) => b.unpriced)).toEqual([0, 0, 1]);
  });

  it('plots exactly the lines of the selection, and marks the bid that left one out', () => {
    const rows = filterRows(ROWS, { ...ALL, sections: new Set(['s1']) }).map((r) => r.row);
    const c = plot(rows, true);
    expect(c.budget).toBe(23400);
    expect(c.bids.map((b) => b.total)).toEqual([38700, 41400, 12000]);
    expect(c.bids.map((b) => [b.unpriced, b.rankable])).toEqual([[0, true], [0, true], [1, false]]);
  });

  it('does not mark a bid incomplete for a line outside the selection', () => {
    const c = plot([ROWS[2]!], true);
    expect(c.bids[2]).toMatchObject({ total: 3600, unpriced: 0, rankable: true });
  });

  it('never ranks a bid that priced nothing in the selection, and states no distance for it', () => {
    const c = plot([ROWS[1]!], true);
    expect(c.bids[2]).toMatchObject({ total: 0, unpriced: 1, rankable: false, deviation_pct: null });
  });
});

describe('a large bill', () => {
  it('filters, totals and groups 500 lines by 6 bidders well inside a keystroke', () => {
    const bids = Array.from({ length: 6 }, (_, b) => ({
      bid_id: `b${b}`, company_name: `B${b}`, currency: 'USD', total: 1, deviation_pct: 0,
    }));
    const rows: CmpRow[] = Array.from({ length: 500 }, (_, i) => ({
      position_id: `p${i}`, ordinal: `${i}`, description: `Line ${i}`, unit: 'm2', budget_total: `${100 + i}.25`,
      section_id: `s${i % 20}`, section_ordinal: `${i % 20}`, section_title: 'Section',
      bids: bids.map((b, n) => cell(b.bid_id, (i + n) % 17 === 0 ? null : 10 + n, 3)),
    }));
    const times: number[] = [];
    for (let run = 0; run < 30; run++) {
      const start = performance.now();
      const shown = filterRows(rows, { ...ALL, search: 'line' }).map((r) => r.row);
      const totals = scopeTotals(shown, bids, 'USD');
      sectionSubtotals(shown, bids, 'USD');
      chartFigures(totals, bids, 1, true);
      shown.forEach((r) => cheapestBidIds(r));
      times.push(performance.now() - start);
    }
    times.sort((a, b) => a - b);
    console.info(`500x6: median ${times[15]!.toFixed(2)} ms, max ${times[29]!.toFixed(2)} ms`);
    // Generous on purpose: it catches a quadratic slip, not a busy machine.
    expect(times[15]!).toBeLessThan(500);
  });
});
