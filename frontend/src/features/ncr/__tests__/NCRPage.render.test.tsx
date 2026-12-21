import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel: (s: { activeProjectId: string }) => unknown) => sel({ activeProjectId: 'p-1' }),
}));
vi.mock('@/shared/lib/projectList', () => ({
  fetchProjectList: vi.fn().mockResolvedValue([{ id: 'p-1', name: 'Tower A', currency: 'JPY' }]),
}));
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return { ...actual, fetchNCRs: vi.fn() };
});

import { fetchNCRs } from '../api';
import { NCRPage } from '../NCRPage';

const page = (items: unknown[]) => ({ items, total: items.length, offset: 0, limit: 200 });
const ncr = {
  id: 'n-1',
  project_id: 'p-1',
  ncr_number: 7,
  title: 'Honeycombing on column C4',
  description: 'Voids after stripping',
  ncr_type: 'workmanship',
  severity: 'major',
  status: 'identified',
  cost_impact: '150000',
  currency: 'JPY',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <NCRPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('NCRPage', () => {
  it('lists the project NCRs', async () => {
    vi.mocked(fetchNCRs).mockResolvedValue(page([ncr]) as never);
    renderPage();
    expect(await screen.findByText('Honeycombing on column C4')).toBeInTheDocument();
  });

  it('shows the first-run empty state', async () => {
    vi.mocked(fetchNCRs).mockResolvedValue(page([]) as never);
    renderPage();
    expect(await screen.findByText(/No NCRs yet/i)).toBeInTheDocument();
  });

  it('says nothing matches when a search hides every NCR', async () => {
    vi.mocked(fetchNCRs).mockResolvedValue(page([ncr]) as never);
    renderPage();
    await screen.findByText('Honeycombing on column C4');
    fireEvent.change(screen.getByRole('textbox', { name: /search/i }) ?? screen.getAllByRole('textbox')[0]!, {
      target: { value: 'zzz-no-such' },
    });
    expect(await screen.findByText(/No matching NCRs/i)).toBeInTheDocument();
  });

  it('shows a recovery card with Retry when the register fails to load', async () => {
    vi.mocked(fetchNCRs).mockRejectedValue(new Error('boom'));
    renderPage();
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument();
  });
});
