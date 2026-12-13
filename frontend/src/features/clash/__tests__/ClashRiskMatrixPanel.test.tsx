import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return { ...actual, clashApi: { ...actual.clashApi, riskMatrix: vi.fn() } };
});

import { clashApi } from '../api';
import { ClashRiskMatrixPanel } from '../ClashRiskMatrixPanel';

const riskMock = clashApi.riskMatrix as unknown as ReturnType<typeof vi.fn>;

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ClashRiskMatrixPanel projectId="p-1" />
    </QueryClientProvider>,
  );
}

const base = { project_id: 'p-1', currency: 'EUR', horizon_days: 30, generated_for: '2026-01-01', counts: {} };

describe('ClashRiskMatrixPanel', () => {
  it('renders ranked rows from the backend', async () => {
    riskMock.mockResolvedValue({
      ...base,
      items: [{
        clash_id: 'c1', severity: 'high', trade_a: 'MEP', trade_b: 'Struct', cost_impact: '1200.00',
        status: 'imminent', overlaps: true, overlap_days: 3, days_until_overlap: -1, gap_days: null,
        risk_score: '9.5', explanation: 'Overlap in progress',
      }],
    });
    renderPanel();
    await waitFor(() => expect(screen.getAllByTestId('clash-risk-row')).toHaveLength(1));
    expect(screen.getByText('Overlap in progress')).toBeTruthy();
    expect(riskMock).toHaveBeenCalledWith('p-1');
  });

  it('shows empty state', async () => {
    riskMock.mockResolvedValue({ ...base, items: [] });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('clash-risk-empty')).toBeTruthy());
  });

  it('shows error state', async () => {
    riskMock.mockRejectedValue(new Error('boom'));
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('clash-risk-error')).toBeTruthy());
  });
});
