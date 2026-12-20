// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, RotateCcw, GitBranch, Diamond, Minus, Users, Trash2, ChevronRight, ChevronDown, ArrowUp, ArrowDown } from 'lucide-react';
import { Button, Badge, Card } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { listCalendars } from '@/features/schedule-advanced/api';
import { listAssignmentsForActivity, listResources } from '@/features/resources/api';
import { AssigneePicker, type AssigneeValue } from '@/features/contacts/AssigneePicker';
import { scheduleApi, type Activity, type ActivityMoveRequest } from './api';
import { siblingMoves } from './activityMove';
import { orderAsTree } from './activityTree';
import { ActivityDeleteDialog, activityDeleteTarget, type ActivityDeleteTarget } from './ActivityDeleteDialog';
import { scheduleErrorMessage } from './errors';
import { fmtList } from '@/shared/lib/formatters';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { useRoleReason } from '@/shared/lib/permissionReason';
import { TASK_TYPES, normalizeTaskType } from '@/shared/ui/BIMViewer/fourDTaskTypes';

const TYPES = ['task', 'milestone', 'summary'] as const;

const CONSTRAINTS = [
  'must_start_on',
  'must_finish_on',
  'start_no_earlier',
  'start_no_later',
  'finish_no_earlier',
  'finish_no_later',
  'as_late_as_possible',
] as const;
const UNDATED_CONSTRAINTS: readonly string[] = ['as_late_as_possible'];

const CELL_INPUT_CLS =
  'w-full rounded-md border border-transparent bg-transparent px-2 py-1 text-sm text-content-primary ' +
  'hover:border-border-light focus:border-oe-blue focus:bg-surface-primary focus:outline-none disabled:opacity-60';

const DATE_INPUT_CLS =
  'rounded-md border border-transparent bg-transparent px-1.5 py-1 text-sm tabular-nums text-content-primary ' +
  'hover:border-border-light focus:border-oe-blue focus:bg-surface-primary focus:outline-none disabled:opacity-60';

/** Whole calendar-day count from ISO ``a`` to ISO ``b`` (b - a); may be negative. */
function isoDeltaDays(a: string, b: string): number {
  const ms = new Date(b).getTime() - new Date(a).getTime();
  if (Number.isNaN(ms)) return 0;
  return Math.round(ms / 86_400_000);
}

/** Add ``days`` calendar days to an ISO ``YYYY-MM-DD`` date (UTC, stays YYYY-MM-DD). */
function addDaysIso(iso: string, days: number): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/**
 * Editable activity grid - the schedule "Table" view.
 *
 * A spreadsheet-style table of every activity with inline-editable name, type,
 * start and end. Duration is shown read-only because it is *working* days:
 * the backend recomputes ``duration_days`` from the dates on every update using
 * the project's regional work calendar (skipping weekends / holidays), so it
 * cannot be honestly derived from a calendar-day span on the client. Editing the
 * start moves the whole bar (the end shifts by the same number of calendar days
 * so the span is preserved); editing the end changes the span.
 *
 * Each cell commit writes through the existing ``updateActivity`` PATCH (which
 * recomputes the working-day duration server-side) and refetches the Gantt. The
 * predecessors cell opens the shared #348 dependency editor via ``onEditDependencies``.
 * The explicit Reschedule button recomputes dates from the dependency network
 * (CPM) - activities with predecessors move, roots keep their manual start - so
 * a bulk edit does not silently overwrite typed dates mid-flight.
 */
