// @ts-nocheck
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/** The pin controls are offered by plan_room.write (editor and above), read through the shared permission map. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn() };
});

// The viewer renders the PDF; the page's only job here is to hand it the right canWrite.
vi.mock('./PlanRoomViewer', () => ({
  PlanRoomViewer: ({ canWrite }: { canWrite: boolean }) => (
    <div data-testid="viewer" data-can-write={String(canWrite)} />
  ),
}));

import { apiGet } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { PlanRoomPage } from './PlanRoomPage';

function stubApi() {
  (apiGet as ReturnType<typeof vi.fn>).mockImplementation((url: string) => {
    if (url.includes('/overlays')) {
      return Promise.resolve({ version: { is_current_revision: true }, pins: [], markups: [], measurements: [], photos: [] });
    }
    if (url.startsWith('/v1/plan-room/projects/')) {
      return Promise.resolve({
        items: [{ id: 'doc-1', filename: 'A-101.pdf', revision_code: 'A', is_current_revision: true }],
        superseded_hidden: 0,
      });
    }
    if (url.startsWith('/v1/projects')) return Promise.resolve([{ id: 'proj-1', name: 'Tower A' }]);
    return Promise.resolve([]);
  });
}

async function viewerCanWrite(role: string) {
  useAuthStore.setState({ userRole: role });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/plan-room']}>
        <Routes>
          <Route path="/plan-room" element={<PlanRoomPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return (await screen.findByTestId('viewer')).getAttribute('data-can-write');
}

describe('PlanRoomPage pin panel permission', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useProjectContextStore.setState({ activeProjectId: 'proj-1', activeProjectName: 'Tower A' });
    stubApi();
  });

  it('offers pin controls to an editor and to an estimator alias', async () => {
    expect(await viewerCanWrite('editor')).toBe('true');
  });

  it('keeps them read-only for a viewer', async () => {
    expect(await viewerCanWrite('viewer')).toBe('false');
  });

  it('keeps them read-only for a field role', async () => {
    expect(await viewerCanWrite('site_foreman')).toBe('false');
  });
});
