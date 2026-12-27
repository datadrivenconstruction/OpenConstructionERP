// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// An approved change order is already in the budget: the panel states what was
// approved and where it is, and must not read as a forecast of adding it again.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import type { SimulateImpactResponse } from './api';

const simulateImpact = vi.fn();
vi.mock('./api', () => ({
  simulateImpact: (...args: unknown[]) => simulateImpact(...args),
  publishScenario: vi.fn(),
}));

import { ImpactSimulator } from './ImpactSimulator';

const applied: SimulateImpactResponse = {
  order_id: 'co-1',
  code: 'CO-001',
  base_currency: 'EUR',
  as_of: '2026-08-22T09:00:00',
  co_cost_native: '12500.00',
  co_currency: 'EUR',
  co_cost_base: '12500.00',
  fx_converted: true,
  already_applied: true,
  approved_cost_base: '12500.00',
  approved_days: 4,
  cost: { budget_before: '1012500.00', budget_after: '1012500.00', delta: '0.00', pct_of_budget: 0 },
  schedule: {
    current_end_date: '2027-03-01', projected_end_date: '2027-03-01', days_added: 0, finish_moves: false,
  },
  evm: {
    bac_before: '1012500.00', bac_after: '1012500.00', eac_before: '1012500.00', eac_after: '1012500.00',
    vac_before: '0.00', vac_after: '0.00', spi: '1', cpi: '1',
  },
  boq: {
    item_count: 2, sections_added: 0, positions_added: 0, positions_applied: 2,
    target_boq_name: 'Main bill', target_boq_ambiguous: false,
  },
  notes: [],
};

function panel(status: string) {
  return <ImpactSimulator orderId="co-1" status={status} defaultCost="12500.00" defaultDays={4} canPublish={false} />;
}

describe('the impact preview of an applied change order', () => {
  afterEach(() => {
    cleanup();
    simulateImpact.mockReset();
  });

  it('states the recorded impact and the bill, not a forecast', async () => {
    simulateImpact.mockResolvedValue(applied);
    render(<QueryClientProvider client={new QueryClient()}>{panel('approved')}</QueryClientProvider>);

    expect(await screen.findByText(/Already in Main bill\. Positions: 2\./)).toBeInTheDocument();
    expect(screen.getByText('Applied')).toBeInTheDocument();
    expect(screen.getByText(/already included in the current budget/i)).toBeInTheDocument();
    expect(screen.getByText(/Approved amount/)).toBeInTheDocument();
    expect(screen.getByText('Approved extra days: 4.')).toBeInTheDocument();
    expect(screen.queryByText('Forecast')).not.toBeInTheDocument();
    expect(screen.queryByText(/Forecast as of/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Will add/)).not.toBeInTheDocument();
  });

  it('asks again once the order is approved', async () => {
    simulateImpact.mockResolvedValueOnce({
      ...applied, already_applied: false, approved_cost_base: null, approved_days: null,
      boq: { ...applied.boq, positions_added: 2, sections_added: 1, positions_applied: 0 },
    });
    simulateImpact.mockResolvedValueOnce(applied);
    const client = new QueryClient();
    const { rerender } = render(<QueryClientProvider client={client}>{panel('submitted')}</QueryClientProvider>);
    expect(await screen.findByText(/Will add 1 new section with 2 positions to Main bill\./)).toBeInTheDocument();

    rerender(<QueryClientProvider client={client}>{panel('approved')}</QueryClientProvider>);
    expect(await screen.findByText(/Already in Main bill\./)).toBeInTheDocument();
    expect(simulateImpact).toHaveBeenCalledTimes(2);
  });
});
