// @ts-nocheck
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/** Changing a device's limits needs site_sensors.manage (manager); a viewer sees the control disabled with the reason. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    fetchReadings: vi.fn().mockResolvedValue({ raw: [] }),
    fetchReadingAudit: vi.fn().mockResolvedValue([]),
  };
});

import { useAuthStore } from '@/stores/useAuthStore';
import { ReadingsPanel } from './ReadingsPanel';

const device = {
  id: 'd-1',
  project_id: 'p-1',
  code: 'DUST-1',
  name: 'Dust gauge',
  kind: 'dust',
  unit: 'ug/m3',
  limit_value: '50',
  lower_limit: null,
  limit_note: '',
  effective_limit: 50,
  record_only: false,
  country_code: 'DE',
  country_limit: null,
  country_limit_source: '',
};

function limitsButton(role: string) {
  useAuthStore.setState({ userRole: role, userId: 'u-1' });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <ReadingsPanel devices={[device]} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText('Device'), { target: { value: 'd-1' } });
  return screen.getByText('Change limits').closest('button')!;
}

describe('ReadingsPanel limits control', () => {
  beforeEach(() => vi.clearAllMocks());

  it('is enabled for a manager', () => {
    expect(limitsButton('manager')).toBeEnabled();
  });

  it('stays visible but disabled, with the reason, for an editor', () => {
    const btn = limitsButton('editor');
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'Only a manager or administrator can do this.');
  });
});
