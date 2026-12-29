// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The browser's figures follow the server: rounded lines are added, money without a rate is named. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ICellRendererParams } from 'ag-grid-community';
import { billDirectCost, type Markup, type Position } from './api';
import { resourceAwareTotalInBase } from './boqHelpers';
import { footerMarkupTotals, footerTaxTotals } from './footerMarkups';
import { markupScopeOf } from './scopedMarkups';
import { TotalCellRenderer } from './grid/TotalCell';

const line = (total: number, over: Partial<Position> = {}): Position =>
  ({ id: `l${total}`, parent_id: null, unit: 'm3', quantity: 1, unit_rate: total, total, metadata: {}, ...over }) as Position;
const markup = (id: string, percentage: number, over: Partial<Markup> = {}): Markup =>
  ({ id, name: id, markup_type: 'percentage', category: 'overhead', percentage, apply_to: 'direct_cost', sort_order: 0, is_active: true, metadata: {}, ...over }) as Markup;
const pump = (currency: string) => ({ resources: [{ name: 'Pump', quantity: 1, unit_rate: 50, currency }] });

describe('totals add up from the rounded lines', () => {
  it('adds two markups of 0.005 on 100.00 as 0.01 each', () => {
    const rows = footerMarkupTotals([markup('a', 0.005), markup('b', 0.005)], 100);
    expect(rows.map((r) => r.amount)).toEqual([0.01, 0.01]);
    expect(rows[1]!.runningTotal).toBeCloseTo(100.02, 9);
  });

  it.each([
    ['EUR', 0.335, 1.02, 0.1],
    ['JPY', 1000.5, 3003, 300],
    ['KWD', 1.2345, 3.705, 0.371],
  ])('rounds each line to the minor unit of %s', (currency, rate, direct, overhead) => {
    const lines = [1, 2, 3].map((i) => line(rate, { id: String(i) }));
    const cost = billDirectCost(lines, currency, []);
    expect(cost).toBeCloseTo(direct, 9);
    const scope = markupScopeOf(lines, currency, []);
    expect(footerMarkupTotals([markup('o', 10)], cost, scope)[0]!.amount).toBe(overhead);
    expect(footerTaxTotals([markup('t', 10, { category: 'tax' })], cost, 0, scope)[0]!.amount).toBe(overhead);
  });

  it('prices a foreign resource at its rate and leaves it out without one', () => {
    const p = line(100, { quantity: 2, unit_rate: 50, metadata: pump('USD') });
    expect(resourceAwareTotalInBase(p, 'EUR', [{ currency: 'USD', rate: 0.9 }])).toBe(90);
    expect(resourceAwareTotalInBase(p, 'EUR', [])).toBe(0);
  });

  it('keeps a typed price beside a foreign row of quantity zero', () => {
    const p = line(150, { metadata: { resources: [{ quantity: 0, unit_rate: 50, currency: 'USD' }] } });
    expect(resourceAwareTotalInBase(p, 'EUR', [])).toBe(150);
  });
});

describe('the Total cell of a line', () => {
  const t = (_key: string, o: Record<string, string>) => o.defaultValue!.replace(/\{\{(\w+)\}\}/g, (_m, k) => o[k]!);
  const cell = (context: object, over: object = {}) =>
    render(
      <TotalCellRenderer
        {...({ data: { fx_missing: [{ currency: 'USD', amount: '100.00' }], ...over }, valueFormatted: '20.00', context: { t, fxRates: [], ...context } } as unknown as ICellRendererParams)}
      />,
    );

  it('names the missing currency and opens the exchange rates', () => {
    const onOpenFxRateSettings = vi.fn();
    cell({ onOpenFxRateSettings });
    const badge = screen.getByRole('button', { name: /Not in the total, no exchange rate: 100.* USD\. Set exchange rate/ });
    expect(badge.textContent).toBe('USD');
    fireEvent.click(badge);
    expect(onOpenFxRateSettings).toHaveBeenCalledOnce();
  });

  it('is only the amount once the currency has a rate, and on a section', () => {
    const { container, unmount } = cell({ fxRates: [{ currency: 'USD', rate: 0.9 }] });
    expect(container.textContent).toBe('20.00');
    unmount();
    expect(cell({}, { _isSection: true }).container.textContent).toBe('20.00');
  });
});
