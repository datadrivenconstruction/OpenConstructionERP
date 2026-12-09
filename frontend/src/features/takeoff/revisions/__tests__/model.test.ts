import { describe, expect, it } from 'vitest';
import type { MeasurementChange } from '../api';
import { groupChanges, needsAttention, regionOf, signed } from '../lib/model';

const c = (id: string, status: MeasurementChange['status'], extra: Partial<MeasurementChange> = {}): MeasurementChange => ({
  measurement_id: id,
  status,
  basis: 'linework',
  action: 'keep',
  reason: '',
  confidence: 1,
  points_after: [],
  page_old: 1,
  ...extra,
});

describe('revision model', () => {
  it('orders groups by review priority and drops empty ones', () => {
    const g = groupChanges([c('1', 'unchanged'), c('2', 'removed'), c('3', 'affected')], false);
    expect(g.map((x) => x.status)).toEqual(['removed', 'affected', 'unchanged']);
    expect(groupChanges([c('1', 'unchanged')], true)).toEqual([]);
  });

  it('flags unverifiable measurements even when unchanged', () => {
    expect(needsAttention(c('1', 'unchanged'))).toBe(false);
    expect(needsAttention(c('1', 'unchanged', { basis: 'none' }))).toBe(true);
    expect(needsAttention(c('1', 'moved'))).toBe(true);
  });

  it('picks the changed region, else the point bounds, else nothing', () => {
    expect(regionOf(c('1', 'affected', { regions: [[1, 2, 3, 4]] }))).toEqual([1, 2, 3, 4]);
    expect(regionOf(c('1', 'moved', { points_after: [{ x: 5, y: 9 }, { x: 1, y: 3 }] }))).toEqual([1, 3, 5, 9]);
    expect(regionOf(c('1', 'removed'))).toBeNull();
  });

  it('formats signed deltas', () => {
    expect(signed('4.0000')).toBe('+4');
    expect(signed('-1.5')).toBe('-1.5');
    expect(signed('0.0000')).toBe('0');
    expect(signed('-0.001')).toBe('0');
    expect(signed('x')).toBe('-');
  });
});
