import { describe, it, expect, vi, afterEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render as rtlRender, screen, cleanup, fireEvent } from '@testing-library/react';

vi.mock('@/shared/lib/api', () => ({ triggerDownload: vi.fn() }));

import { triggerDownload } from '@/shared/lib/api';
import { Stage4Review } from '../Stage4Review';

afterEach(cleanup);

const render = (ui: React.ReactElement) =>
  rtlRender(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

const position = {
  group_id: 'g1', group_key: 'k', section_path: ['A'], description: 'Wall', unit: 'm2',
  quantity: 2, unit_rate: '10.00', currency: 'EUR', line_total: '20.00', confidence: 0.8,
  confidence_band: 'high', resources: [], confirmed: true,
};
const preview = (positions: unknown[]) =>
  ({
    run_id: 'r1', positions, grand_total: '20.00', currency: 'EUR',
    currency_subtotals: { EUR: '20.00' }, validation: null, completeness_score: 0.9,
    missing_items: [], can_apply: true,
  }) as never;
const props = (positions: unknown[]) => ({
  preview: preview(positions), loading: false, applied: false, appliedBoqId: null,
  applyPending: false, onApply: vi.fn(), runId: 'r1',
});

describe('Stage4Review export', () => {
  it('downloads the draft as CSV', () => {
    render(<Stage4Review {...props([position])} />);
    fireEvent.click(screen.getByTestId('aiest-export-csv'));
    const [blob, name] = (triggerDownload as ReturnType<typeof vi.fn>).mock.calls[0]!;
    expect(name).toBe('estimate-r1.csv');
    expect((blob as Blob).type).toContain('text/csv');
  });
  it('disables export when there are no positions', () => {
    render(<Stage4Review {...props([])} />);
    expect((screen.getByTestId('aiest-export-csv') as HTMLButtonElement).disabled).toBe(true);
  });
});
