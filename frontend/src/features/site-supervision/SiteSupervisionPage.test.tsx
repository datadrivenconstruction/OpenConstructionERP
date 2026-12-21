/**
 * The supervision screen against a mocked API: visits list, the empty and
 * error states of the list, and the project-less state.
 */
import type { ReactNode } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { SiteSupervisionPage } from './SiteSupervisionPage';

const { apiGetMock, projectsMock } = vi.hoisted(() => ({ apiGetMock: vi.fn(), projectsMock: vi.fn() }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: apiGetMock, apiPost: vi.fn(), apiPut: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
});
vi.mock('@/shared/lib/projectList', () => ({ fetchProjectList: projectsMock }));

const VISIT = {
  id: 'v1',
  project_id: 'p1',
  planned_date: '2026-11-02',
  actual_date: null,
  visitor: 'Dr. Weber',
  discipline: 'structure',
  status: 'planned',
  summary: 'Slab pour check',
  photo_refs: [],
  metadata: {},
  created_by: null,
  created_at: '2026-10-01T10:00:00Z',
  updated_at: '2026-10-01T10:00:00Z',
};

function wrap(ui: ReactNode, path = '/projects/p1/site-supervision') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/projects/:projectId/site-supervision" element={ui} />
          <Route path="/site-supervision" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  apiGetMock.mockReset();
  projectsMock.mockReset();
  projectsMock.mockResolvedValue([{ id: 'p1', name: 'Tower A' }]);
  useProjectContextStore.setState({ activeProjectId: null, activeProjectName: '' });
});

describe('SiteSupervisionPage', () => {
  it('lists the visits of the project', async () => {
    apiGetMock.mockImplementation((path: string) =>
      Promise.resolve(path.includes('/visits/') ? [VISIT] : { disciplines: [], visit_statuses: [], entry_categories: [], entry_statuses: [] }),
    );
    wrap(<SiteSupervisionPage />);
    expect(await screen.findByText('Dr. Weber')).toBeInTheDocument();
    expect(apiGetMock.mock.calls.some(([p]) => String(p).includes('project_id=p1'))).toBe(true);
  });

  it('tells a project with no visits how to start', async () => {
    apiGetMock.mockImplementation((path: string) => Promise.resolve(path.includes('/visits/') ? [] : {}));
    wrap(<SiteSupervisionPage />);
    expect(await screen.findByText('No supervision visits yet')).toBeInTheDocument();
  });

  it('offers a retry when the visits cannot be loaded, and recovers', async () => {
    let fail = true;
    apiGetMock.mockImplementation((path: string) => {
      if (path.includes('/visits/')) return fail ? Promise.reject(new Error('boom')) : Promise.resolve([VISIT]);
      return Promise.resolve({});
    });
    wrap(<SiteSupervisionPage />);
    expect(await screen.findByText('Could not load supervision visits.')).toBeInTheDocument();
    expect(screen.queryByText('No supervision visits yet')).toBeNull();
    fail = false;
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Dr. Weber')).toBeInTheDocument();
  });

  it('asks for a project when none exists', async () => {
    projectsMock.mockResolvedValue([]);
    apiGetMock.mockResolvedValue({});
    wrap(<SiteSupervisionPage />, '/site-supervision');
    expect(await screen.findByText('Please select a project first')).toBeInTheDocument();
    expect(apiGetMock.mock.calls.some(([p]) => String(p).includes('/visits/'))).toBe(false);
  });
});
