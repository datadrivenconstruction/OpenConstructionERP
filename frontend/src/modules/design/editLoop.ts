// Design module (ERP side of the design editor link).
/** Pure parts of the preview edit loop: when to start a job, and when a new frame is not needed. */

/** A change after a pause starts at once (a discrete control, the first keystroke); a burst waits for the last one. */
export const BURST_MS = 90;
export const IDLE_MS = 400;

export function debounceDelay(now: number, lastChange: number | null): number {
  return lastChange === null || now - lastChange >= IDLE_MS ? 0 : BURST_MS;
}

/** Same bytes: the edit did not change the geometry, so the frame on screen stays. */
export function sameBytes(a: Uint8Array | null, b: Uint8Array): boolean {
  if (!a || a.byteLength !== b.byteLength) return false;
  for (let i = 0; i < a.byteLength; i++) if (a[i] !== b[i]) return false;
  return true;
}
