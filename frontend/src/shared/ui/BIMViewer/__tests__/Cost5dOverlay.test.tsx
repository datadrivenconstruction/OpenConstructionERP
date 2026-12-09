// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';

import { Cost5dOverlay, formatMoney } from '../Cost5dOverlay';
import { buildCurveGeometry, cursorIsoDate, pickScheduleId } from '../cost5dCurve';
import { apiGet } from '@/shared/lib/api';

vi.mock('@/shared/lib/api', () => ({ apiGet: vi.fn() }));

const CURVE = {
  currency: 'EUR',
  has_cost_data: true,
  bac: '1000.00',
  points: [
    { date: '2026-01-01', pv: '0.00' },
    { date: '2026-03-01', pv: '500.00' },
    { date: '2026-06-01', pv: '1000.00' },
  ],
};
const COST = (over = {}) => ({
  as_of_date: '2026-03-01',
  currency: 'EUR',
  has_cost_data: true,
  totals: { pv: '500.00', ev: '200.00', ac: '210.00', bac: '1000.00' },
  ...over,
});

function mount(ms = Date.UTC(2026, 2, 1)) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Cost5dOverlay scheduleId="s1" currentMs={ms} />
    </QueryClientProvider>,
  );
}

describe('Cost5dOverlay', () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows the snapshot-cost totals for the scrub date next to the curve', async () => {
    apiGet.mockImplementation(async (url: string) => (url.includes('/curve') ? CURVE : COST()));
    mount();
    const pv = await screen.findByTestId('bim-5d-cost-pv');
    expect(pv.textContent).toBe(formatMoney('500.00', 'EUR'));
    expect(screen.getByTestId('bim-5d-cost-ev').textContent).toBe(formatMoney('200.00', 'EUR'));
    expect(screen.getByTestId('bim-5d-cost-curve')).toBeTruthy();
    await waitFor(() =>
      expect(apiGet).toHaveBeenCalledWith('/v2/schedules/s1/snapshot-cost?as_of_date=2026-03-01'),
    );
  });

  it('renders nothing without cost data and never asks for the snapshot', async () => {
    apiGet.mockResolvedValue({ ...CURVE, has_cost_data: false, points: [] });
    const { container } = mount();
    await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
    expect(container.innerHTML).toBe('');
  });
});

describe('cost5dCurve', () => {
  it('maps the cursor and mirrors for RTL', () => {
    const ltr = buildCurveGeometry(CURVE, '2026-06-01', 0, 100, 40, false, 0);
    const rtl = buildCurveGeometry(CURVE, '2026-06-01', 0, 100, 40, true, 0);
    expect(ltr.cursorX).toBe(100);
    expect(rtl.cursorX).toBe(0);
    expect(ltr.yOf(1000)).toBe(0);
    expect(buildCurveGeometry({ ...CURVE, points: [] }, '2026-06-01', 0, 100, 40, false)).toBeNull();
  });

  it('picks the busiest schedule and formats the cursor as a UTC date', () => {
    expect(pickScheduleId([{ schedule_id: 'a' }, { schedule_id: 'b' }, { schedule_id: 'b' }, {}])).toBe('b');
    expect(pickScheduleId([])).toBeNull();
    expect(cursorIsoDate(Date.UTC(2026, 2, 1, 23, 59))).toBe('2026-03-01');
  });
});
