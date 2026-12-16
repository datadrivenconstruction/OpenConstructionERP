import { describe, expect, it } from 'vitest';
import { BURST_MS, IDLE_MS, debounceDelay, sameBytes } from './editLoop';

describe('debounceDelay', () => {
  it('starts the first change at once', () => {
    expect(debounceDelay(1000, null)).toBe(0);
    expect(debounceDelay(5000, 1000)).toBe(0);
  });
  it('waits only a short burst window for rapid changes', () => {
    expect(debounceDelay(1000 + IDLE_MS - 1, 1000)).toBe(BURST_MS);
    expect(BURST_MS).toBeLessThanOrEqual(100);
  });
});

describe('sameBytes', () => {
  it('compares content, not identity', () => {
    expect(sameBytes(new Uint8Array([1, 2, 3]), new Uint8Array([1, 2, 3]))).toBe(true);
    expect(sameBytes(new Uint8Array([1, 2, 3]), new Uint8Array([1, 2, 4]))).toBe(false);
    expect(sameBytes(new Uint8Array([1, 2]), new Uint8Array([1, 2, 3]))).toBe(false);
    expect(sameBytes(null, new Uint8Array([1]))).toBe(false);
  });
});