export function ActivityGrid({
  scheduleId,
  projectId,
  activities,
  criticalActivityIds,
  onEditDependencies,
  onAddActivity,
  sectionIds,
  allActivities,
  collapsedIds,
  onToggleCollapse,
}: {
  scheduleId: string;
  projectId: string;
  activities: Activity[];
  criticalActivityIds?: Set<string>;
  onEditDependencies: (activityId: string) => void;
  onAddActivity: () => void;
  /**
   * Rows that have children anywhere in the schedule. Pass it whenever
   * ``activities`` has collapsed rows removed: a collapsed section has no
   * visible child, so the list alone cannot tell that it can be expanded.
   */
  sectionIds?: ReadonlySet<string>;
  /**
   * Every activity of the schedule, for the section picker. ``activities``
   * may be filtered or have collapsed rows removed, and a section hidden
   * that way is still a place a row can be moved to.
   */
  allActivities?: Activity[];
  collapsedIds?: Set<string>;
  onToggleCollapse?: (id: string) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const [deleteTarget, setDeleteTarget] = useState<ActivityDeleteTarget | null>(null);
  const canDelete = useHasPermission('schedule.delete');
  const canDeleteReason = useRoleReason(canDelete, 'editor');
  const canMove = useHasPermission('schedule.update');
  const canMoveReason = useRoleReason(canMove, 'editor');

  const invalidateGantt = () =>
    queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });

  // Compute tree depth for indentation
  const depthMap = useMemo(() => {
    const map: Record<string, number> = {};
    const parentOf: Record<string, string> = {};
    for (const a of activities) { if (a.parent_id) parentOf[a.id] = a.parent_id; }
    const getDepth = (id: string): number => {
      if (id in map) return map[id] ?? 0;
      const pid = parentOf[id];
      const d = pid ? getDepth(pid) + 1 : 0;
      map[id] = d;
      return d;
    };
    for (const a of activities) getDepth(a.id);
    return map;
  }, [activities]);
  // Sections a row can be moved into, in outline order, and each row's own
  // subtree, which it cannot be moved into.
  const outline = allActivities ?? activities;
  const sectionOptions = useMemo(
    () => orderAsTree(outline).filter((a) => a.activity_type === 'summary'),
    [outline],
  );
  const childrenOf = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const a of outline) {
      if (!a.parent_id) continue;
      const list = map.get(a.parent_id);
      if (list) list.push(a.id);
      else map.set(a.parent_id, [a.id]);
    }
    return map;
  }, [outline]);
  const subtreeOf = (id: string): Set<string> => {
    const seen = new Set<string>([id]);
    const stack = [id];
    while (stack.length) {
      for (const c of childrenOf.get(stack.pop() as string) ?? []) {
        if (!seen.has(c)) {
          seen.add(c);
          stack.push(c);
        }
      }
    }
    return seen;
  };
  const nameById = useMemo(() => {
    const m = new Map<string, Activity>();
    for (const a of outline) m.set(a.id, a);
    return m;
  }, [outline]);

  const hasChildren = useMemo(() => {
    if (sectionIds) return sectionIds;
    const set = new Set<string>();
    for (const a of activities) { if (a.parent_id) set.add(a.parent_id); }
    return set;
  }, [activities, sectionIds]);

  // #348: the project's named work calendars, for the per-row calendar picker.
  // Keyed by projectId so the picker and the WorkCalendarManager share a cache.
  const { data: calendars = [] } = useQuery({
    queryKey: ['schedule-calendars', projectId],
    queryFn: () => listCalendars(projectId),
    enabled: !!projectId,
  });


  // Who is booked on each activity, fanned out through ``useQueries``.
  //
  // One request per activity in the list this grid was handed, which is the
  // whole filtered schedule and not a page of it: a six-hundred-activity
  // schedule issues six hundred requests, six at a time through the browser's
  // per-host cap. That is the cost, stated plainly rather than hidden behind
  // the word "visible".
  //
  // It is still the honest read. The only project-wide assignment list the API
  // offers is the dispatcher board, and the board is keyed by resource: it
  // lists resources whose home project is this one or none, capped at 500, so
  // a crew homed on another project but booked here vanishes from it entirely,
  // and it is bounded by a date window an assignment can legitimately fall
  // outside of (the backend ships a validation rule for exactly that case). A
  // column that silently omits the rows it exists to show is worse than N
  // requests. The shared React Query cache dedupes in-flight duplicates and
  // keeps a revisit warm; the change that would collapse this to one call is a
  // project-scoped by-activity list on the backend, which does not exist yet.
  const assignmentQueries = useQueries({
    queries: projectId
      ? activities.map((a) => ({
          queryKey: ['resources', 'by-activity', a.id, projectId],
          queryFn: () => listAssignmentsForActivity(a.id, { project_id: projectId }),
          staleTime: 60_000,
        }))
      : [],
  });

  // An assignment carries a resource_id and no resource name - no endpoint
  // resolves one - so the register is read once and indexed here.
  const { data: resourcePage } = useQuery({
    queryKey: ['resources', 'list', 'all'],
    queryFn: () => listResources({ limit: 500 }),
    enabled: !!projectId && activities.length > 0,
    staleTime: 300_000,
  });
  // This is a lookup, not a register the reader browses, so it gets no
  // truncation notice. Worth knowing what a short page costs here: an id the
  // page did not carry renders as "Unnamed resource" below, which reads like
  // a resource with no name rather than like a lookup that ran out of rows.
  const resourceNameById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const r of resourcePage?.items ?? []) map[r.id] = r.name;
    return map;
  }, [resourcePage]);

  // Optimistic value for the per-row calendar picker while its change is in
  // flight, keyed by activity id (value is the calendar id, or null for the
  // project default). The <select> is controlled off this map layered over the
  // stored calendar_id, so it shows the picked calendar immediately, reflects
  // the real calendar once the async calendar list loads, and reverts to the
  // stored value if the save fails.
  const [pendingCal, setPendingCal] = useState<Record<string, string | null>>({});
  const calendarValue = (a: Activity) =>
    a.id in pendingCal ? (pendingCal[a.id] ?? '') : (a.calendar_id ?? '');

  const updateMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<Activity> }) =>
      scheduleApi.updateActivity(id, body),
    onSuccess: invalidateGantt,
    onError: (error: Error) => {
      addToast({
        type: 'error',
        title: t('toasts.update_failed', { defaultValue: 'Update failed' }),
        message: error.message,
      });
      // Refetch so a rejected cell reverts to the stored value.
      invalidateGantt();
    },
  });

  const rescheduleMutation = useMutation({
    mutationFn: () => scheduleApi.reschedule(scheduleId),
    onSuccess: async () => {
      await invalidateGantt();
      addToast({
        type: 'success',
        title: t('schedule.rescheduled', { defaultValue: 'Schedule recalculated' }),
      });
    },
    onError: (error: Error) =>
      addToast({
        type: 'error',
        title: t('toasts.error', { defaultValue: 'Error' }),
        message: error.message,
      }),
  });

  // #348: assign (calendarId) or clear (null) an activity's work calendar, then
  // recompute dates from the network - working-day durations depend on the
  // calendar - and refetch the edges + bars. Mirrors DependencyEditor.afterChange().
  const setCalendarMutation = useMutation({
    mutationFn: ({ id, calendarId }: { id: string; calendarId: string | null }) =>
      scheduleApi.setActivityCalendar(id, calendarId),
    onSuccess: async () => {
      await scheduleApi.reschedule(scheduleId);
      await queryClient.invalidateQueries({ queryKey: ['schedule-relationships', scheduleId] });
      await queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });
      addToast({
        type: 'success',
        title: t('schedule.calendar.assigned', { defaultValue: 'Calendar updated' }),
      });
    },
    onError: (error: Error) => {
      addToast({
        type: 'error',
        title: t('toasts.error', { defaultValue: 'Error' }),
        message: error.message,
      });
      invalidateGantt();
    },
    // Drop the optimistic value once the change settles: on success the gantt
    // has been refetched so the stored calendar_id now matches; on failure the
    // select falls back to the unchanged stored value.
    onSettled: (_data, _err, variables) => {
      setPendingCal((m) => {
        const next = { ...m };
        delete next[variables.id];
        return next;
      });
    },
  });

  // Reordering keeps the subtree together and renumbers WBS codes on the server.
  const moveMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: ActivityMoveRequest }) => scheduleApi.moveActivity(id, body),
    onSuccess: invalidateGantt,
    onError: (error: Error) => {
      addToast({
        type: 'error',
        title: t('schedule.move_failed', { defaultValue: 'Could not move the activity' }),
        message: scheduleErrorMessage(error, t),
      });
      invalidateGantt();
    },
  });

  const deleteMutation = useMutation({
    mutationFn: ({ id, cascade }: { id: string; cascade: boolean }) => scheduleApi.deleteActivity(id, cascade),
    onSuccess: () => {
      setDeleteTarget(null);
      invalidateGantt();
      addToast({
        type: 'success',
        title: t('schedule.activity_deleted', { defaultValue: 'Activity deleted' }),
      });
    },
    onError: (error: Error) =>
      addToast({
        type: 'error',
        title: t('toasts.error', { defaultValue: 'Error' }),
        message: scheduleErrorMessage(error, t),
      }),
  });
  // A row is deleted only after a confirmation; a section asks whether its
  // activities go with it or stay and move up one level.
  const handleDelete = (activity: Activity) => {
    setDeleteTarget(activityDeleteTarget(activity, allActivities ?? activities));
  };

  const busy =
    updateMutation.isPending || rescheduleMutation.isPending || setCalendarMutation.isPending;
  // Only an operation that moves rows (a full reschedule, or a calendar change
  // that reschedules) locks editing; per-cell PATCHes leave the grid editable.
  const cellsDisabled = rescheduleMutation.isPending || setCalendarMutation.isPending;

  // ── Cell commit handlers ────────────────────────────────────────────────
  const commitName = (a: Activity, raw: string) => {
    const name = raw.trim();
    if (!name || name === a.name) return;
    updateMutation.mutate({ id: a.id, body: { name } });
  };

  const commitType = (a: Activity, type: string) => {
    if (type === a.activity_type) return;
    updateMutation.mutate({ id: a.id, body: { activity_type: type } });
  };

  const commitTaskType = (a: Activity, type: string) => {
    if (type === normalizeTaskType(a.task_type)) return;
    updateMutation.mutate({ id: a.id, body: { task_type: type } });
  };

  const commitConstraintType = (a: Activity, raw: string) => {
    const next = raw || null;
    if ((a.constraint_type ?? null) === next) return;
    const dated = next !== null && !UNDATED_CONSTRAINTS.includes(next);
    // A dated constraint needs a date: start from the activity's own, which the
    // planner then adjusts. Clearing the constraint clears its date too.
    const date = !dated
      ? null
      : (a.constraint_date?.slice(0, 10) ||
        (next?.startsWith('finish') || next === 'must_finish_on' ? a.end_date : a.start_date).slice(0, 10));
    updateMutation.mutate({ id: a.id, body: { constraint_type: next, constraint_date: date } });
  };

  const commitConstraintDate = (a: Activity, raw: string) => {
    const day = raw.slice(0, 10);
    if (!day || day === (a.constraint_date ?? '').slice(0, 10)) return;
    updateMutation.mutate({ id: a.id, body: { constraint_date: day } });
  };

  const commitStart = (a: Activity, raw: string) => {
    const start = raw.slice(0, 10);
    const current = a.start_date.slice(0, 10);
    if (!start || start === current) return;
    if (Number.isNaN(new Date(start).getTime())) {
      invalidateGantt();
      return;
    }
    // Preserve the calendar span: shift the end by the same delta as the start.
    const delta = isoDeltaDays(current, start);
    const end = addDaysIso(a.end_date.slice(0, 10), delta);
    updateMutation.mutate({ id: a.id, body: { start_date: start, end_date: end } });
  };

  const commitEnd = (a: Activity, raw: string) => {
    const end = raw.slice(0, 10);
    const current = a.end_date.slice(0, 10);
    if (!end || end === current) return;
    const start = a.start_date.slice(0, 10);
    // Reject an end before the start (the backend would 422); refetch to revert.
    if (Number.isNaN(new Date(end).getTime()) || isoDeltaDays(start, end) < 0) {
      invalidateGantt();
      return;
    }
    updateMutation.mutate({ id: a.id, body: { end_date: end } });
  };

  const commitCalendar = (a: Activity, raw: string) => {
    // Empty value -> clear (fall back to the project default). No-op if unchanged.
    const next = raw || null;
    if ((a.calendar_id ?? null) === next) return;
    setPendingCal((m) => ({ ...m, [a.id]: next }));
    setCalendarMutation.mutate({ id: a.id, calendarId: next });
  };

  const columns = useMemo(
    () => [
      { key: 'wbs', label: t('schedule.wbs_code', { defaultValue: 'WBS' }), align: 'left' as const },
      { key: 'name', label: t('schedule.activity_name', { defaultValue: 'Activity' }), align: 'left' as const },
      { key: 'type', label: t('schedule.activity_type', { defaultValue: 'Type' }), align: 'left' as const },
      { key: 'task_type', label: t('schedule.task_type', { defaultValue: '4D task type' }), align: 'left' as const },
      { key: 'section', label: t('schedule.parent_section', { defaultValue: 'Parent section' }), align: 'left' as const },
      { key: 'start', label: t('schedule.start_date', { defaultValue: 'Start' }), align: 'left' as const },
      { key: 'end', label: t('schedule.end_date', { defaultValue: 'End' }), align: 'left' as const },
      { key: 'duration', label: t('schedule.duration', { defaultValue: 'Duration' }), align: 'right' as const },
      { key: 'progress', label: t('schedule.progress', { defaultValue: 'Progress' }), align: 'right' as const },
      { key: 'calendar', label: t('schedule.calendar.column', { defaultValue: 'Calendar' }), align: 'left' as const },
      { key: 'constraint', label: t('schedule.constraint_col', { defaultValue: 'Constraint' }), align: 'left' as const },
      { key: 'resources', label: t('schedule.assigned_resources', { defaultValue: 'Resources' }), align: 'left' as const },
      { key: 'assignee', label: t('schedule.assignee', { defaultValue: 'Assignee' }), align: 'left' as const },
      { key: 'deps', label: t('schedule.predecessors', { defaultValue: 'Predecessors' }), align: 'left' as const },
      { key: 'actions', label: '', align: 'right' as const },
    ],
    [t],
  );

  return (
    <Card padding="none" className="overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-light bg-surface-secondary/40 px-3 py-2">
        <span className="text-xs text-content-tertiary">
          {t('schedule.grid_hint', {
            defaultValue:
              'Edit names, dates and types inline. Duration is working days and updates automatically.',
          })}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            icon={<Plus size={16} />}
            data-testid="grid-add-activity"
            disabled={busy}
            onClick={onAddActivity}
          >
            {t('schedule.add_activity', { defaultValue: 'Add activity' })}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            icon={<RotateCcw size={16} />}
            data-testid="grid-reschedule"
            loading={rescheduleMutation.isPending}
            disabled={busy}
            onClick={() => rescheduleMutation.mutate()}
            title={t('schedule.reschedule_tooltip', {
              defaultValue:
                'Recompute dates from the dependency network (CPM). Activities with predecessors move; roots keep their manual start.',
            })}
          >
            {t('schedule.reschedule', { defaultValue: 'Reschedule' })}
          </Button>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table
          data-testid="activity-grid"
          className="oe-table-compact min-w-[1000px]"
        >
          <thead>
            <tr className="bg-surface-secondary/30 text-2xs font-semibold uppercase tracking-wider text-content-tertiary">
              {columns.map((c) => (
                <th
                  key={c.key}
                  className={`px-3 py-2 font-semibold ${c.align === 'right' ? 'text-right' : 'text-left'}`}
                >
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {activities.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length}
                  className="text-center text-content-tertiary"
                >
                  {t('schedule.grid_empty', {
                    defaultValue: 'No activities match the current filter.',
                  })}
                </td>
              </tr>
            ) : (
              activities.map((a, rowIdx) => {
                const isCritical = criticalActivityIds?.has(a.id) ?? false;
                const depCount = a.dependencies?.length ?? 0;
                const isMilestone = a.activity_type === 'milestone';
                const isSummary = a.activity_type === 'summary';
                const assignQuery = assignmentQueries[rowIdx];
                const moves = siblingMoves(a.id, outline);
                const moveChoices = sectionOptions.filter((sec) => !subtreeOf(a.id).has(sec.id) && sec.id !== a.parent_id);
                // Cancelled bookings staff nothing, so they are not shown. An
                // id the register did not return still counts: dropping it
                // would under-report the row rather than admit the gap.
                const assignedNames = (assignQuery?.data ?? [])
                  .filter((as) => as.status !== 'cancelled')
                  .map(
                    (as) =>
                      resourceNameById[as.resource_id] ??
                      t('schedule.assigned_unknown_resource', {
                        defaultValue: 'Unnamed resource',
                      }),
                  );
                return (
                  <tr
                    key={a.id}
                    data-testid={`grid-row-${a.id}`}
                    className={`border-b border-border-light transition-colors hover:bg-surface-secondary/20${
                      isCritical ? ' bg-semantic-error/5' : ''
                    }`}
                    onKeyDown={(e) => {
                      // Alt+Up / Alt+Down moves the row among its siblings.
                      if (!canMove || !e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
                      const body = e.key === 'ArrowUp' ? moves.up : moves.down;
                      e.preventDefault();
                      if (body && !moveMutation.isPending) moveMutation.mutate({ id: a.id, body });
                    }}
                  >
                    <td className="tabular-nums text-content-tertiary">
                      {a.wbs_code || '-'}
                    </td>
                    <td>
                      <div className="flex items-center gap-1.5" style={{ paddingLeft: `${(depthMap[a.id] ?? 0) * 16}px` }}>
                        {isSummary && (hasChildren.has(a.id) || collapsedIds?.has(a.id)) && onToggleCollapse ? (
                          <button
                            type="button"
                            data-testid={`grid-toggle-${a.id}`}
                            onClick={() => onToggleCollapse(a.id)}
                            aria-expanded={!collapsedIds?.has(a.id)}
                            aria-label={
                              collapsedIds?.has(a.id)
                                ? t('schedule.expand_section', { defaultValue: 'Expand section' })
                                : t('schedule.collapse_section', { defaultValue: 'Collapse section' })
                            }
                            className="shrink-0 rounded p-0.5 text-content-tertiary hover:bg-surface-secondary"
                          >
                            {collapsedIds?.has(a.id) ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                          </button>
                        ) : isSummary ? (
                          <Minus size={12} className="shrink-0 text-content-tertiary" />
                        ) : null}
                        {isCritical && (
                          <span className="shrink-0 rounded bg-semantic-error px-1 py-0.5 text-2xs font-semibold leading-none text-white">
                            CP
                          </span>
                        )}
                        {isMilestone && (
                          <Diamond size={12} className="shrink-0 text-oe-blue" fill="currentColor" />
                        )}
                        <input
                          key={`name-${a.id}-${a.name}`}
                          data-testid={`grid-name-${a.id}`}
                          aria-label={t('schedule.activity_name', { defaultValue: 'Activity name' })}
                          className={CELL_INPUT_CLS}
                          defaultValue={a.name}
                          disabled={cellsDisabled}
                          onBlur={(e) => commitName(a, e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') e.currentTarget.blur();
                          }}
                        />
                      </div>
                    </td>
                    <td>
                      <select
                        key={`type-${a.id}-${a.activity_type}`}
                        data-testid={`grid-type-${a.id}`}
                        aria-label={t('schedule.activity_type', { defaultValue: 'Type' })}
                        className={CELL_INPUT_CLS}
                        defaultValue={a.activity_type}
                        disabled={cellsDisabled}
                        onChange={(e) => commitType(a, e.target.value)}
                      >
                        {TYPES.map((tp) => (
                          <option key={tp} value={tp}>
                            {t(`schedule.type_${tp}`, { defaultValue: tp })}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        key={`task-type-${a.id}-${a.task_type}`}
                        data-testid={`grid-task-type-${a.id}`}
                        aria-label={t('schedule.task_type', { defaultValue: '4D task type' })}
                        className={CELL_INPUT_CLS}
                        defaultValue={normalizeTaskType(a.task_type)}
                        disabled={cellsDisabled}
                        onChange={(e) => commitTaskType(a, e.target.value)}
                      >
                        {TASK_TYPES.map((tp) => (
                          <option key={tp} value={tp}>
                            {t(`bim.4d_type_${tp}`, { defaultValue: tp })}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      {(() => {
                        const own = subtreeOf(a.id);
                        const choices = sectionOptions.filter((s) => !own.has(s.id));
                        const current = a.parent_id ? nameById.get(a.parent_id) : undefined;
                        // A parent that is not a summary (imported data) still has
                        // to show as the value, or the cell would read top level.
                        if (current && !choices.some((s) => s.id === current.id)) choices.unshift(current);
                        return (
                          <select
                            data-testid={`grid-section-${a.id}`}
                            aria-label={t('schedule.parent_section', { defaultValue: 'Parent section' })}
                            className={CELL_INPUT_CLS}
                            value={a.parent_id ?? ''}
                            disabled={cellsDisabled}
                            onChange={(e) =>
                              updateMutation.mutate({ id: a.id, body: { parent_id: e.target.value || null } })
                            }
                          >
                            <option value="">{t('schedule.no_parent', { defaultValue: 'Top level (no parent)' })}</option>
                            {choices.map((s) => (
                              <option key={s.id} value={s.id}>
                                {s.wbs_code ? `${s.wbs_code} ${s.name}` : s.name}
                              </option>
                            ))}
                          </select>
                        );
                      })()}
                    </td>
                    <td>
                      <input
                        type="date"
                        key={`start-${a.id}-${a.start_date}`}
                        data-testid={`grid-start-${a.id}`}
                        aria-label={t('schedule.start_date', { defaultValue: 'Start date' })}
                        className={DATE_INPUT_CLS}
                        defaultValue={a.start_date.slice(0, 10)}
                        disabled={cellsDisabled}
                        onBlur={(e) => commitStart(a, e.target.value)}
                      />
                    </td>
                    <td>
                      <input
                        type="date"
                        key={`end-${a.id}-${a.end_date}`}
                        data-testid={`grid-end-${a.id}`}
                        aria-label={t('schedule.end_date', { defaultValue: 'End date' })}
                        className={DATE_INPUT_CLS}
                        defaultValue={a.end_date.slice(0, 10)}
                        disabled={cellsDisabled}
                        onBlur={(e) => commitEnd(a, e.target.value)}
                      />
                    </td>
                    <td
                      data-testid={`grid-duration-${a.id}`}
                      className="text-right tabular-nums text-content-secondary"
                    >
                      {a.duration_days} {t('schedule.days_short', { defaultValue: 'd' })}
                    </td>
                    <td className="text-right">
                      <Badge variant={isCritical ? 'error' : 'neutral'} size="sm">
                        {a.progress_pct}%
                      </Badge>
                    </td>
                    <td>
                      <select
                        data-testid={`grid-calendar-${a.id}`}
                        aria-label={t('schedule.calendar.column', { defaultValue: 'Calendar' })}
                        className={CELL_INPUT_CLS}
                        value={calendarValue(a)}
                        disabled={cellsDisabled}
                        onChange={(e) => commitCalendar(a, e.target.value)}
                      >
                        <option value="">
                          {t('schedule.calendar.default_option', { defaultValue: 'Default' })}
                        </option>
                        {calendars.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="min-w-[170px]">
                      <select
                        key={`constraint-${a.id}-${a.constraint_type ?? ''}`}
                        data-testid={`grid-constraint-${a.id}`}
                        aria-label={t('schedule.constraint_col', { defaultValue: 'Constraint' })}
                        className={CELL_INPUT_CLS}
                        defaultValue={a.constraint_type ?? ''}
                        disabled={cellsDisabled}
                        onChange={(e) => commitConstraintType(a, e.target.value)}
                      >
                        <option value="">
                          {t('schedule.constraint_kind.none', { defaultValue: 'None' })}
                        </option>
                        {CONSTRAINTS.map((c) => (
                          <option key={c} value={c}>
                            {t(`schedule.constraint_kind.${c}`, { defaultValue: c })}
                          </option>
                        ))}
                      </select>
                      {a.constraint_type && !UNDATED_CONSTRAINTS.includes(a.constraint_type) ? (
                        <input
                          key={`constraint-date-${a.id}-${a.constraint_date ?? ''}`}
                          type="date"
                          data-testid={`grid-constraint-date-${a.id}`}
                          aria-label={t('schedule.constraint_date_aria', { defaultValue: 'Constraint date' })}
                          className={CELL_INPUT_CLS}
                          defaultValue={(a.constraint_date ?? '').slice(0, 10)}
                          disabled={cellsDisabled}
                          onBlur={(e) => commitConstraintDate(a, e.target.value)}
                        />
                      ) : null}
                    </td>
                    <td
                      data-testid={`grid-resources-${a.id}`}
                    >
                      {/* No project scope means nothing was asked, so the cell
                          claims nothing rather than reading as "none". */}
                      {!assignQuery ? null : assignQuery.isPending ? (
                        <span className="inline-block h-3 w-16 animate-pulse rounded bg-surface-secondary" />
                      ) : assignedNames.length === 0 ? (
                        <span className="text-content-tertiary">-</span>
                      ) : (
                        <span
                          className="inline-flex max-w-[180px] items-center gap-1 text-xs text-content-secondary"
                          title={fmtList(assignedNames)}
                        >
                          <Users size={12} className="shrink-0 text-content-tertiary" />
                          <span className="truncate">{fmtList(assignedNames)}</span>
                        </span>
                      )}
                    </td>
                    <td className="min-w-[180px]">
                      <GridAssigneeCell
                        projectId={projectId}
                        activity={a}
                        disabled={cellsDisabled}
                        onCommit={(body) => updateMutation.mutate({ id: a.id, body })}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        data-testid={`grid-deps-${a.id}`}
                        onClick={() => onEditDependencies(a.id)}
                        title={t('schedule.edit_predecessors', { defaultValue: 'Edit predecessors' })}
                        className="inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-xs font-medium text-content-secondary transition-colors hover:border-oe-blue/40 hover:text-oe-blue"
                      >
                        <GitBranch size={14} className="shrink-0" />
                        {depCount > 0
                          ? String(depCount)
                          : t('schedule.add_predecessor', { defaultValue: 'Add predecessor' })}
                      </button>
                    </td>
                    <td className="whitespace-nowrap text-right">
                      <>
                        <button
                          type="button"
                          data-testid={`grid-move-up-${a.id}`}
                          onClick={() => moves.up && moveMutation.mutate({ id: a.id, body: moves.up })}
                          disabled={!canMove || !moves.up || moveMutation.isPending}
                          title={canMoveReason ?? t('schedule.move_up', { defaultValue: 'Move up' })}
                          aria-label={t('schedule.move_up', { defaultValue: 'Move up' })}
                          className="inline-flex items-center rounded-md p-1 text-content-tertiary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:opacity-30"
                        >
                          <ArrowUp size={14} />
                        </button>
                        <button
                          type="button"
                          data-testid={`grid-move-down-${a.id}`}
                          onClick={() => moves.down && moveMutation.mutate({ id: a.id, body: moves.down })}
                          disabled={!canMove || !moves.down || moveMutation.isPending}
                          title={canMoveReason ?? t('schedule.move_down', { defaultValue: 'Move down' })}
                          aria-label={t('schedule.move_down', { defaultValue: 'Move down' })}
                          className="inline-flex items-center rounded-md p-1 text-content-tertiary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:opacity-30"
                        >
                          <ArrowDown size={14} />
                        </button>
                        <select
                          data-testid={`grid-move-to-${a.id}`}
                          aria-label={t('schedule.move_to_section', { defaultValue: 'Move to section...' })}
                          className="oe-select oe-input-sm ms-1 w-7 cursor-pointer bg-transparent"
                          value=""
                          disabled={!canMove || moveMutation.isPending}
                          title={canMoveReason}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (!v) return;
                            moveMutation.mutate({
                              id: a.id,
                              body: v === '__top__' ? { to_top_level: true } : { parent_id: v },
                            });
                          }}
                        >
                          <option value="">{t('schedule.move_to_section', { defaultValue: 'Move to section...' })}</option>
                          {a.parent_id && (
                            <option value="__top__">{t('schedule.no_parent', { defaultValue: 'Top level (no parent)' })}</option>
                          )}
                          {moveChoices.map((sec) => (
                            <option key={sec.id} value={sec.id}>
                              {sec.wbs_code ? `${sec.wbs_code} ${sec.name}` : sec.name}
                            </option>
                          ))}
                        </select>
                      </>
                      <button
                        type="button"
                        data-testid={`grid-delete-${a.id}`}
                        onClick={() => handleDelete(a)}
                        disabled={!canDelete || deleteMutation.isPending}
                        title={canDeleteReason ?? t('schedule.delete_activity', { defaultValue: 'Delete activity' })}
                        className="inline-flex items-center rounded-md p-1 text-content-tertiary transition-colors hover:bg-semantic-error/10 hover:text-semantic-error"
                      >
                        <Trash2 size={14} />
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      <ActivityDeleteDialog
        target={deleteTarget}
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onDelete={(cascade) => deleteTarget && deleteMutation.mutate({ id: deleteTarget.id, cascade })}
      />
    </Card>
  );
}

/**
 * The assignee cell: a contact picked from the company's contacts (project team first), searchable
 * past the first page, or a name typed for someone who is not a contact.
 *
 * The name shown for a stored assignee comes from the server
 * (``assignee_name``), not from the viewer's own contact list, which holds
 * only that viewer's contacts and only the first page of them: a colleague's
 * pick used to fall out of that list and read as unassigned. A pick saves at
 * once; typed text saves when the cell is left or on Enter with no match, and
 * Escape drops it.
 */
function GridAssigneeCell({
  activity,
  projectId,
  disabled,
  onCommit,
}: {
  activity: Activity;
  projectId: string;
  disabled: boolean;
  onCommit: (body: { assignee_id?: string | null; assignee_text?: string | null }) => void;
}) {
  const { t } = useTranslation();
  const stored = activity.assignee_id ?? '';
  const storedText = stored ? '' : activity.assignee_text ?? activity.assignee_name ?? '';
  const storedName =
    activity.assignee_name ||
    (stored ? t('schedule.assignee_unknown_contact', { defaultValue: 'Contact not in your list' }) : storedText);
  const [draft, setDraft] = useState<AssigneeValue | null>(null);
  // Blur can follow Enter: one typed name is sent once.
  const sentText = useRef<string | null>(null);
  // The saved value has come back (or changed elsewhere): show it.
  useEffect(() => {
    setDraft(null);
    sentText.current = null;
  }, [stored, storedName]);
  const value = draft ?? { name: storedName, userId: '', contactId: stored };

  return (
    <AssigneePicker
      value={value}
      includeUsers={false}
      projectId={projectId}
      testIdPrefix={`grid-assignee-${activity.id}`}
      ariaLabel={t('schedule.assignee', { defaultValue: 'Assignee' })}
      placeholder={t('schedule.no_assignee', { defaultValue: 'Unassigned' })}
      inputClassName={CELL_INPUT_CLS}
      disabled={disabled}
      onCancel={() => setDraft(null)}
      onCommitText={(name) => {
        if (!name || (!stored && name === storedText) || sentText.current === name) return;
        sentText.current = name;
        onCommit({ assignee_text: name });
      }}
      onChange={(next) => {
        setDraft(next);
        if (next.contactId) {
          if (next.contactId !== stored) onCommit({ assignee_id: next.contactId });
        } else if (!next.name && (stored || storedText)) {
          onCommit({ assignee_id: null, assignee_text: null });
        }
      }}
    />
  );
}
