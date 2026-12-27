// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Certifying from the claims list also refreshes the claim's page, its lines
// and the contract dashboard, which stay cached while the list is open.

import { it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn() }));

vi.mock('@/shared/lib/api', async (original) => ({
  ...(await original<typeof import('@/shared/lib/api')>()),
  ...api,
}));
vi.mock('@/shared/hooks/useActiveProjectId', () => ({ useActiveProjectId: () => 'p-1' }));
vi.mock('@/features/insights', () => ({
  InsightsPanel: () => null,
  InsightsToggleButton: () => null,
  useModuleInsights: () => ({ open: false, toggle: vi.fn(), insights: [], kpis: [], series: [] }),
}));

import { useAuthStore } from '@/stores/useAuthStore';
import { ContractsPage } from './ContractsPage';
import { claimKey, claimLinesKey } from './claimQueries';

const CONTRACT = {
  id: 'ctr-1',
  code: 'C-001',
  title: 'Main works',
  contract_type: 'lump_sum',
  counterparty_type: 'client',
  counterparty_id: null,
  project_id: 'p-1',
  status: 'active',
  currency: 'EUR',
  total_value: '1000',
  retention_percent: '5',
  metadata: {},
};
const CLAIM = {
  id: 'claim-7',
  contract_id: 'ctr-1',
  claim_number: 'PC-0007',
  period_start: '2026-05-01',
  period_end: '2026-05-31',
  gross_amount: '400',
  retention_amount: '20',
  prior_claims_total: '0',
  net_due: '380',
  status: 'approved',
  currency: 'EUR',
  metadata: {},
};

it('refreshes the claim page, its lines and the contract dashboard', async () => {
  useAuthStore.setState({ userRole: 'manager' });
  api.apiGet.mockImplementation((path: string) => {
    if (path.startsWith('/v1/projects/')) return Promise.resolve([{ id: 'p-1', name: 'Riverside', currency: 'EUR' }]);
    if (path.startsWith('/v1/contracts/progress-claims/?'))
      return Promise.resolve({ items: [CLAIM], total: 1, offset: 0, limit: 200 });
    if (path.startsWith('/v1/contracts/contracts/?'))
      return Promise.resolve({ items: [CONTRACT], total: 1, offset: 0, limit: 200 });
    if (path.includes('?')) return Promise.resolve({ items: [], total: 0, offset: 0, limit: 200 });
    return Promise.resolve([]);
  });
  api.apiPost.mockResolvedValue({ ...CLAIM, status: 'certified' });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const stale = [claimKey('claim-7'), claimLinesKey('claim-7'), ['contracts', 'dashboard', 'ctr-1']];
  stale.forEach((key) => client.setQueryData(key, {}));
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/contracts?tab=claims']}>
        <ContractsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole('button', { name: 'Certify' }));

  await waitFor(() => stale.forEach((key) => expect(client.getQueryState(key)?.isInvalidated).toBe(true)));
  expect(api.apiPost).toHaveBeenCalledWith('/v1/contracts/progress-claims/claim-7/certify', expect.anything());
});
