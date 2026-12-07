// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';

vi.mock('@/features/schedule/api', () => ({
  scheduleApi: {
    listSchedules: vi.fn(() =>
      Promise.resolve({ items: [{ id: 's1', name: 'Main' }], total: 1, offset: 0, limit: 100 }),
    ),
    getGantt: vi.fn(() =>
      Promise.resolve({
        activities: [
          { id: 'sum', parent_id: null, name: 'Structure', wbs_code: '1', progress_pct: 0, activity_type: 'summary' },
          { id: 't1', parent_id: 'sum', name: 'Pour slab', wbs_code: '1.1', progress_pct: 30, activity_type: 'task' },
        ],
      }),
    ),
  },
}));

import { ScheduleProgressPicker } from '../ScheduleProgressPicker';
import type { ScheduleProgressRow } from '../scheduleProgress';

afterEach(cleanup);

function Host({ initial = [], readOnly = false }: { initial?: ScheduleProgressRow[]; readOnly?: boolean }) {
  const [rows, setRows] = useState(initial);
  return (
    <>
      <ScheduleProgressPicker projectId="p1" rows={rows} onChange={setRows} readOnly={readOnly} />
      <pre data-testid="out">{JSON.stringify(rows)}</pre>
    </>
  );
}

const mount = (props = {}) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Host {...props} />
    </QueryClientProvider>,
  );

describe('ScheduleProgressPicker', () => {
  it('offers leaf activities only and adds one with its current progress', async () => {
    mount();
    await waitFor(() => expect(screen.getByText(/Pour slab/)).toBeTruthy());
    expect(screen.queryByText(/Structure/)).toBeNull();
    fireEvent.click(screen.getByText(/Pour slab/));
    const rows = JSON.parse(screen.getByTestId('out').textContent ?? '[]');
    expect(rows).toEqual([
      expect.objectContaining({ task_id: 't1', current_percent: 30, progress_percent: 30 }),
    ]);
    const input = screen.getByDisplayValue('30') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '140' } });
    expect(JSON.parse(screen.getByTestId('out').textContent ?? '[]')[0].progress_percent).toBe(100);
  });

  it('is read-only on a submitted report', () => {
    mount({
      readOnly: true,
      initial: [{ task_id: 't1', name: 'Pour slab', wbs_code: '1.1', current_percent: 30, progress_percent: 80 }],
    });
    expect((screen.getByDisplayValue('80') as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByPlaceholderText('Search activities to add')).toBeNull();
  });
});
