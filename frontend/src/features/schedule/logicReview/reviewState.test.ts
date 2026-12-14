import { describe, expect, it } from 'vitest';
import type { LogicFinding } from './api';
import {
  findingElementIds,
  findingsOfRoom,
  focusTimeMs,
  nextOpenRoom,
  reviewedRoomIds,
} from './reviewState';

const f = (over: Partial<LogicFinding>): LogicFinding => ({
  key: 'k',
  kind: 'missing_logic',
  rule: 'hosts',
  room: 'R1',
  room_id: 'R1',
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
      f({ key: 'x', room: 'R2', room_id: 'R2', kind: 'sequence_conflict', days_early: 99 }),
    ];
    expect(findingsOfRoom(list, 'R1').map((x) => x.key)).toEqual(['c2', 'c1', 'm']);
  });

  it('walks to the next unreviewed room with findings and wraps around', () => {
    const rooms = [
      { room: 'A', room_id: 'A', conflicts: 1, missing: 0 },
      { room: 'B', room_id: 'B', conflicts: 0, missing: 0 },
      { room: 'C', room_id: 'C', conflicts: 0, missing: 2 },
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

  it('keeps rooms that share a name apart and reads a mark stored under the old label', () => {
    const rooms = [
      { room: 'Office', room_id: 's1', conflicts: 1, missing: 0 },
      { room: 'Office', room_id: 's2', conflicts: 1, missing: 0 },
    ];
    const findings = [f({ key: 'a', room: 'Office', room_id: 's1' }), f({ key: 'b', room: 'Office', room_id: 's2' })];
    expect(findingsOfRoom(findings, 's2').map((x) => x.key)).toEqual(['b']);
    const mark = { reviewed_by: null, reviewed_by_name: null, reviewed_at: '2027-03-01T00:00:00Z' };
    expect([...reviewedRoomIds(rooms, [{ room: 's1', ...mark }])]).toEqual(['s1']);
    expect([...reviewedRoomIds(rooms, [{ room: 'Office', ...mark }])]).toEqual(['s1', 's2']);
    expect(nextOpenRoom(rooms, new Set(['s1']), 's1')).toBe('s2');
  });
});
