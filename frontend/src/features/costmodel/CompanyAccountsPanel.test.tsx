// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// One account side by side in several projects, each in its own currency.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const company = vi.hoisted(() => ({
  list: vi.fn(), listAll: vi.fn(), create: vi.fn(), update: vi.fn(), compare: vi.fn(), useInProject: vi.fn(),
}));
vi.mock('./companyAccountsApi', () => ({ companyAccountsApi: company }));
vi.mock('./api', () => ({ costModelApi: { getSpineAccounts: () => Promise.resolve([{ id: 'x', company_account_id: 'c2' }]) } }));

import { useAuthStore } from '@/stores/useAuthStore';
import { CompanyAccountsPanel } from './CompanyAccountsPanel';

const figures = (name: string, currency: string, estimate: string) => ({
  project_id: name, project_name: name, currency, mixed_currency: false, cost_lines: 1,
  estimate, budget: '0', committed: '0', actual: '0',
});

function open() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanyAccountsPanel projectId="p1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  company.list.mockReset().mockResolvedValue([
    { id: 'c1', code: '700', title: 'Overheads', is_active: true },
    { id: 'c2', code: '800', title: 'Fees', is_active: true },
  ]);
  company.compare.mockReset().mockResolvedValue({
    account: { id: 'c1', code: '700', title: 'Overheads', is_active: true },
    projects: [figures('North', 'EUR', '1200.50'), figures('South', 'CHF', '900')],
    truncated: false,
  });
  company.useInProject.mockReset().mockResolvedValue({ id: 'a1' });
  company.update.mockReset().mockResolvedValue({});
});

describe('CompanyAccountsPanel', () => {
  it('offers only the accounts this project does not use yet', async () => {
    useAuthStore.setState({ userRole: 'editor' });
    open();
    await screen.findByText('Fees');
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Use in this project' })).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: 'Use in this project' }));
    await waitFor(() => expect(company.useInProject).toHaveBeenCalledWith('p1', 'c1'));
    expect(screen.queryByRole('button', { name: 'Create' })).toBeNull();
  });

  it('compares projects, each in its own currency and without a total', async () => {
    useAuthStore.setState({ userRole: 'manager' });
    open();
    fireEvent.click(await screen.findByRole('button', { name: /Overheads/ }));
    const table = await screen.findByTestId('company-account-comparison');
    expect(table.textContent).toMatch(/North.*1.?200.*(€|EUR)/);
    expect(table.textContent).toMatch(/South.*900.*CHF|South.*CHF.*900/);
    expect((table as HTMLTableElement).tBodies[0]!.rows).toHaveLength(2);
  });

  it('archives only after confirmation', async () => {
    useAuthStore.setState({ userRole: 'manager' });
    open();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Archive' }))[0]!);
    const dialog = await screen.findByRole('alertdialog');
    expect(company.update).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }));
    await waitFor(() => expect(company.update).toHaveBeenCalledWith('c1', { is_active: false }));
  });

  it('shows archived accounts on request and restores one', async () => {
    useAuthStore.setState({ userRole: 'manager' });
    company.listAll.mockResolvedValue([{ id: 'c9', code: '900', title: 'Old plant', is_active: false }]);
    open();
    await screen.findByText('Fees');
    expect(screen.queryByText('Old plant')).toBeNull();
    fireEvent.click(screen.getByLabelText('Show archived accounts'));
    await screen.findByText('Old plant');
    expect(screen.queryByRole('button', { name: 'Use in this project' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
    await waitFor(() => expect(company.update).toHaveBeenCalledWith('c9', { is_active: true }));
  });
});
