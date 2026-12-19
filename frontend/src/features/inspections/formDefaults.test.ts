import { describe, it, expect } from 'vitest';
import { todayStr } from './formDefaults';

describe('inspection default date', () => {
  it('is the local calendar day, not the UTC day', () => {
    // Local 23:30 on the 19th: in any zone west of UTC the UTC day is already the 20th.
    expect(todayStr(new Date(2026, 11, 19, 23, 30))).toBe('2026-12-19');
    // Local 00:30 on the 20th: in any zone east of UTC the UTC day is still the 19th.
    expect(todayStr(new Date(2026, 11, 20, 0, 30))).toBe('2026-12-20');
  });
});
