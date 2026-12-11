import { describe, expect, it } from 'vitest';
import type { LogicFinding } from './api';
import { findingElementIds, findingsOfRoom, focusTimeMs, nextOpenRoom } from './reviewState';

const f = (over: Partial<LogicFinding>): LogicFinding => ({
  key: 'k',
  kind: 'missing_logic',
  rule: 'hosts',
  room: 'R1',
  predecessor_activity_id: 'a',
  successor_activity_id: 'b',
  predecessor_activity_name: 'Walls',
  successor_activity_name: 'Doors',
  predecessor_finish: '2027-03-20',
  successor_start: '2027-03-10',
  days_early: 0,
  confidence: 0.7,
  element_pairs: 1,
  examples: [['w', 'd']],
  ...over,
});

describe('logic review helpers', () => {
  it('orders a room: wrong order first, then days early, then size', () => {
    const list = [
      f({ key: 'm', kind: 'missing_logic', element_pairs: 50 }),
      f({ key: 'c1', kind: 'sequence_conflict', days_early: 2 }),
      f({ key: 'c2', kind: 'sequence_conflict', days_early: 9 }),
      f({ key: 'x', room: 'R2', kind: 'sequence_conflict', days_early: 99 }),
    ];
    expect(findingsOfRoom(list, 'R1').map((x) => x.key)).toEqual(['c2', 'c1', 'm']);
  });

  it('walks to the next unreviewed room with findings and wraps around', () => {
    const rooms = [
      { room: 'A', conflicts: 1, missing: 0 },
      { room: 'B', conflicts: 0, missing: 0 },
      { room: 'C', conflicts: 0, missing: 2 },
    ];
    expect(nextOpenRoom(rooms, new Set(), null)).toBe('A');
    expect(nextOpenRoom(rooms, new Set(['A']), 'A')).toBe('C');
    expect(nextOpenRoom(rooms, new Set(), 'C')).toBe('A');
    expect(nextOpenRoom(rooms, new Set(['A', 'C']), 'C')).toBeNull();
    expect(nextOpenRoom([], new Set(), null)).toBeNull();
  });

  it('focuses the day the dependent work starts and both elements of every example', () => {
    expect(focusTimeMs(f({}))).toBe(Date.UTC(2027, 2, 10));
    expect(focusTimeMs(f({ successor_start: null }))).toBe(Date.UTC(2027, 2, 20));
    expect(focusTimeMs(f({ successor_start: null, predecessor_finish: null }))).toBeNull();
    expect(findingElementIds(f({ examples: [['w', 'd1'], ['w', 'd2']] }))).toEqual(['w', 'd1', 'd2']);
  });
});
