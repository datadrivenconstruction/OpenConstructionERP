import { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { scheduleApi, type Activity } from './api';
import { startFloorPatch } from './ganttFloor';

const INPUT_CLS =
  'w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5 text-sm tabular-nums ' +
  'text-content-primary focus:border-oe-blue focus:outline-none disabled:opacity-60';

const day = (iso: string) => (iso ?? '').slice(0, 10);

function calendarDelta(a: string, b: string): number {
  return Math.round((new Date(b).getTime() - new Date(a).getTime()) / 86_400_000);
}

function shiftIso(iso: string, days: number): string {
  const d = new Date(iso);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** A whole number of working days, 1 or more; `null` for anything else. */
export function parseDuration(raw: string): number | null {
  if (!/^\d+$/.test(raw.trim())) return null;
  const n = Number(raw);
  return n >= 1 ? n : null;
}

/**
 * Start, end and duration of one task, editable from the Gantt task window.
 *
 * Writes through the same PATCH the table uses. A typed start moves the whole
 * bar (the end shifts with it); a typed end changes the length; a typed
 * duration is working days on the task's calendar and the server places the
 * end. The server's answer refills the other two fields.
 */
export function ActivityDatesEditor({
  scheduleId,
  activity,
  canEdit,
}: {
  scheduleId: string;
  activity: Activity;
  canEdit: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const [start, setStart] = useState(day(activity.start_date));
  const [end, setEnd] = useState(day(activity.end_date));
  const [duration, setDuration] = useState(String(activity.duration_days));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setStart(day(activity.start_date));
    setEnd(day(activity.end_date));
    setDuration(String(activity.duration_days));
    setError(null);
  }, [activity.id, activity.start_date, activity.end_date, activity.duration_days]);

  const isMilestone = activity.activity_type === 'milestone';
  const isSummary = activity.activity_type === 'summary';
  const disabled = !canEdit || isSummary;

  const save = useMutation({
    mutationFn: (body: Partial<Activity>) => scheduleApi.updateActivity(activity.id, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });
    },
    onError: (err) => {
      setStart(day(activity.start_date));
      setEnd(day(activity.end_date));
      setDuration(String(activity.duration_days));
      addToast({
        type: 'error',
        title: t('schedule.task_dates_save_failed', { defaultValue: 'Could not save the dates.' }),
        message: getErrorMessage(err),
      });
    },
  });

  const validDate = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v) && !Number.isNaN(new Date(v).getTime());
  const invalidDate = () => t('schedule.task_date_invalid', { defaultValue: 'Enter a valid date.' });

  const commitStart = () => {
    const current = day(activity.start_date);
    if (start === current) return setError(null);
    if (!validDate(start)) return setError(invalidDate());
    setError(null);
    // The bar keeps its calendar span, as when it is dragged or typed in the table.
    const endShifted = shiftIso(day(activity.end_date), calendarDelta(current, start));
    save.mutate({
      start_date: start,
      end_date: endShifted,
      ...(startFloorPatch({ ...activity, start_date: current }, start) ?? {}),
    });
  };

  const commitEnd = () => {
    if (end === day(activity.end_date)) return setError(null);
    if (!validDate(end)) return setError(invalidDate());
    if (end < day(activity.start_date)) {
      return setError(t('schedule.task_end_before_start', { defaultValue: 'The end cannot be before the start.' }));
    }
    setError(null);
    save.mutate({ end_date: end });
  };

  const commitDuration = () => {
    if (duration === String(activity.duration_days)) return setError(null);
    const n = parseDuration(duration);
    if (n === null) {
      return setError(
        t('schedule.task_duration_invalid', { defaultValue: 'Enter a whole number of working days, 1 or more.' }),
      );
    }
    setError(null);
    save.mutate({ duration_days: n });
  };

  const onEnter = (commit: () => void) => (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      commit();
    }
  };

  return (
    <div data-testid="activity-dates-editor" className="space-y-2 rounded-lg border border-border-light p-3">
      <div className="grid grid-cols-3 gap-2">
        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('schedule.start_date', { defaultValue: 'Start' })}
          <input
            type="date"
            data-testid="activity-start-input"
            className={INPUT_CLS}
            value={start}
            disabled={disabled}
            onChange={(e) => setStart(e.target.value)}
            onBlur={commitStart}
            onKeyDown={onEnter(commitStart)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('schedule.end_date', { defaultValue: 'End' })}
          <input
            type="date"
            data-testid="activity-end-input"
            className={INPUT_CLS}
            value={end}
            min={day(activity.start_date)}
            disabled={disabled || isMilestone}
            onChange={(e) => setEnd(e.target.value)}
            onBlur={commitEnd}
            onKeyDown={onEnter(commitEnd)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-content-secondary">
          {t('schedule.task_duration_days', { defaultValue: 'Working days' })}
          <input
            type="number"
            min={1}
            step={1}
            inputMode="numeric"
            data-testid="activity-duration-input"
            className={INPUT_CLS}
            value={duration}
            disabled={disabled || isMilestone}
            onChange={(e) => setDuration(e.target.value)}
            onBlur={commitDuration}
            onKeyDown={onEnter(commitDuration)}
          />
        </label>
      </div>
      {error && (
        <p role="alert" data-testid="activity-dates-error" className="text-xs text-semantic-error">
          {error}
        </p>
      )}
      <p className="text-xs text-content-tertiary">
        {isSummary
          ? t('schedule.task_dates_summary_hint', { defaultValue: 'The dates of a section come from its tasks.' })
          : isMilestone
            ? t('schedule.task_dates_milestone_hint', {
                defaultValue: 'A milestone has no duration. Changing its start moves the milestone.',
              })
            : t('schedule.task_dates_hint', {
                defaultValue: 'Working days follow this task calendar. Changing one field updates the others.',
              })}
      </p>
    </div>
  );
}
