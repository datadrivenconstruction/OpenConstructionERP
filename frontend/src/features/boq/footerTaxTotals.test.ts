import { describe, expect, it } from 'vitest';
import type { Markup } from './api';
import { footerTaxTotals } from './footerMarkups';

const line = (over: Partial<Markup>): Markup =>
  ({
    id: over.name ?? 'm',
    boq_id: 'b',
    name: 'm',
    markup_type: 'percentage',
    category: 'tax',
    percentage: 0,
    fixed_amount: '0',
    apply_to: 'direct_cost',
    sort_order: 0,
    is_active: true,
    ...over,
  }) as Markup;

describe('footerTaxTotals', () => {
  it('prices every active tax line, not only the first', () => {
    const rows = footerTaxTotals(
      [
        line({ name: 'GST', percentage: 5 }),
        line({ name: 'QST', percentage: 9.975 }),
        line({ name: 'Stamp', markup_type: 'fixed', fixed_amount: '12.50' }),
        line({ name: 'Off', percentage: 50, is_active: false }),
      ],
      1000,
    );
    expect(rows.map((r) => [r.name, Number(r.amount.toFixed(2))])).toEqual([
      ['GST', 50],
      ['QST', 99.75],
      ['Stamp', 12.5],
    ]);
  });

  it('follows each line base, after overheads and without tax already in the price', () => {
    const rows = footerTaxTotals(
      [
        line({ name: 'Overhead', category: 'overhead', percentage: 10 }),
        line({ name: 'VAT', percentage: 20, apply_to: 'cumulative' }),
      ],
      1000,
      100,
    );
    expect(rows).toHaveLength(1);
    expect(rows[0]?.amount).toBeCloseTo(200);
  });
});
