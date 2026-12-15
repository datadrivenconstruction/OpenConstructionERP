// @ts-nocheck
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/** Portfolio KPI recalculation is reporting.distribute (manager); an editor sees it disabled with the reason. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn().mockResolvedValue({}), apiPost: vi.fn().mockResolvedValue({}) };
});

import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { ReportingPage } from './ReportingPage';

function recalcButton(role: string) {
  useAuthStore.setState({ userRole: role });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ReportingPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return screen.getByText('Recalculate KPIs').closest('button')!;
}

describe('ReportingPage recalculate control', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useProjectContextStore.setState({ activeProjectId: 'p-1', activeProjectName: 'Tower A' });
  });

  it('is enabled for a manager', () => {
    expect(recalcButton('manager')).toBeEnabled();
  });

  it('is disabled with the reason for an editor', () => {
    const btn = recalcButton('editor');
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'Only a manager or administrator can do this.');
  });
});
