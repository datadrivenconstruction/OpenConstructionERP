export interface FocusTime {
  timeMs: number | null;
  /** Changes on every focus, so selecting the same date again still moves the timeline. */
  seq: number;
}

export const NO_FOCUS_TIME: FocusTime = { timeMs: null, seq: 0 };

export function nextFocusTime(prev: FocusTime, timeMs: number | null | undefined): FocusTime {
  return timeMs == null ? prev : { timeMs, seq: prev.seq + 1 };
}
