// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The "New comparison" control follows the shared permission map, not a local role list. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(async () => []), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
});

import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { DrawingComparePage } from '../DrawingComparePage';

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DrawingComparePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useProjectContextStore.setState({ activeProjectId: 'p-1', activeProjectName: 'Tower A' });
});

describe('DrawingComparePage write gate', () => {
  it('lets an editor start a comparison', async () => {
    useAuthStore.setState({ userRole: 'editor' });
    renderPage();
    const btn = await waitFor(() => screen.getByTestId('drawing-compare-new-button'));
    expect(btn).toBeEnabled();
  });

  it('disables it for a viewer and says why', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    renderPage();
    const btn = await waitFor(() => screen.getByTestId('drawing-compare-new-button'));
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'Only an editor, manager or administrator can do this.');
  });

  it('refuses a role the old hardcoded list never named', async () => {
    useAuthStore.setState({ userRole: 'site_foreman' });
    renderPage();
    expect(await waitFor(() => screen.getByTestId('drawing-compare-new-button'))).toBeDisabled();
  });
});
