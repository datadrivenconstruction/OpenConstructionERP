import { describe, expect, it } from 'vitest';
import { anchoredMenuPlacement } from '../anchoredMenuPlacement';

const W = 288; // w-72

describe('anchoredMenuPlacement', () => {
  it('limits the menu height to the space under the trigger (1280x720)', () => {
    const p = anchoredMenuPlacement({ bottom: 120, left: 900, right: 940 }, { width: 1280, height: 720 }, 'left', W);
    expect(p.top).toBe(126);
    expect(p.top + p.maxHeight).toBeLessThanOrEqual(720);
  });

  it('keeps the menu inside a 390px wide screen', () => {
    const p = anchoredMenuPlacement({ bottom: 120, left: 340, right: 380 }, { width: 390, height: 844 }, 'left', W);
    expect((p.left ?? 0) + W).toBeLessThanOrEqual(390);
    expect(p.left).toBeGreaterThanOrEqual(8);
  });

  it('never collapses below a usable height', () => {
    const p = anchoredMenuPlacement({ bottom: 700, left: 10, right: 50 }, { width: 390, height: 720 }, 'left', W);
    expect(p.maxHeight).toBeGreaterThanOrEqual(160);
  });
});

describe('a trigger near the bottom edge', () => {
  it('lifts the menu so its scrolling box stays inside the viewport', () => {
    const p = anchoredMenuPlacement({ bottom: 860, left: 100, right: 200 }, { width: 1400, height: 900 }, 'left', 288);
    expect(p.top + p.maxHeight).toBeLessThanOrEqual(900 - 8);
  });
});
