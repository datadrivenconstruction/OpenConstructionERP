// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { scheduleApi } from '@/features/schedule/api';
import {
  clampPercent,
  progressableActivities,
  rowForActivity,
  type ScheduleProgressRow,
} from './scheduleProgress';

const MAX_SUGGESTIONS = 8;

interface Props {
  projectId: string;
  rows: ScheduleProgressRow[];
  onChange: (rows: ScheduleProgressRow[]) => void;
  /** Progress is applied on submit, so a submitted report only shows its rows. */
  readOnly: boolean;
}

export function ScheduleProgressPicker({ projectId, rows, onChange, readOnly }: Props) {
  const { t } = useTranslation();
  const [scheduleId, setScheduleId] = useState('');
  const [search, setSearch] = useState('');

  const schedulesQ = useQuery({
    queryKey: ['fieldreports', 'schedules', projectId],
    queryFn: () => scheduleApi.listSchedules(projectId, { limit: 100 }),
    enabled: !!projectId && !readOnly,
  });
  const schedules = schedulesQ.data?.items ?? [];
  const activeScheduleId = scheduleId || schedules[0]?.id || '';

  const ganttQ = useQuery({
    queryKey: ['fieldreports', 'schedule-activities', activeScheduleId],
    queryFn: () => scheduleApi.getGantt(activeScheduleId),
    enabled: !!activeScheduleId && !readOnly,
  });

  const taken = useMemo(() => new Set(rows.map((r) => r.task_id)), [rows]);
  const suggestions = useMemo(() => {
    const q = search.trim().toLowerCase();
    return progressableActivities(ganttQ.data?.activities ?? [])
      .filter((a) => !taken.has(a.id))
      .filter((a) => !q || a.name.toLowerCase().includes(q) || (a.wbs_code ?? '').toLowerCase().includes(q))
      .slice(0, MAX_SUGGESTIONS);
  }, [ganttQ.data, taken, search]);

  const patchRow = (taskId: string, patch: Partial<ScheduleProgressRow>) =>
    onChange(rows.map((r) => (r.task_id === taskId ? { ...r, ...patch } : r)));

  return (
    <div className="space-y-3" data-testid="schedule-progress">
      <p className="text-xs text-content-tertiary">
        {readOnly
          ? t('fieldreports.schedule_progress_readonly', {
              defaultValue:
                'Progress is applied to the schedule when a report is submitted, so it can no longer be changed here.',
            })
          : t('fieldreports.schedule_progress_hint', {
              defaultValue:
                'Add the schedule activities worked on today and set their new progress. It is applied to the schedule when you submit the report.',
            })}
      </p>

      {rows.length === 0 && readOnly && (
        <p className="text-sm text-content-secondary">
          {t('fieldreports.schedule_progress_none', { defaultValue: 'No schedule progress was reported.' })}
        </p>
      )}

      {rows.length > 0 && (
        <ul className="divide-y divide-border-light rounded-lg border border-border-light">
          {rows.map((r) => (
            <li key={r.task_id} className="grid gap-2 p-3 sm:grid-cols-[1fr_auto]">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-content-primary">
                  {r.wbs_code ? `${r.wbs_code}  ` : ''}
                  {r.name}
                </p>
                <p className="text-xs text-content-tertiary">
                  {t('fieldreports.schedule_progress_current', {
                    defaultValue: 'Current: {{pct}}%',
                    pct: r.current_percent,
                  })}
                  {r.progress_percent < r.current_percent &&
                    ` · ${t('fieldreports.schedule_progress_lowered', { defaultValue: 'lower than current' })}`}
                </p>
                {!readOnly && (
                  <input
                    className="oe-input mt-2 w-full"
                    value={r.notes ?? ''}
                    maxLength={500}
                    placeholder={t('fieldreports.schedule_progress_note', { defaultValue: 'Note (optional)' })}
                    aria-label={t('fieldreports.schedule_progress_note', { defaultValue: 'Note (optional)' })}
                    onChange={(e) => patchRow(r.task_id, { notes: e.target.value })}
                  />
                )}
                {readOnly && r.notes && <p className="mt-1 text-xs text-content-secondary">{r.notes}</p>}
              </div>
              <div className="flex items-start gap-2">
                <label className="text-xs text-content-secondary">
                  <span className="mb-1 block">
                    {t('fieldreports.schedule_progress_new', { defaultValue: 'New progress (%)' })}
                  </span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={1}
                    className="oe-input w-24"
                    value={r.progress_percent}
                    disabled={readOnly}
                    onChange={(e) => patchRow(r.task_id, { progress_percent: clampPercent(e.target.value) })}
                  />
                </label>
                {!readOnly && (
                  <button
                    type="button"
                    className="mt-5 rounded p-1.5 text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error"
                    aria-label={t('fieldreports.schedule_progress_remove', { defaultValue: 'Remove activity' })}
                    onClick={() => onChange(rows.filter((x) => x.task_id !== r.task_id))}
                  >
                    <Trash2 size={14} />
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      {!readOnly && (
        <div className="space-y-2">
          {schedulesQ.isSuccess && schedules.length === 0 && (
            <p className="text-sm text-content-secondary">
              {t('fieldreports.schedule_progress_no_schedule', {
                defaultValue: 'This project has no schedule yet.',
              })}
            </p>
          )}
          {schedules.length > 1 && (
            <select
              className="oe-input oe-select w-full"
              value={activeScheduleId}
              aria-label={t('fieldreports.schedule_progress_schedule', { defaultValue: 'Schedule' })}
              onChange={(e) => setScheduleId(e.target.value)}
            >
              {schedules.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
          {schedules.length > 0 && (
            <>
              <input
                className="oe-input w-full"
                value={search}
                placeholder={t('fieldreports.schedule_progress_search', {
                  defaultValue: 'Search activities to add',
                })}
                aria-label={t('fieldreports.schedule_progress_search', {
                  defaultValue: 'Search activities to add',
                })}
                onChange={(e) => setSearch(e.target.value)}
              />
              {ganttQ.isSuccess && suggestions.length === 0 && (
                <p className="text-xs text-content-tertiary">
                  {t('fieldreports.schedule_progress_no_match', { defaultValue: 'No activities to add.' })}
                </p>
              )}
              <ul className="space-y-1">
                {suggestions.map((a) => (
                  <li key={a.id}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-secondary"
                      onClick={() => {
                        onChange([...rows, rowForActivity(a)]);
                        setSearch('');
                      }}
                    >
                      <Plus size={14} className="shrink-0 text-oe-blue" />
                      <span className="truncate">
                        {a.wbs_code ? `${a.wbs_code}  ` : ''}
                        {a.name}
                      </span>
                      <span className="ml-auto shrink-0 text-xs text-content-tertiary">
                        {clampPercent(a.progress_pct)}%
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}
