// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api')),
  apiPut: vi.fn(),
}));

import { ThresholdEditorModal } from '../CoordinationThresholds';

const ROW = {
  metric: 'open_clashes_total' as const,
  warn_value: '50',
  error_value: '200',
  enabled: true,
  current_value: '0',
  level: 'ok' as const,
  message: '',
};

function setup() {
  const qc = new QueryClient();
  render(
    <QueryClientProvider client={qc}>
      <ThresholdEditorModal open onClose={() => {}} projectId="p-1" rows={[ROW]} />
    </QueryClientProvider>,
  );
  const inputs = screen.getAllByRole('spinbutton') as HTMLInputElement[];
  return { warn: inputs[0]!, error: inputs[1]! };
}

describe('ThresholdEditorModal validation', () => {
  it('blocks Save for a negative warn value', () => {
    const { warn } = setup();
    expect(screen.getByTestId('coordination-thresholds-save')).not.toBeDisabled();
    fireEvent.change(warn, { target: { value: '-5' } });
    expect(screen.getByTestId('coordination-thresholds-save')).toBeDisabled();
  });

  it('blocks Save for an emptied error value', () => {
    const { error } = setup();
    fireEvent.change(error, { target: { value: '' } });
    expect(screen.getByTestId('coordination-thresholds-save')).toBeDisabled();
  });
});
