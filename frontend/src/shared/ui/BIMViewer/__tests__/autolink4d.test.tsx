import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      const d = (opts?.defaultValue as string | undefined) ?? key;
      return d.replace(/\{\{(\w+)\}\}/g, (_m, k: string) => String(opts?.[k] ?? ''));
    },
    i18n: { language: 'en' },
  }),
}));

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('@/shared/lib/api', () => ({ apiGet: api.get, apiPost: api.post }));

import { mergePreviews, type AutolinkResponse } from '../autolink4d';
import { FourDAutolink } from '../FourDAutolink';

const act = (id: string, name: string, status: string, n = 0) => ({
  activity_id: id,
  activity_name: name,
  status,
  kinds: [],
  levels: [],
  matched_count: n,
});

const preview: AutolinkResponse = {
  schedule_id: 's1',
  model_version_id: 'm1',
  applied: false,
  activities: [
    act('a1', 'Walls L2', 'matched', 12),
    act('a2', 'Slab', 'matched', 3),
    act('a3', 'Excavation', 'no_rule'),
    act('a4', 'Doors L9', 'no_elements'),
    act('a5', 'Roof', 'already_linked'),
  ],
} as AutolinkResponse;

describe('mergePreviews', () => {
  it('keeps matched rows, counts skipped and groups ids by schedule', () => {
    const second = { ...preview, schedule_id: 's2', activities: [act('b1', 'Beams', 'matched', 5)] } as AutolinkResponse;
    const plan = mergePreviews([preview, second]);
    expect(plan.rows.map((r) => r.activity_id)).toEqual(['a1', 'a2', 'b1']);
    expect(plan.bySchedule).toEqual({ s1: ['a1', 'a2'], s2: ['b1'] });
    expect(plan).toMatchObject({ activitiesTotal: 6, skipped: 2, elements: 20 });
  });
});

function mount() {
  const qc = new QueryClient();
  const spy = vi.spyOn(qc, 'invalidateQueries');
  render(
    <QueryClientProvider client={qc}>
      <FourDAutolink projectId="p1" modelId="m1" />
    </QueryClientProvider>,
  );
  return spy;
}

describe('FourDAutolink', () => {
  beforeEach(() => {
    api.get.mockReset().mockResolvedValue({ items: [{ id: 's1' }] });
    api.post.mockReset();
  });
  afterEach(cleanup);

  it('previews per-activity counts, applies exactly the previewed ids, then refreshes the timeline', async () => {
    api.post.mockImplementation(async (url: string) => (url.endsWith('/preview') ? preview : { ...preview, applied: true }));
    const invalidate = mount();

    fireEvent.click(screen.getByTestId('fourd-autolink-start'));
    const rows = await screen.findByTestId('fourd-autolink-rows');
    expect(rows.textContent).toContain('Walls L2');
    expect(rows.textContent).toContain('12');
    expect(screen.getByText('Ready to link: 2 of 5 activities')).toBeTruthy();
    expect(api.post).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('fourd-autolink-confirm'));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['4d-timeline-activities', 'p1'] }));
    expect(api.post).toHaveBeenLastCalledWith('/v2/schedules/s1/autolink', {
      model_version_id: 'm1',
      activity_ids: ['a1', 'a2'],
    });
  });

  it('cancel writes nothing and returns to the start state', async () => {
    api.post.mockResolvedValue(preview);
    mount();
    fireEvent.click(screen.getByTestId('fourd-autolink-start'));
    fireEvent.click(await screen.findByTestId('fourd-autolink-cancel'));
    expect(screen.getByTestId('fourd-autolink-start')).toBeTruthy();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('says so when nothing matches, and offers a retry on failure', async () => {
    api.post.mockResolvedValueOnce({ ...preview, activities: [act('a3', 'Excavation', 'no_rule')] });
    mount();
    fireEvent.click(screen.getByTestId('fourd-autolink-start'));
    expect(await screen.findByText('No activity name matches an element of this model.')).toBeTruthy();
  });

  it('shows an alert when the request fails', async () => {
    api.post.mockRejectedValue(new Error('boom'));
    mount();
    fireEvent.click(screen.getByTestId('fourd-autolink-start'));
    expect((await screen.findByRole('alert')).textContent).toContain('Auto-linking failed');
    expect(screen.getByTestId('fourd-autolink-retry')).toBeTruthy();
  });
});
