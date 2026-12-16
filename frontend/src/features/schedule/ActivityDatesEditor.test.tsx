// @ts-nocheck
/**
 * The detail window's dates editor: one field typed settles the other two and
 * the effect on later activities through the server's preview (the same date
 * rules a save applies), and nothing is written until Save. A saved edit has an
 * Undo, a summary is read-only with its reason, a milestone follows its start.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useToastStore } from '@/stores/useToastStore';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    scheduleApi: { previewActivityEdit: vi.fn(), updateActivity: vi.fn(), reschedule: vi.fn() },
  };
});

import { scheduleApi } from './api';
import { ActivityDatesEditor, editBody, editProblem } from './ActivityDatesEditor';

const TASK = {
  id: 'a1',
  name: 'Walls',
  start_date: '2024-01-01',
  end_date: '2024-01-05',
  duration_days: 5,
  activity_type: 'task',
  constraint_type: null,
  constraint_date: null,
};

const PREVIEW = {
  start_date: '2024-01-01',
  end_date: '2024-01-09',
  duration_days: 7,
  is_milestone: false,
  successors: [
    {
      id: 'a2',
      name: 'Roof',
      wbs_code: '02',
      start_date: '2024-01-08',
      end_date: '2024-01-10',
      new_start_date: '2024-01-10',
      new_end_date: '2024-01-12',
    },
  ],
  project_end_before: '2024-01-12',
  project_end_after: '2024-01-16',
};

function renderEditor(props = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ActivityDatesEditor scheduleId="s1" activity={TASK} isSummary={false} canEdit {...props} />
    </QueryClientProvider>,
  );
}

async function type(testId: string, value: string) {
  fireEvent.change(screen.getByTestId(testId), { target: { value } });
  await waitFor(() => expect(scheduleApi.previewActivityEdit).toHaveBeenCalled(), { timeout: 2000 });
}

describe('editBody / editProblem', () => {
  it('a typed duration keeps the start, a typed end sets the duration', () => {
    expect(editBody(TASK, { field: 'duration', value: '7' })).toEqual({ start_date: '2024-01-01', duration_days: 7 });
    expect(editBody(TASK, { field: 'end', value: '2024-01-03' })).toEqual({
      start_date: '2024-01-01',
      end_date: '2024-01-03',
    });
  });

  it('a new start keeps the working duration, and a milestone stays on its start', () => {
    expect(editBody(TASK, { field: 'start', value: '2024-01-03' })).toMatchObject({
      start_date: '2024-01-03',
      duration_days: 5,
      constraint_type: 'start_no_earlier',
      constraint_date: '2024-01-03',
    });
    expect(editBody({ ...TASK, activity_type: 'milestone', duration_days: 0 }, { field: 'start', value: '2024-01-03' })).toMatchObject({
      start_date: '2024-01-03',
      end_date: '2024-01-03',
    });
  });

  it('a milestone given a later finish becomes a task', () => {
    const ms = { ...TASK, activity_type: 'milestone', duration_days: 0, end_date: '2024-01-01' };
    expect(editBody(ms, { field: 'end', value: '2024-01-04' })).toMatchObject({ activity_type: 'task' });
    expect(editBody(ms, { field: 'end', value: '2024-01-01' })).not.toHaveProperty('activity_type');
  });

  it('refuses what the server would only reject', () => {
    expect(editProblem(TASK, { field: 'duration', value: '2.5' })).toBe('duration');
    expect(editProblem(TASK, { field: 'duration', value: '-1' })).toBe('duration');
    expect(editProblem(TASK, { field: 'duration', value: '' })).toBe('duration');
    expect(editProblem(TASK, { field: 'duration', value: '0' })).toBeNull();
    expect(editProblem(TASK, { field: 'end', value: '2023-12-31' })).toBe('order');
    expect(editProblem(TASK, { field: 'start', value: '' })).toBe('date');
  });
});

describe('ActivityDatesEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useToastStore.setState({ toasts: [], history: [] });
    scheduleApi.previewActivityEdit.mockResolvedValue(PREVIEW);
    scheduleApi.updateActivity.mockResolvedValue({});
    scheduleApi.reschedule.mockResolvedValue([]);
  });

  it('typing a duration shows the new finish and the later activities that move, and writes nothing', async () => {
    renderEditor();
    await type('activity-duration-input', '7');
    await waitFor(() => expect((screen.getByTestId('activity-end-input') as HTMLInputElement).value).toBe('2024-01-09'));
    expect(scheduleApi.previewActivityEdit).toHaveBeenCalledWith('a1', { start_date: '2024-01-01', duration_days: 7 });
    expect(screen.getByTestId('activity-dates-effect').textContent).toContain('Roof');
    expect(scheduleApi.updateActivity).not.toHaveBeenCalled();
  });

  it('Save writes the edit, reschedules the later activities and offers Undo', async () => {
    renderEditor();
    await type('activity-duration-input', '7');
    await waitFor(() => expect((screen.getByTestId('activity-dates-save') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId('activity-dates-save'));
    await waitFor(() => expect(scheduleApi.reschedule).toHaveBeenCalledWith('s1'));
    expect(scheduleApi.updateActivity).toHaveBeenCalledWith('a1', { start_date: '2024-01-01', duration_days: 7 });

    const toast = useToastStore.getState().toasts.at(-1);
    expect(toast.action.label).toBe('Undo');
    await act(async () => toast.action.onClick());
    await waitFor(() => expect(scheduleApi.updateActivity).toHaveBeenCalledTimes(3));
    expect(scheduleApi.updateActivity).toHaveBeenNthCalledWith(2, 'a1', {
      start_date: '2024-01-01',
      end_date: '2024-01-05',
      activity_type: 'task',
      constraint_type: null,
      constraint_date: null,
    });
    // The later activity goes back to the dates the window listed for it, not to wherever the network puts it.
    expect(scheduleApi.updateActivity).toHaveBeenNthCalledWith(3, 'a2', { start_date: '2024-01-08', end_date: '2024-01-10' });
    expect(scheduleApi.reschedule).toHaveBeenCalledTimes(1);
  });

  it('leaving the later activities where they are skips the reschedule', async () => {
    renderEditor();
    await type('activity-duration-input', '7');
    await waitFor(() => screen.getByTestId('activity-dates-move-successors'));
    fireEvent.click(screen.getByTestId('activity-dates-move-successors'));
    fireEvent.click(screen.getByTestId('activity-dates-save'));
    await waitFor(() => expect(scheduleApi.updateActivity).toHaveBeenCalled());
    expect(scheduleApi.reschedule).not.toHaveBeenCalled();
  });

  it('a finish before the start is explained and never sent', async () => {
    renderEditor();
    fireEvent.change(screen.getByTestId('activity-end-input'), { target: { value: '2023-12-01' } });
    expect(screen.getByTestId('activity-dates-problem').textContent).toMatch(/before the start/);
    await new Promise((r) => setTimeout(r, 400));
    expect(scheduleApi.previewActivityEdit).not.toHaveBeenCalled();
    expect((screen.getByTestId('activity-dates-save') as HTMLButtonElement).disabled).toBe(true);
  });

  it('says where the links would put the activity when that is not where the edit does', async () => {
    scheduleApi.previewActivityEdit.mockResolvedValue({
      ...PREVIEW,
      successors: [],
      network_start_date: '2024-01-08',
      network_end_date: '2024-01-10',
    });
    renderEditor();
    await type('activity-start-input', '2024-01-02');
    await waitFor(() => expect(screen.getByTestId('activity-dates-network-pull').textContent).toMatch(/Jan 08, 2024/));
    expect(screen.getByTestId('activity-dates-effect').textContent).toContain('No later activities move');
  });

  it('a server refusal is shown and Save stays off', async () => {
    scheduleApi.previewActivityEdit.mockRejectedValue(new Error('Calendar has too few working days'));
    renderEditor();
    await type('activity-duration-input', '30000');
    await waitFor(() => screen.getByTestId('activity-dates-error'));
    expect((screen.getByTestId('activity-dates-save') as HTMLButtonElement).disabled).toBe(true);
  });

  it('a summary shows its dates read-only with the reason', () => {
    renderEditor({ isSummary: true });
    expect(screen.getByTestId('activity-dates-summary-note')).toBeTruthy();
    expect((screen.getByTestId('activity-duration-input') as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByTestId('activity-start-input') as HTMLInputElement).disabled).toBe(true);
  });

  it('is read-only for someone who may not edit the schedule', () => {
    renderEditor({ canEdit: false });
    expect((screen.getByTestId('activity-duration-input') as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByTestId('activity-dates-save')).toBeNull();
  });
});
