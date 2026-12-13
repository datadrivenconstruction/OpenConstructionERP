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
    listITPPlans: vi.fn(),
    listPunchItems: vi.fn().mockResolvedValue({ items: [], total: 0, offset: 0, limit: 200 }),
    createITPPlan: vi.fn(),
    fetchCOPQ: vi.fn().mockResolvedValue(null),
  };
});

import { listITPPlans, createITPPlan } from './api';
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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listITPPlans).mockResolvedValue(
    page([
      { id: 'i-1', project_id: 'p-1', name: 'Slab pour ITP', work_type: 'concrete', status: 'draft' },
    ]) as never,
  );
  vi.mocked(createITPPlan).mockResolvedValue({ id: 'i-2' } as never);
});

describe('QMSPage', () => {
  it('renders the ITP register with its plans', async () => {
    renderPage();
    expect(await screen.findByText('Slab pour ITP')).toBeInTheDocument();
  });

  it('shows the empty state when there are no plans', async () => {
    vi.mocked(listITPPlans).mockResolvedValue(page([]) as never);
    renderPage();
    expect(await screen.findByText(/No ITP plans yet/i)).toBeInTheDocument();
  });

  it('shows the recovery card with Retry when the register fails to load', async () => {
    vi.mocked(listITPPlans).mockRejectedValue(new Error('boom'));
    renderPage();
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument();
  });

  it('creates an ITP plan from the header action', async () => {
    renderPage();
    await screen.findByText('Slab pour ITP');
    fireEvent.click(screen.getAllByRole('button', { name: /New ITP Plan/i })[0]!);
    const dialog = await screen.findByRole('dialog');
    const inputs = within(dialog).getAllByRole('textbox');
    fireEvent.change(inputs[0]!, { target: { value: 'Rebar ITP' } });
    fireEvent.change(inputs[1]!, { target: { value: 'concrete' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /^Create$/i }));
    await waitFor(() =>
      expect(createITPPlan).toHaveBeenCalledWith(
        expect.objectContaining({ project_id: 'p-1', name: 'Rebar ITP', work_type: 'concrete' }),
      ),
    );
  });
});
