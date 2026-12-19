// @ts-nocheck
/**
 * Level resources preview dialog: shows the levelled plan, keeps Apply behind a
 * confirmation, hides it from read-only users, and explains a stale scenario.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { ApiError } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';

vi.mock('../levelingRunApi', async () => {
  const actual = await vi.importActual('../levelingRunApi');
  return {
    ...actual,
    levelingRunApi: {
      preview: vi.fn(),
      listScenarios: vi.fn(),
      getScenario: vi.fn(),
      createScenario: vi.fn(),
      applyScenario: vi.fn(),
      undoScenario: vi.fn(),
      deleteScenario: vi.fn(),
    },
  };
});

import { levelingRunApi } from '../levelingRunApi';
import { LevelResourcesDialog } from '../LevelResourcesDialog';

function preview(canApply: boolean) {
  return {
    base_hash: 'h',
    params: {},
    summary: {
      tasks: 3,
      movable_tasks: 3,
      moved_tasks: 2,
      total_delay_days: 14,
      max_delay_days: 7,
      unresolved: 0,
      resources: 1,
      overload_days_before: 5,
      overload_days_after: 0,
      cycles: 0,
      fixed_tasks: 0,
    },
    moves: [
      {
        task_id: 'act:2',
        kind: 'activity',
        label: 'A2 Formwork',
        project_id: 'p1',
        project_name: 'Tower',
        assignment_ids: ['x'],
        old_start: '2027-01-04',
        old_end: '2027-01-08',
        new_start: '2027-01-11',
        new_end: '2027-01-15',
        delay_days: 7,
        reason: 'capacity',
      },
      {
        task_id: 'act:3',
        kind: 'activity',
        label: 'A3 Pour',
        project_id: 'p1',
        project_name: 'Tower',
        assignment_ids: [],
        old_start: '2027-01-11',
        old_end: '2027-01-12',
        new_start: '2027-01-18',
        new_end: '2027-01-19',
        delay_days: 7,
        reason: 'predecessor',
      },
    ],
    unresolved: [],
    resources: [
      {
        resource_id: 'r1',
        name: 'Estimator',
        code: 'R1',
        capacity_known: true,
        overload_days_before: 5,
        overload_days_after: 0,
        peak_before: 200,
        peak_after: 100,
        buckets: [{ start: '2027-01-04', before: 200, after: 100, capacity: 100 }],
      },
    ],
    affected_project_ids: ['p1'],
    findings: [],
    can_apply: canApply,
  };
}

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <LevelResourcesDialog open onClose={() => {}} start="2027-01-04" end="2027-02-01" />
    </QueryClientProvider>,
  );
}

describe('LevelResourcesDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useToastStore.setState({ toasts: [] });
    levelingRunApi.listScenarios.mockResolvedValue([]);
  });

  it('shows old and new dates, delays and reasons without moving anything', async () => {
    levelingRunApi.preview.mockResolvedValue(preview(true));
    renderDialog();
    expect(await screen.findByText('A2 Formwork')).toBeInTheDocument();
    expect(screen.getByText('2027-01-04 → 2027-01-08')).toBeInTheDocument();
    expect(screen.getByText('2027-01-11 → 2027-01-15')).toBeInTheDocument();
    expect(screen.getByText('Waits for the resource')).toBeInTheDocument();
    expect(screen.getByText('Follows a delayed predecessor')).toBeInTheDocument();
    expect(levelingRunApi.preview).toHaveBeenCalledWith({ start: '2027-01-04', end: '2027-02-01', max_delay_days: 90 });
    expect(levelingRunApi.applyScenario).not.toHaveBeenCalled();
  });

  it('applies only after the planner confirms', async () => {
    levelingRunApi.preview.mockResolvedValue(preview(true));
    levelingRunApi.createScenario.mockResolvedValue({ id: 's1' });
    levelingRunApi.applyScenario.mockResolvedValue({ id: 's1', status: 'applied' });
    renderDialog();
    await screen.findByText('A2 Formwork');
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(levelingRunApi.applyScenario).not.toHaveBeenCalled();
    expect(await screen.findByText('Apply the levelled plan?')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(levelingRunApi.applyScenario).toHaveBeenCalledWith('s1'));
    expect(levelingRunApi.createScenario).toHaveBeenCalledWith(
      expect.objectContaining({ start: '2027-01-04', end: '2027-02-01' }),
    );
  });

  it('keeps Apply disabled for a read-only user and says why', async () => {
    levelingRunApi.preview.mockResolvedValue(preview(false));
    renderDialog();
    await screen.findByText('A2 Formwork');
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
    expect(screen.getByText(/Applying it needs permission/)).toBeInTheDocument();
  });

  it('explains a stale saved scenario instead of applying it', async () => {
    levelingRunApi.preview.mockResolvedValue(preview(true));
    levelingRunApi.listScenarios.mockResolvedValue([
      {
        id: 's9',
        name: 'Plan B',
        status: 'preview',
        params: {},
        base_hash: 'old',
        created_by: null,
        created_at: '2027-01-01T10:00:00Z',
        applied_by: null,
        applied_at: null,
        undone_by: null,
        undone_at: null,
      },
    ]);
    levelingRunApi.applyScenario.mockRejectedValue(
      new ApiError(409, 'Conflict', { detail: { code: 'stale', message: 'changed' } }),
    );
    renderDialog();
    await screen.findByText('A2 Formwork');
    fireEvent.click(screen.getByRole('tab', { name: /Saved scenarios/ }));
    expect(await screen.findByText('Plan B')).toBeInTheDocument();
    fireEvent.click(within(screen.getByTestId('leveling-scenarios')).getByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(levelingRunApi.applyScenario).toHaveBeenCalledWith('s9'));
    await waitFor(() =>
      expect(useToastStore.getState().toasts.map((t) => t.title)).toContain(
        'The plan changed after this preview was made. Run the preview again.',
      ),
    );
  });

  it('lets the planner put one project first and re-runs the preview with that order', async () => {
    const sites = [
      { id: 'p-harbour', name: 'Harbour Offices', rank: null },
      { id: 'p-school', name: 'School Annex', rank: null },
    ];
    levelingRunApi.preview.mockImplementation(async (body) => {
      const order = body.project_priority ?? [];
      const projects = order.length
        ? order.map((id, i) => ({ ...sites.find((p) => p.id === id), rank: i }))
        : sites;
      return { ...preview(true), projects };
    });
    levelingRunApi.createScenario.mockResolvedValue({ id: 's2' });
    renderDialog();
    const box = await screen.findByTestId('leveling-project-order');
    expect(within(box).getByText('Which project goes first')).toBeInTheDocument();
    expect(within(box).getByRole('button', { name: 'Move Harbour Offices up' })).toBeDisabled();

    fireEvent.click(within(box).getByRole('button', { name: 'Move School Annex up' }));
    await waitFor(() =>
      expect(levelingRunApi.preview).toHaveBeenLastCalledWith(
        expect.objectContaining({ project_priority: ['p-school', 'p-harbour'] }),
      ),
    );
    await waitFor(() =>
      expect(within(box).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
        '1School Annex',
        '2Harbour Offices',
      ]),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Save as scenario' }));
    await waitFor(() =>
      expect(levelingRunApi.createScenario).toHaveBeenCalledWith(
        expect.objectContaining({ project_priority: ['p-school', 'p-harbour'] }),
      ),
    );

    fireEvent.click(await within(box).findByRole('button', { name: 'Make all equal' }));
    await waitFor(() => expect(levelingRunApi.preview.mock.lastCall[0]).not.toHaveProperty('project_priority'));
  });

  it('hides the project order when only one project is in the run', async () => {
    levelingRunApi.preview.mockResolvedValue({ ...preview(true), projects: [{ id: 'p1', name: 'Tower', rank: null }] });
    renderDialog();
    await screen.findByText('A2 Formwork');
    expect(screen.queryByTestId('leveling-project-order')).not.toBeInTheDocument();
  });
});
