// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The comparison table narrowed by section, search and ticked lines: the totals
// above it follow exactly the lines in view.

import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { BidComparisonTable } from '../TenderingPage';
import type { ComponentProps } from 'react';

const line = (id: string, ordinal: string, description: string, sec: [string, string, string], budget: number, a: number, b: number | null) => ({
  position_id: id,
  ordinal,
  description,
  unit: 'm2',
  budget_quantity: 1,
  budget_rate: budget,
  budget_total: budget,
  section_id: sec[0],
  section_ordinal: sec[1],
  section_title: sec[2],
  bids: [
    { bid_id: 'a', company_name: 'Alpha', unit_rate: a, total: a, deviation_pct: 0, priced: true },
    { bid_id: 'b', company_name: 'Beta', unit_rate: b, total: b, deviation_pct: 0, priced: b !== null },
  ],
});

const total = (bid_id: string, company_name: string, value: number) => ({
  bid_id, company_name, total: value, currency: 'USD', deviation_pct: 0, status: 'submitted',
});

const COMPARISON = {
  package_id: 'pk1',
  package_name: 'Garden',
  bid_count: 2,
  bid_companies: ['Alpha', 'Beta'],
  budget_total: 600,
  rows: [
    line('p1', '01.01', 'Pavers', ['s1', '01', 'Hardscape'], 100, 110, 90),
    line('p2', '01.02', 'Edging', ['s1', '01', 'Hardscape'], 200, 210, null),
    line('p3', '02.01', 'Trees', ['s2', '02', 'Softscape'], 300, 290, 310),
  ],
  bid_totals: [total('a', 'Alpha', 610), total('b', 'Beta', 400)],
};

const mount = (over: Partial<ComponentProps<typeof BidComparisonTable>['comparison']> = {}) =>
  render(
    <MemoryRouter>
      <BidComparisonTable comparison={{ ...COMPARISON, ...over }} currency="USD" />
    </MemoryRouter>,
  );
const lines = () => screen.queryAllByTestId('comparison-line').map((r) => r.textContent ?? '');
const summary = (bid: string) => screen.getByTestId(`summary-${bid}`).textContent ?? '';

afterEach(cleanup);

describe('comparison table filters', () => {
  it('names the lowest complete bid, not the one that left a line out', () => {
    mount();
    expect(lines()).toHaveLength(3);
    expect(summary('a')).toContain('Lowest');
    expect(summary('b')).not.toContain('Lowest');
    expect(summary('b')).toContain('Not priced: 1');
  });

  it('narrows to one section and totals only that section', () => {
    mount();
    fireEvent.click(within(screen.getByTestId('section-picker')).getByLabelText(/Hardscape/));
    expect(lines()).toHaveLength(1);
    expect(lines()[0]).toContain('Trees');
    expect(summary('a')).toContain('290');
  });

  it('finds lines by text and by missing price', () => {
    mount();
    fireEvent.change(screen.getByLabelText('Find a line by text or number'), { target: { value: 'pav' } });
    expect(lines()).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('Find a line by text or number'), { target: { value: '' } });
    fireEvent.click(screen.getByLabelText('Only lines with missing prices'));
    expect(lines()).toHaveLength(1);
    expect(lines()[0]).toContain('Edging');
  });

  it('totals the ticked lines and can tick or clear all', () => {
    mount();
    fireEvent.click(screen.getByLabelText('01.01 Pavers'));
    expect(lines()).toHaveLength(3);
    expect(summary('b')).toContain('90');
    expect(summary('b')).toContain('Lowest');
    fireEvent.click(screen.getByText('Clear selection'));
    expect(summary('a')).toContain('610');
    fireEvent.click(screen.getByLabelText('Select all'));
    expect(screen.getByLabelText('Only ticked lines (3)')).toBeTruthy();
  });

  it('does not hide the other lines on the next tick after the last one was unticked', () => {
    mount();
    fireEvent.click(screen.getByLabelText('01.01 Pavers'));
    fireEvent.click(screen.getByLabelText('Only ticked lines (1)'));
    expect(lines()).toHaveLength(1);
    fireEvent.click(screen.getByLabelText('01.01 Pavers'));
    expect(lines()).toHaveLength(3);
    fireEvent.click(screen.getByLabelText('01.02 Edging'));
    expect(lines()).toHaveLength(3);
  });

  it('shows section totals with the lowest bid marked', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: 'Section totals' }));
    expect(lines()).toHaveLength(0);
    const rows = screen.getAllByTestId('comparison-section');
    expect(rows).toHaveLength(2);
    expect(rows[1]!.querySelector('[data-lowest]')!.textContent).toContain('290');
  });
});

describe('the chart follows the table', () => {
  const pick = () => fireEvent.click(within(screen.getByTestId('section-picker')).getByLabelText(/Softscape/));

  it('says what a partial chart covers and marks the bid that left a line out', () => {
    mount();
    expect(screen.queryByTestId('bid-chart-coverage')).toBeNull();
    pick();
    expect(screen.getByTestId('bid-chart-coverage').textContent).toBe(
      'Partial totals, not whole bids (Sections: 1 of 2, Lines: 2)',
    );
    expect(screen.getAllByTestId('bid-chart-incomplete').map((e) => e.textContent)).toEqual(['Not priced: 1']);
    expect(screen.getByText('Whole bids, all lines')).toBeTruthy();
  });

  it('drops the incomplete mark when the open line is outside the selection', () => {
    mount();
    fireEvent.click(screen.getByLabelText('02.01 Trees'));
    expect(screen.getByTestId('bid-chart-coverage').textContent).toContain('Lines: 1');
    expect(screen.queryByTestId('bid-chart-incomplete')).toBeNull();
  });

  it('groups bidders and our estimate per section', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: 'Section totals' }));
    const groups = screen.getAllByTestId('section-chart-group');
    expect(groups).toHaveLength(2);
    expect(within(groups[0]!).getByTestId('section-bar-estimate').textContent).toContain('300');
    expect(within(groups[0]!).getByTestId('section-bar-b').textContent).toContain('Not priced: 1');
    expect(within(groups[1]!).getByTestId('section-bar-b').textContent).not.toContain('Not priced');
  });

  it('explains a hand-entered budget only when it differs from the lines', () => {
    mount({ budget_total: 750, budget_computed: 600, budget_override: 750 });
    const note = screen.getByTestId('comparison-budget-override').textContent!;
    expect(note).toContain('750');
    expect(note).toContain('600');
    cleanup();
    mount({ budget_total: 600, budget_computed: 600, budget_override: 600 });
    expect(screen.queryByTestId('comparison-budget-override')).toBeNull();
  });
});
