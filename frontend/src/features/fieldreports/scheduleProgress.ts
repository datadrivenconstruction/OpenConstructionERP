// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Pure helpers for the "Schedule progress" section of the report form.
//
// The rows live in `metadata.schedule_progress`, the key the schedule module
// reads when the report is submitted. Reading and writing here never touches
// any other metadata key (template binding, import flags).

import type { Activity } from '@/features/schedule/api';

/** One activity worked on that day, as stored in `metadata.schedule_progress`. */
export interface ScheduleProgressRow {
  task_id: string;
  /** Name and WBS code kept for display; the schedule only reads the rest. */
  name: string;
  wbs_code: string;
  /** Progress when the row was added, shown as the "current" value. */
  current_percent: number;
  progress_percent: number;
  notes?: string;
}

export const SCHEDULE_PROGRESS_KEY = 'schedule_progress';

/** Whole percent in 0..100; anything unparsable reads as 0. */
export function clampPercent(value: unknown): number {
  const n = typeof value === 'number' ? value : parseFloat(String(value));
  if (!Number.isFinite(n)) return 0;
  return Math.min(100, Math.max(0, Math.round(n)));
}

/** The rows stored on a report, skipping anything that is not a usable row. */
export function readScheduleProgress(meta: Record<string, unknown> | null | undefined): ScheduleProgressRow[] {
  const raw = meta?.[SCHEDULE_PROGRESS_KEY];
  if (!Array.isArray(raw)) return [];
  const rows: ScheduleProgressRow[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const r = item as Record<string, unknown>;
    if (typeof r.task_id !== 'string' || !r.task_id) continue;
    const row: ScheduleProgressRow = {
      task_id: r.task_id,
      name: typeof r.name === 'string' ? r.name : '',
      wbs_code: typeof r.wbs_code === 'string' ? r.wbs_code : '',
      current_percent: clampPercent(r.current_percent),
      progress_percent: clampPercent(r.progress_percent),
    };
    if (typeof r.notes === 'string' && r.notes.trim()) row.notes = r.notes;
    rows.push(row);
  }
  return rows;
}

/** A copy of `meta` with the rows written; an empty list removes the key. */
export function writeScheduleProgress(
  meta: Record<string, unknown>,
  rows: ScheduleProgressRow[],
): Record<string, unknown> {
  const next = { ...meta };
  if (rows.length === 0) {
    delete next[SCHEDULE_PROGRESS_KEY];
    return next;
  }
  next[SCHEDULE_PROGRESS_KEY] = rows.map((r) => {
    const out: Record<string, unknown> = {
      task_id: r.task_id,
      name: r.name,
      wbs_code: r.wbs_code,
      current_percent: clampPercent(r.current_percent),
      progress_percent: clampPercent(r.progress_percent),
    };
    if (r.notes && r.notes.trim()) out.notes = r.notes.trim();
    return out;
  });
  return next;
}

/** Activities that can take a reading: summary rows only roll up their children. */
export function progressableActivities(activities: Activity[]): Activity[] {
  const parents = new Set(activities.map((a) => a.parent_id).filter((id): id is string => !!id));
  return activities.filter((a) => a.activity_type !== 'summary' && !parents.has(a.id));
}

/** A new row for an activity, pre-filled with its current progress. */
export function rowForActivity(activity: Activity): ScheduleProgressRow {
  const current = clampPercent(activity.progress_pct);
  return {
    task_id: activity.id,
    name: activity.name,
    wbs_code: activity.wbs_code ?? '',
    current_percent: current,
    progress_percent: current,
  };
}
