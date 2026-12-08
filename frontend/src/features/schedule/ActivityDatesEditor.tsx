// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { CalendarRange, Loader2, Milestone } from 'lucide-react';
import { Button } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { fmtDate } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import { scheduleApi, type Activity, type ActivityEditPreview } from './api';
import { startFloorPatch } from './ganttFloor';

/** Longest span a person can type, in working days (about a century). */
export const MAX_TYPED_DURATION = 36_500;

export type DateEditField = 'start' | 'end' | 'duration';

export interface DateEdit {
  field: DateEditField;
  value: string;
}

/** `null` while the typed value is not an edit the server could be asked about. */
export function editProblem(
  activity: Pick<Activity, 'start_date'>,
  edit: DateEdit,
): 'duration' | 'order' | 'date' | null {
  if (edit.field === 'duration') {
    return /^\d+$/.test(edit.value) && Number(edit.value) <= MAX_TYPED_DURATION ? null : 'duration';
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(edit.value)) return 'date';
  if (edit.field === 'end' && edit.value < activity.start_date.slice(0, 10)) return 'order';
  return null;
}

/**
 * The request a typed value turns into. Duration moves the end and a new start
 * keeps the working duration, both worked out by the server on the activity's
 * calendar; a typed end sets the duration. A milestone's end stays on its start.
 */
export function editBody(
  activity: Pick<Activity, 'start_date' | 'end_date' | 'duration_days' | 'activity_type' | 'constraint_type' | 'constraint_date'>,
  edit: DateEdit,
): Partial<Activity> {
  const start = activity.start_date.slice(0, 10);
  if (edit.field === 'duration') return { start_date: start, duration_days: Number(edit.value) };
  if (edit.field === 'end') {
    // A milestone given a later finish has a length now, so it is a task.
    return activity.activity_type === 'milestone' && edit.value > start
      ? { start_date: start, end_date: edit.value, activity_type: 'task' }
      : { start_date: start, end_date: edit.value };
  }
  const body: Partial<Activity> =
    activity.activity_type === 'milestone'
      ? { start_date: edit.value, end_date: edit.value }
      : { start_date: edit.value, duration_days: activity.duration_days };
  return { ...body, ...(startFloorPatch({ ...activity, start_date: start }, edit.value) ?? {}) };
}

/** What Undo puts back: the edited activity's own fields and the dates of every later activity the save moved. */
interface PreviousDates {
  own: Partial<Activity>;
  moved: Array<{ id: string; start: string; end: string }>;
}

const INPUT_CLS = 'oe-input w-full tabular-nums';
const LABEL_CLS = 'flex min-w-0 flex-col gap-1 text-xs font-medium text-content-secondary';

/**
 * Start, finish and duration of one activity in its detail window.
 *
 * Typing one field settles the other two on the server (the same date rules a
 * save applies), shows which later activities a reschedule would then move, and
 * writes nothing until Save. A saved edit can be undone from its toast.
 */
