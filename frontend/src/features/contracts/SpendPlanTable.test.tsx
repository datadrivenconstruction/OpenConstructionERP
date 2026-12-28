// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('./sovBreakdownApi', async (original) => ({
  ...(await original<typeof import('./sovBreakdownApi')>()),
  getSpendPlan: get,
}));

import { SpendPlanTable } from './SpendPlanTable';

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SpendPlanTable contractId="c-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  get.mockReset();
});

describe('SpendPlanTable', () => {
  it('lists the months and what has no dates', async () => {
    get.mockResolvedValue({
      currency: 'EUR',
      months: [{ month: '2027-01', planned: '420.00', cumulative: '420.00' }],
      undated: '780.00',
      undated_lines: ['B'],
      total: '1200.00',
    });
    show();
    const table = await screen.findByTestId('spend-plan');
    expect(table.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(table).toHaveTextContent('Without schedule dates');
    expect(table).toHaveTextContent(/780/);
  });

  it('says what is missing when nothing is dated', async () => {
    get.mockResolvedValue({ currency: 'EUR', months: [], undated: '5', undated_lines: ['A'], total: '5' });
    show();
    expect(await screen.findByTestId('spend-plan')).toHaveTextContent('Link the mapped BOQ positions');
  });

  it('shows a failed request', async () => {
    get.mockRejectedValue(new Error('offline'));
    show();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});
