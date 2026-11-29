// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { CostResourceTable } from './CostResourceTable';

const t = ((key: string, opts?: { defaultValue?: string; count?: number }) =>
  (opts?.defaultValue ?? key).replace('{{count}}', String(opts?.count ?? ''))) as never;
const money = (n: number) => `${n.toFixed(2)} EUR`;

const components = [
  {
    name: 'Ready-mix concrete',
    type: 'material',
    unit: 'm3',
    quantity: '1.02',
    unit_rate: '95',
    available_variants: [
      { index: 0, label: 'C30/37', price: 120, price_per_unit: null },
      { index: 1, label: 'C20/25', price: 80, price_per_unit: null },
      { index: 2, label: 'C25/30', price: 95, price_per_unit: null },
    ],
    available_variant_stats: { min: 80, max: 120, mean: 98.33, median: 95, unit: 'm3', group: '', count: 3 },
  },
  { name: 'Truck mixer', type: 'equipment', unit_localized: 'Masch.-Std.', quantity: 0.5, unit_rate: 60 },
];

describe('CostResourceTable', () => {
  it('shows the variant count and range, and opens the list sorted by price with the rate variant marked', () => {
    render(<CostResourceTable components={components} money={money} t={t} />);
    const table = screen.getByRole('table');
    const chip = within(table).getByRole('button', { name: /3 variants/ });
    expect(chip.textContent).toContain('80.00 EUR – 120.00 EUR');
    fireEvent.click(chip);
    const labels = within(table).getAllByRole('listitem').map((li) => li.textContent ?? '');
    expect(labels.map((l) => l.slice(0, 6))).toEqual(['C20/25', 'C25/30', 'C30/37']);
    expect(labels[1]).toContain('In rate');
  });

  it('keeps unit and figures of a plain resource on one cell each', () => {
    render(<CostResourceTable components={components} money={money} t={t} />);
    const row = within(screen.getByRole('table')).getByText('Truck mixer').closest('tr')!;
    const cells = within(row).getAllByRole('cell');
    expect(cells[2]!.textContent).toBe('0.50Masch.-Std.');
    expect(cells[2]!.className).toContain('whitespace-nowrap');
    expect(cells[4]!.textContent).toBe('30.00 EUR');
  });
});
