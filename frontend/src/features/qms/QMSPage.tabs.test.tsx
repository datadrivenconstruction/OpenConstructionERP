import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/shared/hooks/useActiveProjectId', () => ({ useActiveProjectId: () => 'p-1' }));
vi.mock('@/shared/lib/permissionGates', () => ({ useHasPermission: () => true }));
vi.mock('@/shared/lib/projectList', () => ({
  fetchProjectList: vi.fn().mockResolvedValue([{ id: 'p-1', name: 'Tower A' }]),
}));
vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel: (s: { activeProjectId: string }) => unknown) => sel({ activeProjectId: 'p-1' }),
}));
vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    listITPPlans: vi.fn().mockResolvedValue({ items: [], total: 0, offset: 0, limit: 200 }),
    listInspections: vi.fn(),
    listNCRs: vi.fn(),
    listPunchItems: vi.fn(),
    listAudits: vi.fn(),
    createNCR: vi.fn(),
    fetchCOPQ: vi.fn().mockResolvedValue(null),
  };
});

import { listInspections, listNCRs, listPunchItems, listAudits, createNCR, fetchCOPQ } from './api';
import { QMSPage } from './QMSPage';

const page = (items: unknown[]) => ({ items, total: items.length, offset: 0, limit: 200 });

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <QMSPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const openTab = (name: RegExp) => fireEvent.click(screen.getByRole('tab', { name }));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listInspections).mockResolvedValue(page([]) as never);
  vi.mocked(listNCRs).mockResolvedValue(page([]) as never);
  vi.mocked(listPunchItems).mockResolvedValue(page([]) as never);
  vi.mocked(listAudits).mockResolvedValue(page([]) as never);
});

describe('QMSPage registers', () => {
  it('lists NCRs with a 0-decimal currency amount unchanged by the project currency', async () => {
    vi.mocked(listNCRs).mockResolvedValue(
      page([
        {
          id: 'n-1',
          project_id: 'p-1',
          title: 'Honeycombing on column C4',
          description: 'Voids',
          severity: 'major',
          status: 'open',
          raised_at: '2026-01-01T00:00:00Z',
          cost_impact_amount: '150000',
          cost_impact_currency: 'JPY',
        },
      ]) as never,
    );
    renderPage();
    await screen.findByText(/No ITP plans yet/i);
    openTab(/NCRs/i);
    expect(await screen.findByText('Honeycombing on column C4')).toBeInTheDocument();
    expect(screen.getByText(/150[,.\s]?000/)).toBeInTheDocument();
    expect(screen.queryByText(/150[,.\s]?000[.,]00/)).not.toBeInTheDocument();
  });

  it.each([
    [/Inspections/i, /No inspections scheduled/i],
    [/NCRs/i, /No non-conformance reports/i],
    [/Punch List/i, /No punch items/i],
    [/Audits/i, /No audits planned/i],
  ])('shows the empty state of the %s register', async (tabName, emptyText) => {
    renderPage();
    await screen.findByText(/No ITP plans yet/i);
    openTab(tabName);
    expect(await screen.findByText(emptyText)).toBeInTheDocument();
  });

  it.each([
    [/Inspections/i, listInspections],
    [/NCRs/i, listNCRs],
    [/Punch List/i, listPunchItems],
    [/Audits/i, listAudits],
  ] as const)('shows Retry, not an empty register, when the %s list fails', async (tabName, fn) => {
    vi.mocked(fn).mockRejectedValue(new Error('boom'));
    renderPage();
    await screen.findByText(/No ITP plans yet/i);
    openTab(tabName);
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument();
  });

  it('raises an NCR in the active project from the empty state', async () => {
    vi.mocked(createNCR).mockResolvedValue({ id: 'n-2' } as never);
    renderPage();
    await screen.findByText(/No ITP plans yet/i);
    openTab(/NCRs/i);
    await screen.findByText(/No non-conformance reports/i);
    fireEvent.click(screen.getAllByRole('button', { name: /Raise NCR/i })[0]!);
    const dialog = await screen.findByRole('dialog');
    const fields = within(dialog).getAllByRole('textbox');
    fireEvent.change(fields[0]!, { target: { value: 'Cracked slab edge' } });
    fireEvent.change(fields[1]!, { target: { value: 'Gridline B/4' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /^(Raise NCR|Create)$/i }));
    await waitFor(() =>
      expect(createNCR).toHaveBeenCalledWith(
        expect.objectContaining({ project_id: 'p-1', title: 'Cracked slab edge', description: 'Gridline B/4' }),
      ),
    );
  });

  it('shows one NCR cost row per currency and says which currency is left out of the total', async () => {
    vi.mocked(fetchCOPQ).mockResolvedValue({
      project_id: 'p-1',
      ncr_cost_total: '100',
      open_punch_count: 0,
      rework_cost_estimate: '0',
      copq_total: '100',
      currency: 'EUR',
      ncr_by_currency: { EUR: '100', JPY: '30000' },
      ncr_unconverted_currencies: ['JPY'],
      ncr_currency_mixed: true,
    } as never);
    renderPage();
    await screen.findByText(/No ITP plans yet/i);
    openTab(/NCRs/i);
    const block = await screen.findByTestId('qms-copq-ncr-by-currency');
    expect(block.querySelectorAll('li')).toHaveLength(2);
    expect(block).toHaveTextContent(/30[,.\s\u00a0\u202f]?000/);
    expect(block).toHaveTextContent(/no exchange rate set: JPY/i);
  });
});
