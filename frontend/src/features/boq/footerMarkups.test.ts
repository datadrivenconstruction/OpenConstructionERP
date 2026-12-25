import { describe, expect, it } from 'vitest';
import type { Markup } from './api';
import { footerMarkupLabel, footerMarkupTotals, footerTaxLabel } from './footerMarkups';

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

describe('footerMarkupTotals', () => {
  it('charges a banded bond tranche by tranche, as the markup panel does', () => {
    const bond = line({
      id: 'bond',
      category: 'bond',
      markup_type: 'banded',
      metadata: { bands: [{ up_to: '1000000', percentage: '2.5' }, { up_to: null, percentage: '1' }] },
    });
    const [row] = footerMarkupTotals([bond], 1_500_000);
    expect(row!.amount).toBeCloseTo(30_000, 6);
    expect(row!.runningTotal).toBeCloseTo(1_530_000, 6);
  });

  it('applies the escalation factor the server resolved', () => {
    const esc = line({ id: 'esc', markup_type: 'escalation', escalation_factor: '1.05', apply_to: 'cumulative' });
    const overhead = line({ id: 'oh', percentage: 10 });
    const rows = footerMarkupTotals([overhead, esc], 1000);
    expect(rows[0]!.amount).toBeCloseTo(100, 6);
    expect(rows[1]!.amount).toBeCloseTo(55, 6);
    expect(rows[1]!.runningTotal).toBeCloseTo(1155, 6);
  });

  it('keeps tax and inactive lines out of the net total', () => {
    const rows = footerMarkupTotals(
      [
        line({ id: 'vat', category: 'tax', percentage: 19, apply_to: 'cumulative' }),
        line({ id: 'off', percentage: 50, is_active: false }),
        line({ id: 'fee', markup_type: 'fixed', fixed_amount: '250.00' }),
      ],
      1000,
    );
    expect(rows.map((r) => r.id)).toEqual(['fee']);
    expect(rows[0]!.runningTotal).toBeCloseTo(1250, 6);
  });

  it('shows a rate only on a percentage line', () => {
    const fmt = (n: number) => String(n);
    expect(footerMarkupLabel(line({ name: 'Overhead', percentage: 12 }), fmt)).toBe('Overhead 12%');
    expect(footerMarkupLabel(line({ name: 'Bond', markup_type: 'banded' }), fmt)).toBe('Bond');
    expect(footerMarkupLabel(line({ name: 'Site fee', markup_type: 'fixed' }), fmt)).toBe('Site fee');
  });

  it('prints a tax rate with all its decimals, whether it is the only tax or one of several', () => {
    const qst = line({ name: 'QST', category: 'tax', percentage: 9.975 });
    expect(footerTaxLabel(qst, true, 'VAT', 'en-US')).toBe('VAT 9.975%');
    expect(footerTaxLabel(qst, false, 'VAT', 'en-US')).toBe('QST 9.975%');
    expect(footerTaxLabel(line({ name: 'USt', category: 'tax', percentage: 19 }), true, 'MwSt.', 'de-DE')).toBe(
      'MwSt. 19%',
    );
    expect(footerTaxLabel(line({ name: 'Levy', category: 'tax', markup_type: 'fixed' }), true, 'VAT', 'en-US')).toBe('Levy');
  });
});
