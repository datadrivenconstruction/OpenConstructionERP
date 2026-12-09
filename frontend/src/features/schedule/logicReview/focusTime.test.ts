import { describe, expect, it } from 'vitest';
import { NO_FOCUS_TIME, nextFocusTime } from './focusTime';

describe('nextFocusTime', () => {
  it('re-issues the same date so the timeline moves again after a scrub', () => {
    const a = nextFocusTime(NO_FOCUS_TIME, 1000);
    const b = nextFocusTime(a, 1000);
    expect(b.timeMs).toBe(1000);
    expect(b.seq).not.toBe(a.seq);
  });

  it('keeps the previous focus when the finding has no date', () => {
    const a = nextFocusTime(NO_FOCUS_TIME, 1000);
    expect(nextFocusTime(a, null)).toBe(a);
  });
});
