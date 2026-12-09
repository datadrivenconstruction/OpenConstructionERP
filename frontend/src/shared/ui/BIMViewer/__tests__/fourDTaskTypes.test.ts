import { describe, expect, it } from 'vitest';
import {
  DEFAULT_APPEARANCE,
  TASK_TYPES,
  lookTable,
  mergeAppearance,
  normalizeTaskType,
  taskTypeCode,
} from '../fourDTaskTypes';
import { FOURD_COMPLETED, FOURD_IN_PROGRESS, FOURD_NOT_STARTED, FourDTimeIndex } from '../fourDTimeIndex';
import type { FourDActivity } from '../4dStatus';

const d = (s: string) => Date.parse(s);

function indexFor(type: string | null | undefined) {
  const acts = new Map<string, FourDActivity>([
    ['a', { id: 'a', name: 'A', start_date: '2026-05-10', end_date: '2026-05-20', task_type: type }],
  ]);
  return new FourDTimeIndex(new Map([['el', ['a']]]), acts);
}

/** The look the viewer would paint for the element at `t`. */
function lookAt(type: string, t: number) {
  const idx = indexFor(type);
  idx.seek(t);
  const table = lookTable(DEFAULT_APPEARANCE);
  return { state: idx.states[0], look: table[idx.types[0]! * 4 + idx.states[0]!] };
}

describe('task type normalisation', () => {
  it('keeps known types and falls back to construct', () => {
    expect(normalizeTaskType('Demolish')).toBe('demolish');
    expect(normalizeTaskType('nonsense')).toBe('construct');
    expect(normalizeTaskType(null)).toBe('construct');
    expect(TASK_TYPES.map(taskTypeCode)).toEqual([0, 1, 2, 3, 4]);
  });
});

describe('look per task type across the timeline', () => {
  const before = d('2026-05-01');
  const during = d('2026-05-15');
  const after = d('2026-06-01');

  it('construct: transparent ghost, then amber, then the model colour', () => {
    expect(lookAt('construct', before).look).toMatchObject({ visible: true, opacity: 0.2, color: '#9ca3af' });
    expect(lookAt('construct', during).look).toMatchObject({ visible: true, color: '#f59e0b', opacity: 1 });
    expect(lookAt('construct', after).look).toMatchObject({ visible: true, color: null, opacity: 1 });
  });

  it('demolish: standing, then marked, then gone', () => {
    expect(lookAt('demolish', before).look).toMatchObject({ visible: true, color: null, opacity: 1 });
    expect(lookAt('demolish', during).look).toMatchObject({ visible: true, color: '#ef4444' });
    expect(lookAt('demolish', after).look?.visible).toBe(false);
  });

  it('temporary: absent, yellow while the works run, absent again', () => {
    expect(lookAt('temporary', before).look?.visible).toBe(false);
    expect(lookAt('temporary', during).look).toMatchObject({ visible: true, color: '#facc15' });
    expect(lookAt('temporary', after).look?.visible).toBe(false);
  });

  it('install: ghost, then blue, then normal', () => {
    expect(lookAt('install', before).look).toMatchObject({ visible: true, opacity: 0.2 });
    expect(lookAt('install', during).look).toMatchObject({ color: '#3b82f6' });
    expect(lookAt('install', after).look).toMatchObject({ color: null, opacity: 1 });
  });

  it('maintain: always shown, teal only while the work runs', () => {
    expect(lookAt('maintain', before).look).toMatchObject({ visible: true, color: null });
    expect(lookAt('maintain', during).look).toMatchObject({ color: '#14b8a6' });
    expect(lookAt('maintain', after).look).toMatchObject({ visible: true, color: null });
  });

  it('keeps the status codes the type does not change', () => {
    expect(lookAt('demolish', before).state).toBe(FOURD_NOT_STARTED);
    expect(lookAt('demolish', during).state).toBe(FOURD_IN_PROGRESS);
    expect(lookAt('demolish', after).state).toBe(FOURD_COMPLETED);
  });

  it('treats a missing or unknown type as construct', () => {
    expect(indexFor(undefined).types[0]).toBe(0);
    expect(indexFor('bogus').types[0]).toBe(0);
    expect(indexFor('temporary').types[0]).toBe(taskTypeCode('temporary'));
  });

  it('takes the type of the earliest-starting linked activity', () => {
    const acts = new Map<string, FourDActivity>([
      ['late', { id: 'late', name: 'L', start_date: '2026-07-01', end_date: '2026-07-09', task_type: 'demolish' }],
      ['early', { id: 'early', name: 'E', start_date: '2026-05-01', end_date: '2026-05-09', task_type: 'install' }],
    ]);
    const idx = new FourDTimeIndex(new Map([['el', ['late', 'early']]]), acts);
    expect(idx.types[0]).toBe(taskTypeCode('install'));
  });
});

describe('appearance configuration', () => {
  it('overlays saved looks on the defaults and ignores broken parts', () => {
    const merged = mergeAppearance({
      demolish: { in_progress: { color: '#00ff00', opacity: 5 }, completed: { visible: 'no' } },
      bogus: {},
    });
    expect(merged.demolish.in_progress).toMatchObject({ color: '#00ff00', opacity: 1 });
    expect(merged.demolish.completed).toEqual(DEFAULT_APPEARANCE.demolish.completed);
    expect(merged.construct).toEqual(DEFAULT_APPEARANCE.construct);
  });

  it('lays the table out as type * 4 + status with unlinked untouched', () => {
    const table = lookTable(DEFAULT_APPEARANCE);
    expect(table).toHaveLength(20);
    expect(table[0]).toBeNull();
    expect(table[taskTypeCode('demolish') * 4 + 3]?.visible).toBe(false);
  });
});
