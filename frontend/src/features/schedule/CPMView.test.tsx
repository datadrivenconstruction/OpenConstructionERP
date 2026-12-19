// @ts-nocheck
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const state = vi.hoisted(() => ({ cut: null as null | { items: unknown[]; total: number } }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock('@/shared/lib/apiHelpers', async () => {
  const actual = await vi.importActual('@/shared/lib/apiHelpers');
  return {
    ...actual,
    fetchAllPages: (fetchPage, options) =>
      state.cut
        ? Promise.resolve({ items: state.cut.items, truncated: true, ceiling: 2, total: state.cut.total })
        : actual.fetchAllPages(fetchPage, options),
  };
});

import { apiGet } from '@/shared/lib/api';
import { CPMView } from './CPMView';

const row = (i: number) => ({
  id: `a${i}`,
  wbs_code: `W${i}`,
  name: `Activity ${i}`,
  duration_days: 1,
  early_start: 0,
  early_finish: 1,
  late_start: 0,
  late_finish: 1,
  total_float: 0,
  is_critical: false,
  resources: [],
});

function renderIt() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <CPMView scheduleId="s1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('CPMView activity rows', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.cut = null;
  });

  it('reads every page instead of stopping at the first 1000 rows', async () => {
    const all = Array.from({ length: 1200 }, (_, i) => row(i));
    apiGet.mockImplementation((url: string) => {
      const q = new URLSearchParams(url.split('?')[1] ?? '');
      const offset = Number(q.get('offset') ?? 0);
      const limit = Number(q.get('limit') ?? 1000);
      return Promise.resolve({ items: all.slice(offset, offset + limit), total: all.length, offset, limit });
    });
    renderIt();
    expect(await screen.findByText('Activity 1199')).toBeInTheDocument();
    expect(screen.queryByTestId('cpm-rows-truncated')).toBeNull();
  });

  it('says how much it shows when the row ceiling cuts the schedule', async () => {
    state.cut = { items: [row(0), row(1)], total: 5 };
    renderIt();
    const notice = await screen.findByTestId('cpm-rows-truncated');
    await waitFor(() => expect(notice.textContent).toMatch(/2.*5/));
  });
});
