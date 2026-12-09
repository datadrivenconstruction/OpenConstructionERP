import { describe, expect, it } from 'vitest';
import { resolveActivityStatus } from '../../4dStatus';
import {
  activitiesForElements, barSpan, buildGanttRows, fitWindow, invertElementLinks,
  jumpDateFor, MIN_WINDOW_MS, msToFrac, panWindow, visibleRowRange, windowAround,
  withStatusAt, zoomWindow,
} from '../ganttModel';

const D = (s: string) => Date.parse(s);
const act = (id: string, s: string | null, e: string | null) => ({ id, name: id, start_date: s, end_date: e });

describe('buildGanttRows', () => {
  it('sorts by start, drops undated, colours by status at the date', () => {
    const rows = buildGanttRows(
      [act('b', '2026-02-01', '2026-02-10'), act('a', '2026-01-01', '2026-01-10'), act('x', null, null)],
      D('2026-01-05'),
    );
    expect(rows.map((r) => [r.id, r.status])).toEqual([['a', 'in_progress'], ['b', 'not_started']]);
    expect(withStatusAt(rows, D('2026-03-01')).map((r) => r.status)).toEqual(['completed', 'completed']);
  });
});

describe('visibleRowRange (5k rows)', () => {
  it('mounts only the viewport plus overscan', () => {
    const { first, last } = visibleRowRange(5000, 16 * 2000, 80, 16, 4);
    expect(first).toBe(1996);
    expect(last - first).toBeLessThanOrEqual(15);
    expect(visibleRowRange(5000, 1e9, 80, 16).last).toBe(5000);
    expect(visibleRowRange(0, 0, 80, 16)).toEqual({ first: 0, last: 0 });
  });
});

describe('window zoom', () => {
  const b = fitWindow(D('2026-01-01'), D('2026-12-31'));
  it('keeps the anchor fixed and stays inside bounds', () => {
    const z = zoomWindow(b, 0.5, 0.5, b);
    expect(z.toMs - z.fromMs).toBeCloseTo((b.toMs - b.fromMs) / 2);
    expect(msToFrac((b.fromMs + b.toMs) / 2, z)).toBeCloseTo(0.5);
    expect(zoomWindow(b, 2, 0.5, b)).toEqual(b);
    const tiny = zoomWindow(z, 1e-9, 0, b);
    expect(tiny.toMs - tiny.fromMs).toBe(MIN_WINDOW_MS);
  });
  it('pans with clamping and frames a bar', () => {
    const z = zoomWindow(b, 0.25, 0, b);
    expect(panWindow(z, -1e12, b).fromMs).toBe(b.fromMs);
    expect(panWindow(z, 1e12, b).toMs).toBe(b.toMs);
    const w = windowAround({ startMs: D('2026-06-01'), endMs: D('2026-06-11') }, b);
    expect(w.fromMs).toBeLessThan(D('2026-06-01'));
    expect(w.toMs).toBeGreaterThan(D('2026-06-11'));
  });
});

describe('barSpan', () => {
  const win = { fromMs: D('2026-01-01'), toMs: D('2026-01-11') };
  it('clips, keeps one-day bars visible, hides outside bars', () => {
    expect(barSpan({ startMs: D('2025-12-01'), endMs: D('2026-02-01') }, win)).toEqual({ start: 0, size: 1 });
    expect(barSpan({ startMs: D('2026-01-03'), endMs: D('2026-01-03') }, win)!.size).toBeGreaterThan(0.05);
    expect(barSpan({ startMs: D('2026-03-01'), endMs: D('2026-03-02') }, win)).toBeNull();
  });
});

describe('element links', () => {
  const e2a = new Map<string, readonly string[]>([['e1', ['a', 'b']], ['e2', ['b']]]);
  it('inverts and resolves selection to activities', () => {
    expect(invertElementLinks(e2a).get('b')).toEqual(['e1', 'e2']);
    expect([...activitiesForElements(['e2', 'zz'], e2a)]).toEqual(['b']);
  });
  it('jumps to the bar start', () => {
    expect(jumpDateFor({ startMs: 5 })).toBe(5);
  });
});

describe('status parity with element colouring', () => {
  it('start-only / end-only activities match resolveActivityStatus at every cursor', () => {
    const list = [act('s', '2026-02-01', null), act('e', null, '2026-02-10'), act('f', '2026-02-01', '2026-02-10')];
    const base = buildGanttRows(list, D('2026-01-01'));
    for (const d of ['2026-01-15', '2026-02-05', '2026-02-10', '2026-03-01']) {
      const rows = withStatusAt(base, D(d));
      for (const r of rows) {
        expect(r.status, `${r.id}@${d}`).toBe(resolveActivityStatus(list.find((a) => a.id === r.id)!, D(d)));
      }
    }
  });
});
