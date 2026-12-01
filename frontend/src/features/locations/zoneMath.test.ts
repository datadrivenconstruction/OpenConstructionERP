// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';

import {
  ZONE_STATUS_HEX,
  elementColoursAt,
  groupStatusAt,
  pctAt,
  pointInPolygon,
  statusFor,
  timelineRange,
  zonesInLasso,
} from './zoneMath';
import type { ZoneTimeline } from './api';

const square: [number, number][] = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]];

describe('zone status', () => {
  it('follows the server rules', () => {
    expect(statusFor(null, false, false)).toBe('not_started');
    expect(statusFor(40, false, false)).toBe('in_progress');
    expect(statusFor(100, false, false)).toBe('done');
    expect(statusFor(100, false, true)).toBe('inspected');
    expect(statusFor(100, true, true)).toBe('issues');
  });

  it('resolves a group at a date from one fetched timeline', () => {
    const tl: ZoneTimeline = {
      groups: [
        {
          location_id: 'z1',
          series: [['2026-03-01T00:00:00Z', 30], ['2026-04-01T00:00:00Z', 100]],
          inspected_at: '2026-04-10T00:00:00Z',
          issues: [['2026-05-01T00:00:00Z', '2026-05-15T00:00:00Z']],
        },
      ],
      elements: { a: 0, b: 0 },
    };
    const g = tl.groups[0]!;
    expect(pctAt(g.series, Date.parse('2026-02-01'))).toBeNull();
    expect(groupStatusAt(g, Date.parse('2026-02-01'))).toBe('not_started');
    expect(groupStatusAt(g, Date.parse('2026-03-15'))).toBe('in_progress');
    expect(groupStatusAt(g, Date.parse('2026-04-05'))).toBe('done');
    expect(groupStatusAt(g, Date.parse('2026-04-20'))).toBe('inspected');
    expect(groupStatusAt(g, Date.parse('2026-05-05'))).toBe('issues');
    expect(groupStatusAt(g, Date.parse('2026-06-01'))).toBe('inspected');
    expect(elementColoursAt(tl, Date.parse('2026-04-05'))).toEqual({
      a: ZONE_STATUS_HEX.done,
      b: ZONE_STATUS_HEX.done,
    });
    expect(timelineRange(tl)).toEqual([Date.parse('2026-03-01T00:00:00Z'), Date.parse('2026-05-15T00:00:00Z')]);
  });
});

describe('sheet geometry', () => {
  it('tests points against an outline', () => {
    expect(pointInPolygon([0.2, 0.2], square)).toBe(true);
    expect(pointInPolygon([0.5, 0.2], square)).toBe(false);
  });

  it('selects zones whose centre falls inside a lasso', () => {
    const lasso: [number, number][] = [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]];
    const zones = [
      { id: 'in', polygon: square },
      { id: 'out', polygon: square.map(([x, y]) => [x + 0.5, y] as [number, number]) },
      { id: 'none', polygon: null },
    ];
    expect(zonesInLasso(lasso, zones)).toEqual(['in']);
  });
});
