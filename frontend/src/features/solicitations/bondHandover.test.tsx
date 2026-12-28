// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The premium of a bid bond enters the estimate when a person asks, and once; on award the bid bond is linked to
// the bonds of the contract.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { projectsApi } from '@/features/projects/api';
import * as guaranteesApi from '@/features/guarantees/api';
import { makeGuarantee } from '@/features/guarantees/testSupport';
import { useAuthStore } from '@/stores/useAuthStore';
import { BondsTab } from './BondsTab';
import { EstimateTab } from './EstimateTab';
import { solicitationsApi, type Bond, type EstimateLine, type Solicitation } from './api';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      String(opts?.defaultValue ?? key).replace(/\{\{(\w+)\}\}/g, (_m, n: string) => String(opts?.[n] ?? '')),
  }),
}));

const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 200 });
const row = { id: 's1', title: 'Water main', currency: 'USD', estimating_approved_at: '2026-01-01', bid_decision: 'bid' } as Solicitation;
const bond = (over: Partial<Bond> = {}): Bond => ({
  id: 'b1', reference: 'BB-1', currency: 'USD', face_amount: '50000', premium: '750.00', outcome: 'pending', release_status: 'held', review_flags: [], ...over,
});
const line = (over: Partial<EstimateLine> = {}): EstimateLine => ({
  id: 'l1', line_no: 1, kind: 'bond_premium', description: 'BB-1', unit: '', quantity: null, unit_cost: null, computed_amount: '750.00', ...over,
});

function show(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

beforeEach(() => {
  useAuthStore.setState({ userRole: 'manager' });
  vi.spyOn(projectsApi, 'list').mockResolvedValue([{ id: 'p1', name: 'Plant' }] as never);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useAuthStore.setState({ userRole: null });
});

describe('bond premium in the estimate', () => {
  const estimate = (status: string, bonds: Bond[], lines: EstimateLine[]) => {
    vi.spyOn(solicitationsApi, 'estimates').mockResolvedValue(
      page([{ id: 'e1', revision_no: 1, status, currency: 'USD', totals: { total: '0' } }]),
    );
    vi.spyOn(solicitationsApi, 'estimate').mockResolvedValue({ lines });
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page(bonds));
    return vi.spyOn(solicitationsApi, 'addBondPremium').mockResolvedValue(line());
  };

  it('offers each known premium in the currency of the estimate and adds it on request only', async () => {
    const add = estimate('draft', [bond(), bond({ id: 'b2', reference: 'BB-2', premium: null }), bond({ id: 'b3', reference: 'BB-3', currency: 'EUR' })], []);
    show(<EstimateTab row={row} />);
    const offered = await screen.findByTestId('bond-premiums');
    expect(within(offered).getAllByRole('button')).toHaveLength(1);
    expect(offered.textContent).toContain('BB-1');
    expect(add).not.toHaveBeenCalled();
    fireEvent.click(within(offered).getByRole('button'));
    await waitFor(() => expect(add).toHaveBeenCalledWith('e1', 'b1'));
  });

  it('stops offering a premium that is already a line', async () => {
    estimate('draft', [bond()], [line({ source_bond_id: 'b1' })]);
    show(<EstimateTab row={row} />);
    expect(await screen.findByText('Bond premium')).toBeInTheDocument();
    expect(screen.queryByTestId('bond-premiums')).toBeNull();
  });
});

describe('award of a bonded bid', () => {
  it('links the ticked payment and performance bonds we gave and leaves the linked ones out', async () => {
    vi.spyOn(solicitationsApi, 'bonds').mockResolvedValue(page([bond({ awarded_guarantee_ids: ['g-old'] })]));
    vi.spyOn(solicitationsApi, 'capacity').mockResolvedValue({ programs: [], unassigned_bonds: [] });
    vi.spyOn(solicitationsApi, 'programs').mockResolvedValue(page([]));
    vi.spyOn(guaranteesApi, 'fetchFacilities').mockResolvedValue([]);
    const register = vi.spyOn(guaranteesApi, 'fetchGuarantees').mockResolvedValue([
      makeGuarantee({ id: 'g-new', reference: 'PPB-1', guarantee_type: 'payment_performance_bond' }),
      makeGuarantee({ id: 'g-old', reference: 'PB-1' }),
      makeGuarantee({ id: 'g-ret', reference: 'RB-1', guarantee_type: 'retention_bond' }),
    ]);
    const link = vi.spyOn(solicitationsApi, 'linkAward').mockResolvedValue(bond());
    show(<BondsTab row={row} />);
    fireEvent.click(await screen.findByRole('button', { name: /Link to the contract bonds \(1\)/ }));
    const form = screen.getByTestId('link-award-form');
    await within(form).findByRole('option', { name: 'Plant' });
    fireEvent.change(within(form).getByLabelText('Project'), { target: { value: 'p1' } });
    const box = await within(form).findByRole('checkbox');
    expect(register).toHaveBeenCalledWith('p1', { direction: 'given' });
    expect(within(form).getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.click(box);
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(link).toHaveBeenCalledWith('b1', ['g-new']));
  });
});
