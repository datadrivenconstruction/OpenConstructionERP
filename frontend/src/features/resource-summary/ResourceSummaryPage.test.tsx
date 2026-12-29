// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Every kind of resource has its own tab that leads to the requests, and the
// statement can be kept as it is.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';

const api = vi.hoisted(() => ({ getResourceStatement: vi.fn(), listResourceSnapshots: vi.fn(), saveResourceSnapshot: vi.fn() }));
vi.mock('./api', async (importOriginal) => ({ ...(await importOriginal<typeof import('./api')>()), ...api }));

import { ResourceSummaryPage } from './ResourceSummaryPage';

const group = (kind: string, label: string, name: string) => ({
  kind,
  kind_i18n_key: `price_breakdown.kind.${kind}`,
  label,
  line_count: 1,
  total_cost: '400.00',
  total_hours: null,
  lines: [{ kind, kind_i18n_key: '', name, unit: 'm2', quantity: '4.0000', cost: '400.00', position_count: 1 }],
});

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

function open(role: string) {
  useAuthStore.setState({ userRole: role });
  useProjectContextStore.setState({ activeProjectId: 'p1', activeProjectName: 'North' });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ResourceSummaryPage />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.getResourceStatement.mockReset().mockResolvedValue({
    project_id: 'p1',
    generated_at: '2026-12-01T10:00:00Z',
    currency: 'EUR',
    labor_hours: '0',
    total_cost: '800.00',
    line_count: 2,
    position_count: 2,
    groups: [group('material', 'Material', 'Concrete'), group('subcontractor', 'Subcontract', 'Roofer')],
  });
  api.listResourceSnapshots.mockReset().mockResolvedValue([]);
  api.saveResourceSnapshot.mockReset().mockResolvedValue({ id: 's1' });
});

describe('ResourceSummaryPage', () => {
  it('opens the subcontract resources in a tab and takes them to the requests', async () => {
    open('editor');
    fireEvent.click(await screen.findByRole('tab', { name: /Subcontract/ }));
    expect(screen.getByText('Roofer')).toBeInTheDocument();
    expect(screen.queryByText('Concrete')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Request prices' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/projects/p1/tenders/workspace?kind=subcontractor');
  });

  it('lets a manager save the statement and lists what was saved', async () => {
    open('manager');
    fireEvent.click(await screen.findByRole('button', { name: 'Save statement' }));
    await waitFor(() => expect(api.saveResourceSnapshot).toHaveBeenCalledWith('p1'));
    await waitFor(() => expect(api.listResourceSnapshots).toHaveBeenCalledTimes(2));
  });

  it('names the money left out of the total cost', async () => {
    api.getResourceStatement.mockResolvedValue({
      ...(await api.getResourceStatement()),
      fx_missing: [{ currency: 'USD', amount: '100.00', position_count: 1 }],
    });
    open('viewer');
    expect(await screen.findByText(/Not in the total, no exchange rate: 100.* USD/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Set exchange rate' })).toHaveAttribute('href', '/projects/p1/settings#fx-rates');
  });

  it('offers a viewer neither', async () => {
    open('viewer');
    await screen.findByText('Concrete');
    expect(screen.queryByRole('button', { name: 'Save statement' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Request prices' })).not.toBeInTheDocument();
  });
});
