import { describe, expect, it, vi } from 'vitest';
import {
  defaultComparePair,
  groupWalksByWeek,
  nextPointId,
  routePath,
  sheetFraction,
  todayIso,
  viewerHotspots,
  weekOf,
} from '../walkModel';
import type { SiteWalk } from '../walksApi';

const walk = (id: string, walk_date: string, title = id) => ({ id, walk_date, title }) as SiteWalk;

describe('walk timeline', () => {
  it('finds the Monday of the week', () => {
    expect(weekOf('2026-11-04')).toBe('2026-11-02');
    expect(weekOf('2026-11-02')).toBe('2026-11-02');
    expect(weekOf('2026-11-08')).toBe('2026-11-02');
  });

  it('groups walks by week, newest first', () => {
    const groups = groupWalksByWeek([walk('a', '2026-11-02'), walk('b', '2026-11-10'), walk('c', '2026-11-05')]);
    expect(groups.map((g) => g.week)).toEqual(['2026-11-09', '2026-11-02']);
    expect(groups[1]!.walks.map((w) => w.id)).toEqual(['c', 'a']);
  });
});

describe('sheet geometry', () => {
  it('turns a click into clamped sheet fractions', () => {
    const rect = { left: 100, top: 50, width: 200, height: 100 };
    expect(sheetFraction(rect, 200, 100)).toEqual({ x: 0.5, y: 0.5 });
    expect(sheetFraction(rect, 400, 0)).toEqual({ x: 1, y: 0 });
    expect(sheetFraction({ ...rect, width: 0 }, 1, 1)).toBeNull();
  });

  it('draws the route in walk order', () => {
    expect(routePath([{ x: 0.1, y: 0.2 }, { x: 0.5, y: 0.5 }], 100, 100)).toBe('M10.0,20.0 L50.0,50.0');
  });
});

describe('viewer wiring', () => {
  it('maps neighbour hotspots onto viewer markers', () => {
    const onSelect = vi.fn();
    const spots = viewerHotspots(
      [{ role: 'next', point_id: 'p2', station: 'P2', bearing_deg: 90, yaw_deg: 15 }],
      (h) => h.station,
      onSelect,
    );
    expect(spots[0]).toMatchObject({ id: 'next-p2', yaw: 15, label: 'P2' });
    spots[0]!.onSelect();
    expect(onSelect).toHaveBeenCalledWith('p2');
  });

  it('starts a comparison with the oldest and newest capture', () => {
    const items = [
      { walk_id: 'w1', point: { photo: {} } },
      { walk_id: 'w2', point: { photo: null } },
      { walk_id: 'w3', point: { photo: {} } },
    ] as never[];
    expect(defaultComparePair(items)).toEqual(['w1', 'w3']);
    expect(defaultComparePair(items.slice(0, 2))).toBeNull();
  });

  it('steps to the next point and wraps', () => {
    const pts = [{ id: 'a' }, { id: 'b' }];
    expect(nextPointId(pts, 'a')).toBe('b');
    expect(nextPointId(pts, 'b')).toBe('a');
    expect(nextPointId([], null)).toBeNull();
    expect(todayIso(new Date(2026, 0, 5))).toBe('2026-01-05');
  });
});