export function ActivityDatesEditor({
  scheduleId,
  activity,
  isSummary,
  canEdit,
}: {
  scheduleId: string;
  activity: Activity;
  isSummary: boolean;
  canEdit: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [edit, setEdit] = useState<DateEdit | null>(null);
  const [asked, setAsked] = useState<DateEdit | null>(null);
  const [moveSuccessors, setMoveSuccessors] = useState(true);

  // A different activity, or the stored dates changing under us, drops the draft.
  useEffect(() => {
    setEdit(null);
    setAsked(null);
  }, [activity.id, activity.start_date, activity.end_date, activity.duration_days]);

  const problem = edit ? editProblem(activity, edit) : null;
  useEffect(() => {
    if (!edit || problem) {
      setAsked(null);
      return;
    }
    const timer = setTimeout(() => setAsked(edit), 250);
    return () => clearTimeout(timer);
  }, [edit, problem]);

  const body = useMemo(() => (asked ? editBody(activity, asked) : null), [activity, asked]);
  const preview = useQuery<ActivityEditPreview, Error>({
    queryKey: ['activity-edit-preview', activity.id, body],
    queryFn: () => scheduleApi.previewActivityEdit(activity.id, body as Partial<Activity>),
    enabled: body != null,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
  const shown = body != null && preview.data ? preview.data : null;

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });

  const restore = useMutation({
    mutationFn: async (previous: PreviousDates) => {
      await scheduleApi.updateActivity(activity.id, previous.own);
      // Each later activity goes back to the dates it had, not to wherever the network now puts it.
      for (const moved of previous.moved) {
        await scheduleApi.updateActivity(moved.id, { start_date: moved.start, end_date: moved.end });
      }
    },
    onSuccess: () => {
      void invalidate();
      addToast({ type: 'success', title: t('schedule.edit.undone', { defaultValue: 'Dates restored' }) });
    },
    onError: (error: unknown) => {
      void invalidate();
      addToast({
        type: 'error',
        title: t('toasts.update_failed', { defaultValue: 'Update failed' }),
        message: getErrorMessage(error),
      });
    },
  });

  const save = useMutation({
    mutationFn: async () => {
      if (!body) throw new Error('nothing to save');
      const rescheduled = moveSuccessors && (shown?.successors.length ?? 0) > 0;
      // Read before anything is written: these are the dates Undo puts back.
      const previous: PreviousDates = {
        own: {
          start_date: activity.start_date.slice(0, 10),
          end_date: activity.end_date.slice(0, 10),
          activity_type: activity.activity_type,
          constraint_type: activity.constraint_type ?? null,
          constraint_date: activity.constraint_date ?? null,
        },
        moved: rescheduled
          ? (shown?.successors ?? [])
              .filter((s) => s.start_date && s.end_date)
              .map((s) => ({ id: s.id, start: s.start_date as string, end: s.end_date as string }))
          : [],
      };
      await scheduleApi.updateActivity(activity.id, body);
      if (rescheduled) await scheduleApi.reschedule(scheduleId);
      return previous;
    },
    onSuccess: (previous) => {
      setEdit(null);
      void invalidate();
      addToast({
        type: 'success',
        title: t('schedule.edit.saved', { defaultValue: 'Dates saved' }),
        action: {
          label: t('schedule.edit.undo', { defaultValue: 'Undo' }),
          onClick: () => restore.mutate(previous),
        },
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: 'error',
        title: t('toasts.update_failed', { defaultValue: 'Update failed' }),
        message: getErrorMessage(error),
      });
      void invalidate();
    },
  });

  const editable = canEdit && !isSummary;
  const valueOf = (field: DateEditField): string => {
    if (edit?.field === field) return edit.value;
    const src = shown ?? {
      start_date: activity.start_date,
      end_date: activity.end_date,
      duration_days: activity.duration_days,
    };
    if (field === 'start') return (src.start_date ?? '').slice(0, 10);
    if (field === 'end') return (src.end_date ?? '').slice(0, 10);
    return src.duration_days == null ? '' : String(src.duration_days);
  };
  const settled = (field: DateEditField) => (edit != null && edit.field !== field ? 'bg-oe-blue/5' : '');
  const isMilestone = shown?.is_milestone ?? activity.activity_type === 'milestone';
  const changed =
    shown != null &&
    (shown.start_date?.slice(0, 10) !== activity.start_date.slice(0, 10) ||
      shown.end_date?.slice(0, 10) !== activity.end_date.slice(0, 10) ||
      shown.duration_days !== activity.duration_days);
  const dirty = edit != null && changed && problem == null;
  const waiting = edit != null && problem == null && (asked == null || asked !== edit || preview.isFetching);
  const day = (iso: string | null) => (iso ? fmtDate(iso, { day: '2-digit', month: 'short', year: 'numeric' }) : '');
  const successors = shown?.successors ?? [];
  const problemText =
    problem === 'duration'
      ? t('schedule.edit.duration_invalid', { defaultValue: 'Enter a whole number of working days, 0 or more.' })
      : problem === 'order'
        ? t('schedule.edit.finish_before_start', { defaultValue: 'The finish cannot be before the start.' })
        : problem === 'date'
          ? t('schedule.edit.date_invalid', { defaultValue: 'Enter a valid date.' })
          : null;

  return (
    <section data-testid="activity-dates-editor" className="space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium text-content-primary">
        <CalendarRange size={16} className="text-oe-blue" />
        {t('schedule.edit.title', { defaultValue: 'Dates and duration' })}
      </div>
      <div className="grid grid-cols-1 gap-3 min-[420px]:grid-cols-2">
        <label className={LABEL_CLS}>
          {t('schedule.edit.start', { defaultValue: 'Start' })}
          <input
            type="date"
            data-testid="activity-start-input"
            className={`${INPUT_CLS} ${settled('start')}`}
            value={valueOf('start')}
            disabled={!editable || save.isPending}
            onChange={(e) => setEdit({ field: 'start', value: e.target.value })}
          />
        </label>
        <label className={LABEL_CLS}>
          {t('schedule.edit.finish', { defaultValue: 'Finish' })}
          <input
            type="date"
            data-testid="activity-end-input"
            className={`${INPUT_CLS} ${settled('end')}`}
            value={valueOf('end')}
            min={valueOf('start')}
            disabled={!editable || save.isPending}
            onChange={(e) => setEdit({ field: 'end', value: e.target.value })}
          />
        </label>
        <label className={`${LABEL_CLS} min-[420px]:col-span-2`}>
          {t('schedule.edit.duration', { defaultValue: 'Duration' })}
          <span className="flex items-center gap-2">
            <input
              type="number"
              inputMode="numeric"
              min={0}
              max={MAX_TYPED_DURATION}
              step={1}
              data-testid="activity-duration-input"
              className={`${INPUT_CLS} max-w-[8rem] ${settled('duration')}`}
              value={valueOf('duration')}
              disabled={!editable || save.isPending}
              onChange={(e) => setEdit({ field: 'duration', value: e.target.value })}
            />
            <span className="text-xs font-normal text-content-tertiary">
              {t('schedule.edit.working_days', { defaultValue: 'working days' })}
            </span>
          </span>
        </label>
      </div>

      {isSummary && (
        <p data-testid="activity-dates-summary-note" className="text-xs text-content-tertiary">
          {t('schedule.edit.summary_note', {
            defaultValue: 'The dates of a summary come from the activities under it. Edit those activities to change them.',
          })}
        </p>
      )}
      {!isSummary && isMilestone && (
        <p className="flex items-center gap-1.5 text-xs text-content-tertiary">
          <Milestone size={12} aria-hidden />
          {t('schedule.edit.milestone_note', {
            defaultValue: 'A milestone has no length. Give it a duration to turn it into a task.',
          })}
        </p>
      )}
      {problemText && (
        <p role="alert" data-testid="activity-dates-problem" className="text-xs text-semantic-error">
          {problemText}
        </p>
      )}
      {preview.isError && !problemText && (
        <p role="alert" data-testid="activity-dates-error" className="text-xs text-semantic-error">
          {getErrorMessage(preview.error)}
        </p>
      )}

      {edit && !problemText && (
        <div
          data-testid="activity-dates-effect"
          aria-live="polite"
          className="space-y-2 rounded-lg border border-border-light bg-surface-secondary/40 p-3 text-xs"
        >
          {waiting && !shown ? (
            <p className="flex items-center gap-1.5 text-content-tertiary">
              <Loader2 size={12} className="animate-spin" />
              {t('schedule.edit.checking', { defaultValue: 'Checking the effect on later activities...' })}
            </p>
          ) : shown ? (
            <>
              <p className="font-medium text-content-primary">
                {successors.length === 0
                  ? t('schedule.edit.successors_none', { defaultValue: 'No later activities move.' })
                  : t('schedule.edit.successors_count', {
                      defaultValue: 'Later activities that move: {{number}}',
                      number: successors.length,
                    })}
              </p>
              {successors.length > 0 && (
                <ul className="max-h-40 space-y-1 overflow-y-auto">
                  {successors.map((s) => (
                    <li key={s.id} className="flex flex-wrap items-baseline justify-between gap-x-3 text-content-secondary">
                      <span className="min-w-0 truncate" title={s.name}>
                        {s.wbs_code ? `${s.wbs_code} ` : ''}
                        {s.name}
                      </span>
                      <span className="tabular-nums text-content-tertiary">
                        {day(s.start_date)} {'→'} {day(s.new_start_date)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {shown.network_start_date && shown.network_end_date && (
                <p data-testid="activity-dates-network-pull" className="text-semantic-warning">
                  {t('schedule.edit.network_pull', {
                    defaultValue: 'Its links would place it at {{from}} to {{to}} on the next reschedule.',
                    from: day(shown.network_start_date),
                    to: day(shown.network_end_date),
                  })}
                </p>
              )}
              {shown.project_end_before && shown.project_end_after && shown.project_end_before !== shown.project_end_after && (
                <p className="tabular-nums text-content-secondary">
                  {t('schedule.edit.project_finish', {
                    defaultValue: 'Project finish: {{from}} to {{to}}',
                    from: day(shown.project_end_before),
                    to: day(shown.project_end_after),
                  })}
                </p>
              )}
              {successors.length > 0 && (
                <label className="flex items-center gap-2 text-content-primary">
                  <input
                    type="checkbox"
                    data-testid="activity-dates-move-successors"
                    checked={moveSuccessors}
                    onChange={(e) => setMoveSuccessors(e.target.checked)}
                  />
                  {t('schedule.edit.move_successors', { defaultValue: 'Move the later activities too' })}
                </label>
              )}
            </>
          ) : null}
        </div>
      )}

      {editable && edit && (
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" type="button" onClick={() => setEdit(null)} disabled={save.isPending}>
            {t('schedule.edit.revert', { defaultValue: 'Reset' })}
          </Button>
          <Button
            type="button"
            data-testid="activity-dates-save"
            onClick={() => save.mutate()}
            loading={save.isPending}
            disabled={!dirty || waiting || preview.isError}
          >
            {t('schedule.edit.save', { defaultValue: 'Save dates' })}
          </Button>
        </div>
      )}
    </section>
  );
}
