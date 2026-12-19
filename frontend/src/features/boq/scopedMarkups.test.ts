import { describe, expect, it } from 'vitest';
import type { Markup } from './api';
import { footerMarkupTotals } from './footerMarkups';
import { scopedMarkupAmounts, type MarkupScope } from './scopedMarkups';

const line = (over: Partial<Markup>): Markup =>
  ({
    id: 'm',
    boq_id: 'b',
    name: 'Line',
    markup_type: 'percentage',
    category: 'overhead',
    percentage: 0,
    fixed_amount: '0',
    apply_to: 'direct_cost',
    sort_order: 0,
    is_active: true,
    metadata: {},
    ...over,
  }) as Markup;

// Section S holds a line of 400; another line of 600 sits outside it.
const scope: MarkupScope = {
  leaves: [
    { id: 'in', amount: 400, taxInclusive: false },
    { id: 'out', amount: 600, taxInclusive: false },
  ],
  parentOf: new Map<string, string | null>([
    ['S', null],
    ['in', 'S'],
    ['out', null],
  ]),
};

describe('scopedMarkupAmounts', () => {
  it('prices a section line on its section only, as the server does', () => {
    const overhead = line({ id: 'oh', percentage: 10, sort_order: 1 });
    const profit = line({ id: 'pr', percentage: 5, apply_to: 'cumulative', sort_order: 3, category: 'profit' });
    const levy = line({ id: 'lv', percentage: 2, sort_order: 2, scope_position_id: 'S', category: 'other' });
    const amounts = scopedMarkupAmounts([overhead, profit, levy], 1000, scope);
    expect(amounts.get('lv')).toBeCloseTo(8, 9); // 400 at 2 %, not 1000 at 2 %
    expect(amounts.get('oh')).toBeCloseTo(100, 9);
    expect(amounts.get('pr')).toBeCloseTo(22.4 + 33, 9);
  });

  it('lets a section override replace the bill-wide line inside the section only', () => {
    const overhead = line({ id: 'oh', percentage: 10, sort_order: 1 });
    const special = line({ id: 'sp', percentage: 20, sort_order: 1, scope_position_id: 'S', overrides_id: 'oh' });
    const amounts = scopedMarkupAmounts([overhead, special], 1000, scope);
    expect(amounts.get('oh')).toBeCloseTo(60, 9);
    expect(amounts.get('sp')).toBeCloseTo(80, 9);
  });

  it('charges a fixed line once, spread over the buckets', () => {
    const fee = line({ id: 'fee', markup_type: 'fixed', fixed_amount: '500', sort_order: 1 });
    const profit = line({ id: 'pr', percentage: 10, apply_to: 'cumulative', sort_order: 3, category: 'profit' });
    const levy = line({ id: 'lv', percentage: 5, sort_order: 2, scope_position_id: 'S', category: 'other' });
    const amounts = scopedMarkupAmounts([fee, profit, levy], 1000, scope);
    expect(amounts.get('fee')).toBeCloseTo(500, 9);
    expect(amounts.get('lv')).toBeCloseTo(20, 9);
    expect(amounts.get('pr')).toBeCloseTo(62 + 90, 9);
  });
});

describe('footerMarkupTotals with a scoped line', () => {
  it('reaches the same net total as the server cascade', () => {
    const overhead = line({ id: 'oh', percentage: 10, sort_order: 1 });
    const levy = line({ id: 'lv', percentage: 2, sort_order: 2, scope_position_id: 'S', category: 'other' });
    const vat = line({ id: 'vat', percentage: 19, sort_order: 9, apply_to: 'cumulative', category: 'tax' });
    const rows = footerMarkupTotals([overhead, levy, vat], 1000, scope);
    expect(rows.map((r) => r.id)).toEqual(['oh', 'lv']);
    expect(rows[1]!.amount).toBeCloseTo(8, 9);
    expect(rows[1]!.runningTotal).toBeCloseTo(1108, 9);
  });
});
