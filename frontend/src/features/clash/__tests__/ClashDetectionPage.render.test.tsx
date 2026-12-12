import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const state = vi.hoisted(() => ({ projectId: 'p-1' as string | null }));

vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel: (s: Record<string, unknown>) => unknown) =>
    sel({ activeProjectId: state.projectId, activeProjectName: 'Tower A' }),
}));
vi.mock('@/shared/lib/useRoleGate', () => ({ useRoleGate: () => ({ allowed: true, reason: undefined }) }));
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    clashApi: {
      ...actual.clashApi,
      models: vi.fn(),
      listRuns: vi.fn(),
      createRun: vi.fn(),
      profiles: vi.fn().mockResolvedValue([]),
    },
  };
});

import { clashApi } from '../api';
import { ClashDetectionPage } from '../ClashDetectionPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ClashDetectionPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function runEnabled() {
  fireEvent.change(await screen.findByLabelText(/What to check for clashes/i), { target: { value: 'all' } });
  await waitFor(() => expect(screen.getByRole('button', { name: /Run clash detection/i })).not.toBeDisabled());
}

beforeEach(() => {
  vi.clearAllMocks();
  state.projectId = 'p-1';
  vi.mocked(clashApi.models).mockResolvedValue([
    { id: 'm-1', name: 'Architecture.rvt', element_count: 120, status: 'ready' },
    { id: 'm-2', name: 'MEP.rvt', element_count: 80, status: 'ready' },
  ]);
  vi.mocked(clashApi.listRuns).mockResolvedValue([]);
  vi.mocked(clashApi.createRun).mockResolvedValue({
    id: 'r-1', status: 'completed', total_clashes: 3, element_count: 200,
  } as never);
});

describe('ClashDetectionPage', () => {
  it('renders the models and the run action', async () => {
    renderPage();
    expect(await screen.findByText(/Architecture/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Run clash detection/i })).toBeInTheDocument();
    expect(screen.getByText(/No runs yet/i)).toBeInTheDocument();
  });

  it('shows the no-project empty state', () => {
    state.projectId = null;
    renderPage();
    expect(screen.getByText(/No active project/i)).toBeInTheDocument();
  });

  it('shows the no-models empty state', async () => {
    vi.mocked(clashApi.models).mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText(/No parsed BIM models in this project/i)).toBeInTheDocument();
  });

  it('starts a run on the selected models', async () => {
    renderPage();
    await runEnabled();
    fireEvent.click(screen.getByRole('button', { name: /Run clash detection/i }));
    await waitFor(() =>
      expect(clashApi.createRun).toHaveBeenCalledWith(
        'p-1',
        expect.objectContaining({ model_ids: expect.arrayContaining(['m-1', 'm-2']), clash_type: 'both', mode: 'all' }),
      ),
    );
  });

  it('surfaces a failed run request as an error toast', async () => {
    vi.mocked(clashApi.createRun).mockRejectedValue(new Error('engine offline'));
    renderPage();
    await runEnabled();
    fireEvent.click(screen.getByRole('button', { name: /Run clash detection/i }));
    const { useToastStore } = await import('@/stores/useToastStore');
    await waitFor(() =>
      expect(useToastStore.getState().toasts.some((x) => x.title === 'engine offline' && x.type === 'error')).toBe(true),
    );
  });
});
