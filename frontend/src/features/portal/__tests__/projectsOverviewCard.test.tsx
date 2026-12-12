// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const apiMocks = vi.hoisted(() => ({ listMyOverview: vi.fn() }));
vi.mock('../api', async (importOriginal) => ({ ...(await importOriginal<typeof import('../api')>()), ...apiMocks }));

const { ProjectsOverviewCard } = await import('../ProjectsOverviewCard');
import type { PortalProjectOverview } from '../api';

function row(id: string, name: string, extra: Partial<PortalProjectOverview> = {}): PortalProjectOverview {
  return {
    id,
    name,
    project_code: null,
    next_milestone: null,
    late_milestones: 0,
    next_payment: null,
    overdue_payments: 0,
    outstanding: [],
    ...extra,
  };
}

function show(showPayments = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ProjectsOverviewCard showPayments={showPayments} />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ProjectsOverviewCard', () => {
  it('lists every project with its next milestone', async () => {
    apiMocks.listMyOverview.mockResolvedValue([
      row('a', 'Alpha', {
        next_milestone: { id: 'm', name: 'Walls', planned_date: '2026-12-30', expected_date: '2026-12-30', status: 'x', is_done: false, is_late: false, days_until: 9 },
      }),
      row('b', 'Beta'),
    ]);
    show();
    await waitFor(() => expect(screen.getAllByTestId('overview-row')).toHaveLength(2));
    expect(screen.getByText('Alpha')).toBeTruthy();
    expect(screen.getByText(/Walls/)).toBeTruthy();
  });

  it('stays hidden for a single project', async () => {
    apiMocks.listMyOverview.mockResolvedValue([row('a', 'Alpha')]);
    const { container } = show();
    await waitFor(() => expect(apiMocks.listMyOverview).toHaveBeenCalled());
    expect(container.querySelector('[data-testid="overview-row"]')).toBeNull();
  });
});
