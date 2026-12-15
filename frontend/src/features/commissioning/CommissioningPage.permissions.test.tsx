// @ts-nocheck
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/** Commissioning a system needs commissioning.commission (manager); a viewer sees the action disabled with the reason. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import { useAuthStore } from '@/stores/useAuthStore';
import { SystemCard } from './CommissioningPage';

const system = {
  id: 's-1',
  project_id: 'p-1',
  name: 'AHU-01',
  system_type: 'hvac',
  tag: 'AHU-01',
  location: null,
  description: null,
  status: 'in_progress',
  commissioned_at: null,
  commissioned_by: null,
  created_by: null,
  metadata: {},
  readiness: {
    defined: true,
    readiness_pct: 100,
    readiness_level: 'green',
    can_commission: true,
    blocking_reasons: [],
  },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderCard(role: string, canCommission: boolean) {
  useAuthStore.setState({ userRole: role });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <SystemCard
          system={system}
          projectName="Tower A"
          canCommission={canCommission}
          onCommission={vi.fn()}
          onDelete={vi.fn()}
          onAfterChange={vi.fn()}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getAllByText('AHU-01')[0]);
  return screen.getByText('Commission system').closest('button')!;
}

describe('SystemCard commission action', () => {
  beforeEach(() => vi.clearAllMocks());

  it('is enabled for a manager', () => {
    expect(renderCard('manager', true)).toBeEnabled();
  });

  it('stays visible but disabled, with the reason, for a viewer', () => {
    const btn = renderCard('viewer', false);
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'Only a manager or administrator can do this.');
  });
});
