// @ts-nocheck
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ActivityDatesEditor, parseDuration } from './ActivityDatesEditor';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return { ...actual, scheduleApi: { updateActivity: vi.fn().mockResolvedValue({}) } };
});

import { scheduleApi } from './api';

const task = {
  id: 'a1',
  start_date: '2026-03-02',
  end_date: '2026-03-06',
  duration_days: 5,
  activity_type: 'task',
  constraint_type: null,
  constraint_date: null,
};

function renderEditor(activity = task, canEdit = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ActivityDatesEditor scheduleId="s1" activity={activity} canEdit={canEdit} />
    </QueryClientProvider>,
  );
}

const commit = (id: string, value: string) => {
  const el = screen.getByTestId(id);
  fireEvent.change(el, { target: { value } });
  fireEvent.blur(el);
};

describe('ActivityDatesEditor', () => {
  beforeEach(() => vi.mocked(scheduleApi.updateActivity).mockClear());

  it('shows start, end and working days of the task', () => {
    renderEditor();
    expect(screen.getByTestId('activity-start-input').value).toBe('2026-03-02');
    expect(screen.getByTestId('activity-end-input').value).toBe('2026-03-06');
    expect(screen.getByTestId('activity-duration-input').value).toBe('5');
  });

  it('a typed duration is sent alone so the server places the end on the calendar', async () => {
    renderEditor();
    commit('activity-duration-input', '8');
    await waitFor(() => expect(scheduleApi.updateActivity).toHaveBeenCalledTimes(1));
    expect(vi.mocked(scheduleApi.updateActivity).mock.calls[0]).toEqual(['a1', { duration_days: 8 }]);
  });

  it('a typed start moves the end by the same calendar days and keeps the start floor', async () => {
    renderEditor();
    commit('activity-start-input', '2026-03-09');
    await waitFor(() => expect(scheduleApi.updateActivity).toHaveBeenCalledTimes(1));
    expect(vi.mocked(scheduleApi.updateActivity).mock.calls[0][1]).toMatchObject({
      start_date: '2026-03-09',
      end_date: '2026-03-13',
      constraint_type: 'start_no_earlier',
      constraint_date: '2026-03-09',
    });
  });

  it('a typed end is sent alone', async () => {
    renderEditor();
    commit('activity-end-input', '2026-03-10');
    await waitFor(() => expect(scheduleApi.updateActivity).toHaveBeenCalledTimes(1));
    expect(vi.mocked(scheduleApi.updateActivity).mock.calls[0]).toEqual(['a1', { end_date: '2026-03-10' }]);
  });

  it('rejects an end before the start and a bad duration without a request', () => {
    renderEditor();
    commit('activity-end-input', '2026-03-01');
    expect(screen.getByTestId('activity-dates-error')).toBeTruthy();
    commit('activity-duration-input', '0');
    expect(screen.getByTestId('activity-dates-error')).toBeTruthy();
    expect(scheduleApi.updateActivity).not.toHaveBeenCalled();
  });

  it('rejects a negative duration and a cleared start without a request', () => {
    renderEditor();
    commit('activity-duration-input', '-2');
    expect(screen.getByTestId('activity-dates-error')).toBeTruthy();
    commit('activity-start-input', '');
    expect(screen.getByTestId('activity-dates-error')).toBeTruthy();
    expect(scheduleApi.updateActivity).not.toHaveBeenCalled();
  });

  it('a milestone moves by its start only', () => {
    renderEditor({ ...task, activity_type: 'milestone', end_date: '2026-03-02', duration_days: 0 });
    expect(screen.getByTestId('activity-start-input').disabled).toBe(false);
    expect(screen.getByTestId('activity-end-input').disabled).toBe(true);
    expect(screen.getByTestId('activity-duration-input').disabled).toBe(true);
  });

  it('is read-only without the update permission and for a summary', () => {
    const { unmount } = renderEditor(task, false);
    expect(screen.getByTestId('activity-start-input').disabled).toBe(true);
    unmount();
    renderEditor({ ...task, activity_type: 'summary' });
    expect(screen.getByTestId('activity-duration-input').disabled).toBe(true);
  });

  it('parseDuration accepts whole working days of 1 or more', () => {
    expect(parseDuration('3')).toBe(3);
    expect(parseDuration('0')).toBeNull();
    expect(parseDuration('2.5')).toBeNull();
    expect(parseDuration('')).toBeNull();
    expect(parseDuration('-3')).toBeNull();
  });
});
