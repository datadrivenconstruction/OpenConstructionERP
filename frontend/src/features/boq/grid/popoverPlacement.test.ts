import { describe, expect, it } from 'vitest';
import { placePopover } from './popoverPlacement';

const vp = { width: 1000, height: 600 };

describe('placePopover', () => {
  it('opens under the anchor when it fits', () => {
    expect(placePopover({ top: 100, bottom: 120, left: 50 }, 300, vp, 360)).toEqual({ top: 124, left: 50, maxHeight: 584 });
  });
  it('flips above the anchor when only the top has room', () => {
    const p = placePopover({ top: 450, bottom: 470, left: 50 }, 400, vp, 360);
    expect(p.top).toBe(450 - 4 - 400);
  });
  it('sits as low as the window allows when neither side fits', () => {
    const p = placePopover({ top: 250, bottom: 270, left: 50 }, 500, vp, 360);
    expect(p.top).toBe(600 - 8 - 500);
  });
  it('clamps a tall panel to the window and keeps it on screen horizontally', () => {
    const p = placePopover({ top: 250, bottom: 270, left: 900 }, 2000, vp, 360);
    expect(p).toEqual({ top: 8, left: 632, maxHeight: 584 });
  });
});
