import { describe, expect, it } from 'vitest';
import { PLAN_ACTUAL_HEX as C, colorsFor, countByState, isoDay, type PlanActualActivity } from './colors';

const act = (over: Partial<PlanActualActivity>): PlanActualActivity => ({
  id: 'a',
  name: 'A',
  wbs_code: '1',
  planned_pct: 0,
  actual_pct: 0,
  variance_pct: 0,
  state: 'not_started',
  critical: false,
  total_float: null,
  element_ids: [],
  ...over,
});

describe('colorsFor', () => {
  const late = act({ id: 'l', planned_pct: 60, actual_pct: 20, state: 'late', element_ids: ['e1'] });
  const ahead = act({ id: 'h', planned_pct: 30, actual_pct: 100, state: 'ahead', element_ids: ['e2'] });
  const idle = act({ id: 'n', element_ids: ['e3'] });

  it('off paints nothing', () => {
    expect(colorsFor([late], 'off', false)).toEqual({});
  });

  it('plan and actual read their own percentage', () => {
    expect(colorsFor([late, ahead, idle], 'plan', false)).toEqual({ e1: C.inProgress, e2: C.inProgress, e3: C.pending });
    expect(colorsFor([late, ahead, idle], 'actual', false)).toEqual({ e1: C.inProgress, e2: C.done, e3: C.pending });
  });

  it('variance paints late as warning and ahead as info, leaves unstarted faded', () => {
    expect(colorsFor([late, ahead, idle], 'variance', false)).toEqual({ e1: C.late, e2: C.ahead });
  });

  it('an element shared by activities shows the worst variance', () => {
    const shared = act({ id: 's', state: 'ahead', planned_pct: 10, actual_pct: 50, element_ids: ['e1'] });
    expect(colorsFor([shared, late], 'variance', false).e1).toBe(C.late);
    expect(colorsFor([late, shared], 'variance', false).e1).toBe(C.late);
  });

  it('critical overrides the mode colour for unfinished work only', () => {
    const open = act({ id: 'c1', critical: true, actual_pct: 40, planned_pct: 40, state: 'on_track', element_ids: ['e1'] });
    const done = act({ id: 'c2', critical: true, actual_pct: 100, planned_pct: 100, state: 'on_track', element_ids: ['e2'] });
    const out = colorsFor([open, done], 'actual', true);
    expect(out.e1).toBe(C.critical);
    expect(out.e2).toBe(C.done);
  });

  it('critical alone works with the mode off', () => {
    const open = act({ critical: true, actual_pct: 10, element_ids: ['e1', 'e2'] });
    expect(colorsFor([open, idle], 'off', true)).toEqual({ e1: C.critical, e2: C.critical });
  });
});

describe('helpers', () => {
  it('counts activities by variance state', () => {
    expect(countByState([act({ state: 'late' }), act({ state: 'late' }), act({ state: 'ahead' })])).toEqual({
      not_started: 0,
      on_track: 0,
      late: 2,
      ahead: 1,
    });
  });
  it('isoDay is the UTC day', () => {
    expect(isoDay(Date.UTC(2026, 0, 6, 23, 59))).toBe('2026-01-06');
  });
});
