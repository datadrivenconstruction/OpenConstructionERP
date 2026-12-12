// @ts-nocheck
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const navigateMock = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => navigateMock };
});
import { useProjectContextStore } from '@/stores/useProjectContextStore';

vi.mock('@/shared/lib/api', () => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiPut: vi.fn(() => Promise.resolve({})),
  apiDelete: vi.fn(),
}));
vi.mock('@/shared/lib/projectList', () => ({
  fetchProjectList: vi.fn(() => Promise.resolve([{ id: 'p1', name: 'P1' }])),
}));
vi.mock('./federationWorkspaceApi', () => ({
  federationWorkspaceApi: { patchMember: vi.fn(() => Promise.resolve({})) },
}));
vi.mock('./FederationTypeTree', () => ({ FederationTypeTree: () => null }));

import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { federationWorkspaceApi } from './federationWorkspaceApi';
import { FederationsPage } from './FederationsPage';

const detail = {
  id: 'f1',
  project_id: 'p1',
  name: 'Fed',
  description: null,
  shared_units: 'm',
  origin_offset: { x: 0, y: 0, z: 0 },
  members: [
    { id: 'm1', bim_model_id: 'bm1', discipline: 'arch', color_hint: null, visible: true, z_order: 0 },
  ],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <FederationsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('FederationsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useProjectContextStore.setState({ activeProjectId: 'p1' });
    useAuthStore.setState({ userRole: 'manager' });
  });

  it('shows an error state with retry when the list fails', async () => {
    apiGet.mockRejectedValue(new Error('boom'));
    renderPage();
    expect(await screen.findByRole('alert')).toBeTruthy();
  });

  it('visibility toggle PATCHes the member', async () => {
    apiGet.mockImplementation((url: string) => {
      if (url.includes('/federations/?')) {
        return Promise.resolve({ items: [{ ...detail, member_count: 1 }], total: 1 });
      }
      if (url.endsWith('/federations/f1')) return Promise.resolve(detail);
      if (url.startsWith('/v1/bim-hub/?')) return Promise.resolve({ items: [] });
      return Promise.resolve({});
    });
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.open'));
    fireEvent.click(await screen.findByTestId('federation-toggle-visible-bm1'));
    await waitFor(() =>
      expect(federationWorkspaceApi.patchMember).toHaveBeenCalledWith('f1', 'bm1', { visible: false }),
    );
  });

  function mockApi() {
    apiGet.mockImplementation((url: string) => {
      if (url.includes('/federations/?')) {
        return Promise.resolve({ items: [{ ...detail, member_count: 1 }], total: 1 });
      }
      if (url.endsWith('/federations/f1')) return Promise.resolve(detail);
      if (url.startsWith('/v1/bim-hub/?')) return Promise.resolve({ items: [] });
      return Promise.resolve({});
    });
  }

  it('edit saves metadata via PUT', async () => {
    mockApi();
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.open'));
    fireEvent.click(await screen.findByTestId('federation-edit'));
    fireEvent.change(screen.getByLabelText('bim.federation.field_name'), { target: { value: 'Renamed' } });
    fireEvent.click(screen.getByTestId('federation-edit-save'));
    await waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/v1/bim-hub/federations/f1', {
        name: 'Renamed',
        description: null,
        shared_units: 'm',
      }),
    );
  });

  it('drawer links to the federation workspace', async () => {
    mockApi();
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.open'));
    fireEvent.click(await screen.findByTestId('federation-open-workspace'));
    expect(navigateMock).toHaveBeenCalledWith('/bim/federations/f1');
  });

  it('viewer cannot edit, toggle visibility or create', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    mockApi();
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.open'));
    expect((await screen.findByTestId('federation-edit')).hasAttribute('disabled')).toBe(true);
    expect(screen.getByTestId('federation-toggle-visible-bm1').hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('bim.federation.new').closest('button')!.hasAttribute('disabled')).toBe(true);
  });

  it('shows the server message inline when the name is a duplicate', async () => {
    mockApi();
    apiPost.mockRejectedValue(new Error('A federation with this name already exists in the project'));
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.new'));
    fireEvent.change(await screen.findByPlaceholderText('bim.federation.placeholder_name'), { target: { value: 'Fed' } });
    fireEvent.click(screen.getByText('bim.federation.create'));
    expect(await screen.findByText(/already exists/)).toBeTruthy();
  });

  it('drawer uses theme surface (dark mode) and no beta banner', async () => {
    mockApi();
    renderPage();
    fireEvent.click(await screen.findByText('bim.federation.open'));
    const dialog = await screen.findByRole('dialog');
    expect(dialog.className).not.toContain('bg-white');
    expect(dialog.className).toContain('bg-surface-elevated');
    expect(screen.queryByText(/work in progress/i)).toBeNull();
  });
});
