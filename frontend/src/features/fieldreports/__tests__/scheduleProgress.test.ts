// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import type { Activity } from '@/features/schedule/api';
import {
  clampPercent,
  progressableActivities,
  readScheduleProgress,
  rowForActivity,
  writeScheduleProgress,
} from '../scheduleProgress';
import { buildFieldReportPatch, fieldReportFormState } from '../FieldReportsPage';
import type { FieldReport } from '../api';

const act = (over: Partial<Activity>): Activity =>
  ({
    id: 'a',
    schedule_id: 's',
    parent_id: null,
    name: 'Pour slab',
    wbs_code: '1.1',
    progress_pct: 30,
    activity_type: 'task',
    ...over,
  }) as Activity;

describe('scheduleProgress helpers', () => {
  it('clamps to 0..100 and reads junk as 0', () => {
    expect(clampPercent(150)).toBe(100);
    expect(clampPercent(-4)).toBe(0);
    expect(clampPercent('42.4')).toBe(42);
    expect(clampPercent('abc')).toBe(0);
  });

  it('keeps every other metadata key when writing rows', () => {
    const meta = { template_id: 't1', imported: true };
    const out = writeScheduleProgress(meta, [rowForActivity(act({}))]);
    expect(out.template_id).toBe('t1');
    expect(out.imported).toBe(true);
    expect(readScheduleProgress(out)).toHaveLength(1);
    expect(meta).toEqual({ template_id: 't1', imported: true });
  });

  it('removes the key when no rows are left', () => {
    const out = writeScheduleProgress({ schedule_progress: [{ task_id: 'a' }], x: 1 }, []);
    expect('schedule_progress' in out).toBe(false);
    expect(out.x).toBe(1);
  });

  it('writes the shape the schedule handler reads', () => {
    const row = { ...rowForActivity(act({ id: 'T1' })), progress_percent: 60, notes: ' rebar done ' };
    const [w] = writeScheduleProgress({}, [row]).schedule_progress as Array<Record<string, unknown>>;
    expect(w).toMatchObject({ task_id: 'T1', progress_percent: 60, notes: 'rebar done' });
  });

  it('skips unusable stored rows', () => {
    expect(readScheduleProgress({ schedule_progress: [null, 3, { task_id: '' }, { task_id: 'ok' }] })).toHaveLength(1);
    expect(readScheduleProgress(undefined)).toEqual([]);
  });

  it('does not offer summary rows or parents of other activities', () => {
    const list = [
      act({ id: 'sum', activity_type: 'summary' }),
      act({ id: 'parent' }),
      act({ id: 'child', parent_id: 'parent' }),
      act({ id: 'leaf' }),
    ];
    expect(progressableActivities(list).map((a) => a.id)).toEqual(['child', 'leaf']);
  });
});

describe('editing the rows counts as a metadata change', () => {
  const report = { report_date: '2026-07-01', metadata: { template_id: 't1' } } as unknown as FieldReport;
  const base = fieldReportFormState(report, '2026-07-01');

  it('sends no metadata when nothing moved', () => {
    expect(buildFieldReportPatch(base, base, { metadata: {} })).toEqual({});
  });

  it('sends the whole metadata when a row is added', () => {
    const form = { ...base, scheduleProgress: [rowForActivity(act({}))] };
    const full = { metadata: { template_id: 't1', schedule_progress: [] } };
    expect(buildFieldReportPatch(form, base, full).metadata).toBe(full.metadata);
  });
});
