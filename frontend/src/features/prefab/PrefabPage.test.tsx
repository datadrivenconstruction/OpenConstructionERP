/**
 * The prefab board against a mocked API: columns by stage, the empty state of a
 * project with no units, and the failure card with its retry.
 */
import type { ReactNode } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { PrefabPage } from './PrefabPage';

const { apiGetMock, projectsMock } = vi.hoisted(() => ({ apiGetMock: vi.fn(), projectsMock: vi.fn() }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: apiGetMock, apiPost: vi.fn(), apiPut: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
});
vi.mock('@/shared/lib/projectList', () => ({ fetchProjectList: projectsMock }));

const STAGES = ['design', 'approved_for_production', 'in_production', 'qa', 'dispatched', 'delivered', 'installed'];

function unit(id: string, ref: string, status: string) {
  return {
    id, project_id: 'p1', ref, unit_type: 'panel', status, target_install_date: null, drawing_ref: null,
    bim_element_ids: null, notes: null, created_by: null, qr_token: 'tok-' + id, created_at: '2026-10-01T10:00:00Z',
    updated_at: '2026-10-01T10:00:00Z', boq_position_id: null, assembly_id: null, cost_basis: null,
    cost_source: null, completed_fraction: null, earned_value: null,
  };
}

function board(units: ReturnType<typeof unit>[]) {
  return {
    project_id: 'p1',
    total: units.length,
    columns: STAGES.map((stage) => {
      const mine = units.filter((u) => u.status === stage);
      return { stage, count: mine.length, units: mine };
    }),
  };
}

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/projects/p1/prefab']}>
        <Routes>
          <Route path="/projects/:projectId/prefab" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function route(units: ReturnType<typeof unit>[]) {
  return (path: string) => {
    if (path.includes('/prefab/board/')) return Promise.resolve(board(units));
    if (path.includes('/prefab/stats/')) return Promise.resolve({ total: units.length, by_status: {}, by_type: {} });
    return Promise.resolve([]);
  };
}

beforeEach(() => {
  apiGetMock.mockReset();
  projectsMock.mockReset();
  projectsMock.mockResolvedValue([{ id: 'p1', name: 'Tower A' }]);
  useProjectContextStore.setState({ activeProjectId: null, activeProjectName: '' });
});

describe('PrefabPage', () => {
  it('puts each unit in the column of its stage', async () => {
    apiGetMock.mockImplementation(route([unit('u1', 'PNL-101', 'qa'), unit('u2', 'PNL-102', 'design')]));
    wrap(<PrefabPage />);
    expect(await screen.findByText('PNL-101')).toBeInTheDocument();
    expect(screen.getByText('PNL-102')).toBeInTheDocument();
  });

  it('invites the first unit when the project has none', async () => {
    apiGetMock.mockImplementation(route([]));
    wrap(<PrefabPage />);
    expect(await screen.findByText('No units yet')).toBeInTheDocument();
  });

  it('shows a failure card, not an empty board, and retries', async () => {
    let fail = true;
    const healthy = route([unit('u1', 'PNL-101', 'qa')]);
    apiGetMock.mockImplementation((path: string) =>
      fail && path.includes('/prefab/board/') ? Promise.reject(new Error('boom')) : healthy(path),
    );
    wrap(<PrefabPage />);
    const retry = await screen.findByRole('button', { name: /retry/i });
    expect(screen.queryByText('No units yet')).toBeNull();
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByText('PNL-101')).toBeInTheDocument();
  });
});
