// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Markup } from './api';
import { canSettle, FINAL_PRICE, settleFinalPrice, type PricedLine } from './finalPrice';
import { footerMarkupTotals, footerTaxTotals } from './footerMarkups';

interface Vectors {
  tariff: Array<{ up_to: string | null; percentage: string }>;
  cases: Array<{ name: string; before: string; step: string; charges: Record<string, string>[]; amounts: string[]; total: string }>;
  refused: Array<{ name: string; charges: Record<string, string>[] }>;
}

const vectors = JSON.parse(
  readFileSync(resolve(process.cwd(), '../backend/tests/fixtures/final_price_vectors.json'), 'utf8'),
) as Vectors;

function line({ bands, percentage, ...metadata }: Record<string, string>): PricedLine {
  return {
    apply_to: FINAL_PRICE,
    markup_type: bands ? 'banded' : 'percentage',
    percentage,
    metadata: bands ? { ...metadata, bands: vectors.tariff } : metadata,
  };
}

describe('charges on the final price, the same examples as the server', () => {
  it.each(vectors.cases)('$name', (c) => {
    const result = settleFinalPrice(c.before, c.charges.map(line), c.step)!;
    expect(result.amounts.map(Number)).toEqual(c.amounts.map(Number));
    expect(Number(result.total)).toBe(Number(c.total));
  });

  it.each(vectors.refused)('refuses: $name', (c) => {
    expect(canSettle(c.charges.map(line))).toBe(false);
  });
});

function markup(id: string, over: Partial<Markup>): Markup {
  return {
    id,
    boq_id: 'b',
    name: id,
    markup_type: 'percentage',
    category: 'other',
    percentage: 0,
    fixed_amount: '0',
    apply_to: FINAL_PRICE,
    sort_order: 0,
    is_active: true,
    metadata: {},
    created_at: '',
    updated_at: '',
    ...over,
  };
}

describe('the bill footer', () => {
  const stack = [
    markup('bond', { markup_type: 'banded', metadata: { bands: vectors.tariff, rounding_step: '1' } }),
    markup('levy', { percentage: 5 }),
    markup('vat', { category: 'tax', percentage: 20, apply_to: 'cumulative' }),
    markup('tax', { percentage: 0.5 }),
    markup('overhead', { percentage: 25, apply_to: 'direct_cost', category: 'overhead' }),
  ];

  it('ends on the solved price whatever the order, with VAT on top', () => {
    const rows = footerMarkupTotals(stack, 800000);
    expect(rows.find((r) => r.id === 'bond')?.amount).toBe(14233);
    expect(rows[rows.length - 1]?.runningTotal).toBeCloseTo(1073262.43, 2);
    expect(footerTaxTotals(stack, 800000)[0]?.amount).toBe(214652.49);
  });

  it('charges the group on the sum of the printed lines', () => {
    const lines = [
      markup('overhead', { percentage: 7.35, apply_to: 'direct_cost', category: 'overhead' }),
      markup('risk', { percentage: 1.115, apply_to: 'cumulative', category: 'contingency' }),
      markup('levy', { percentage: 5 }),
    ];
    const rows = footerMarkupTotals(lines, 111111.1);
    for (const row of rows) expect(row.amount).toBe(Number(row.amount.toFixed(2)));
    const price = 111111.1 + rows.reduce((sum, row) => sum + row.amount, 0);
    expect(rows[2]?.amount).toBeCloseTo(price * 0.05, 1);
    expect(Math.abs(rows[2]!.amount - price * 0.05)).toBeLessThanOrEqual(0.005 + 1e-6);
  });
});
