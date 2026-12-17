import { describe, expect, it } from 'vitest';
import { placeToolbarPopover } from './takeoff-popover';

const viewer = { left: 300, top: 60, right: 1100, bottom: 900 };

describe('placeToolbarPopover', () => {
  it('keeps a right-aligned menu off the left sidebar when the trigger wrapped to the left edge', () => {
    const trigger = { left: 310, top: 100, right: 340, bottom: 128 };
    const p = placeToolbarPopover(trigger, { width: 288, height: 200 }, viewer, 900);
    expect(p.left).toBeGreaterThanOrEqual(viewer.left);
    expect(p.left + 288).toBeLessThanOrEqual(viewer.right);
    expect(p.top).toBe(132);
  });

  it('stays inside the viewer on the right edge', () => {
    const trigger = { left: 1090, top: 100, right: 1120, bottom: 128 };
    const p = placeToolbarPopover(trigger, { width: 240, height: 100 }, viewer, 900);
    expect(p.left + 240).toBeLessThanOrEqual(viewer.right);
  });

  it('flips above and caps height when there is no room below', () => {
    const trigger = { left: 600, top: 700, right: 630, bottom: 728 };
    const p = placeToolbarPopover(trigger, { width: 200, height: 400 }, viewer, 800);
    expect(p.top + Math.min(400, p.maxHeight)).toBeLessThanOrEqual(700);
    expect(p.maxHeight).toBeGreaterThan(0);
  });
});
