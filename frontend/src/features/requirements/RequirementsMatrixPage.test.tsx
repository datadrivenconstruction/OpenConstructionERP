// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/shared/lib/api', () => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
  getAuthToken: vi.fn(),
  triggerDownload: vi.fn(),
}));
vi.mock('./api', async (orig) => ({
  ...(await orig()),
  fetchRequirementSets: vi.fn(),
  getMatrix: vi.fn(),
  exportRequirementsExcel: vi.fn(),
  exportEirMatrixExcel: vi.fn(),
}));
vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel) => sel({ activeProjectId: 'p1', activeProjectName: 'P' }),
}));

import { triggerDownload } from '@/shared/lib/api';
import { exportEirMatrixExcel, exportRequirementsExcel, fetchRequirementSets, getMatrix } from './api';
import { RequirementsMatrixPage } from './RequirementsMatrixPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <RequirementsMatrixPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  fetchRequirementSets.mockResolvedValue([{ id: 's1', name: 'Set A', project_id: 'p1' }]);
  getMatrix.mockResolvedValue({ deliverable_types: [], rows: [], coverage: 0 });
});

describe('RequirementsMatrixPage', () => {
  it('exports the active set as xlsx', async () => {
    const blob = new Blob(['x']);
    exportRequirementsExcel.mockResolvedValue(blob);
    renderPage();
    const btn = await screen.findByTestId('requirements-export');
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(triggerDownload).toHaveBeenCalledWith(blob, 'Set_A.xlsx'));
    expect(exportRequirementsExcel).toHaveBeenCalledWith('s1');
  });

  it('exports the whole matrix (set x deliverables)', async () => {
    const blob = new Blob(['m']);
    exportEirMatrixExcel.mockResolvedValue(blob);
    renderPage();
    const btn = await screen.findByTestId('requirements-export-matrix');
    fireEvent.click(btn);
    await waitFor(() => expect(triggerDownload).toHaveBeenCalledWith(blob, 'eir_matrix.xlsx'));
    expect(exportEirMatrixExcel).toHaveBeenCalledWith('p1', undefined);
  });

  it('surfaces an export failure instead of saving a fake file', async () => {
    exportRequirementsExcel.mockRejectedValue(new Error('Export failed (HTTP 403)'));
    renderPage();
    const btn = await screen.findByTestId('requirements-export');
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(exportRequirementsExcel).toHaveBeenCalled());
    expect(triggerDownload).not.toHaveBeenCalled();
  });
});
