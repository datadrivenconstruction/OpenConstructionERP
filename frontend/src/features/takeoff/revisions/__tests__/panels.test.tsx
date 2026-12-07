import { describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ChangesPanel } from '../ChangesPanel';
import { DeltaLedger } from '../DeltaLedger';
import { revisionsApi, type AnalyzeResponse, type MeasurementChange } from '../api';

const ch = (id: string, status: MeasurementChange['status'], extra: Partial<MeasurementChange> = {}): MeasurementChange => ({
  measurement_id: id,
  status,
  basis: 'linework',
  action: status === 'removed' ? 'remove' : status === 'moved' ? 'move' : status === 'affected' ? 'remeasure' : 'keep',
  reason: status === 'removed' ? 'linework_gone' : 'linework_intact',
  confidence: 0.9,
  points_after: [],
  page_old: 1,
  label: `m-${id}`,
  ...extra,
});

const analysis = (changes: MeasurementChange[], vector = true): AnalyzeResponse => ({
  revision_link: 'x',
  pages: [],
  changes,
  vector_available: vector,
  summary: {
    removed: changes.filter((c) => c.status === 'removed').length,
    moved: changes.filter((c) => c.status === 'moved').length,
    affected: changes.filter((c) => c.status === 'affected').length,
    unchanged: changes.filter((c) => c.status === 'unchanged').length,
    unverifiable: changes.filter((c) => c.basis === 'none').length,
  },
});

describe('ChangesPanel', () => {
  it('lists changed groups first, hides unchanged by default and reports selection', () => {
    const onSelect = vi.fn();
    render(
      <ChangesPanel
        analysis={analysis([ch('1', 'unchanged'), ch('2', 'removed'), ch('3', 'affected', { regions: [[1, 2, 3, 4]] })])}
        selectedId={null}
        onSelect={onSelect}
        onCarry={() => undefined}
        carrying={false}
      />,
    );
    expect(screen.queryByText('m-1')).toBeNull();
    const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent);
    expect(headings[0]).toMatch(/Removed/);
    fireEvent.click(screen.getByText('m-3'));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ measurement_id: '3' }), [1, 2, 3, 4]);
    fireEvent.click(screen.getByLabelText('Hide unchanged'));
    expect(screen.getByText('m-1')).toBeTruthy();
  });

  it('carries on click and is disabled while carrying', () => {
    const onCarry = vi.fn();
    const { rerender } = render(<ChangesPanel analysis={analysis([ch('1', 'moved')])} selectedId={null} onSelect={() => undefined} onCarry={onCarry} carrying={false} />);
    fireEvent.click(screen.getByRole('button', { name: 'Carry over with checks' }));
    expect(onCarry).toHaveBeenCalledTimes(1);
    rerender(<ChangesPanel analysis={analysis([ch('1', 'moved')])} selectedId={null} onSelect={() => undefined} onCarry={onCarry} carrying />);
    expect((screen.getByRole('button', { name: 'Carry over with checks' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('says so when sheets have no vector linework and when nothing was measured', () => {
    const { unmount } = render(<ChangesPanel analysis={analysis([ch('1', 'unchanged', { basis: 'none' })], false)} selectedId={null} onSelect={() => undefined} onCarry={() => undefined} carrying={false} />);
    expect(screen.getByRole('note').textContent).toMatch(/no vector linework/);
    unmount();
    render(<ChangesPanel analysis={analysis([])} selectedId={null} onSelect={() => undefined} onCarry={() => undefined} carrying={false} />);
    expect(screen.getByText('No measurements on the earlier revision')).toBeTruthy();
  });
});

const wrap = (ui: React.ReactNode) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>
);

describe('DeltaLedger', () => {
  it('shows one total per currency and never blends them', async () => {
    vi.spyOn(revisionsApi, 'ledger').mockResolvedValue({
      conditions: [{ key: 'w', name: 'Wall', unit: 'm2', before: '10', after: '12', delta: '2' }] as never,
      positions: [],
      totals: [
        { currency: 'EUR', cost_impact: '120.00' },
        { currency: 'USD', cost_impact: '-30.00' },
      ],
      unpriced_positions: 0,
      changed_rows: 3,
      truncated: false,
    });
    render(wrap(<DeltaLedger body={{ projectId: 'p', fromId: 'a', toId: 'b' }} />));
    await waitFor(() => expect(screen.getByText('3')).toBeTruthy());
    expect(screen.getAllByText(/€|EUR/).length).toBe(1);
    expect(screen.getAllByText(/\$|USD/).length).toBe(1);
  });

  it('renders the empty state when neither revision is measured, and an error with retry', async () => {
    const spy = vi.spyOn(revisionsApi, 'ledger').mockResolvedValueOnce({ conditions: [], positions: [], totals: [], unpriced_positions: 0, changed_rows: 0, truncated: false });
    const { unmount } = render(wrap(<DeltaLedger body={{ projectId: 'p', fromId: 'a', toId: 'b2' }} />));
    await waitFor(() => expect(screen.getByText('Nothing to compare yet')).toBeTruthy());
    unmount();
    spy.mockRejectedValueOnce(new Error('boom'));
    render(wrap(<DeltaLedger body={{ projectId: 'p', fromId: 'a', toId: 'b3' }} />));
    await waitFor(() => expect(screen.getByText('The ledger could not be built')).toBeTruthy());
  });
});
