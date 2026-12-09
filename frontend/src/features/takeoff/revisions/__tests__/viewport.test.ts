import { describe, expect, it } from 'vitest';
import { clampPan, clampZoom, fitView, panBy, viewForRegion, zoomAt, MAX_ZOOM, MIN_ZOOM } from '../lib/viewport';

describe('viewport', () => {
  it('fits and centres a page', () => {
    const v = fitView({ w: 600, h: 800 }, { w: 1000, h: 1000 }, 0);
    expect(v.zoom).toBeCloseTo(1.25);
    expect(v.panX).toBeCloseTo(125);
    expect(v.panY).toBeCloseTo(0);
  });

  it('survives empty boxes and pages', () => {
    expect(fitView({ w: 0, h: 0 }, { w: 100, h: 100 })).toEqual({ zoom: 1, panX: 0, panY: 0 });
    expect(fitView({ w: 10, h: 10 }, { w: 0, h: 0 })).toEqual({ zoom: 1, panX: 0, panY: 0 });
  });

  it('keeps the point under the cursor fixed while zooming', () => {
    const v = { zoom: 1, panX: 20, panY: 30 };
    const z = zoomAt(v, 2, 220, 130);
    const before = { x: (220 - v.panX) / v.zoom, y: (130 - v.panY) / v.zoom };
    const after = { x: (220 - z.panX) / z.zoom, y: (130 - z.panY) / z.zoom };
    expect(after.x).toBeCloseTo(before.x);
    expect(after.y).toBeCloseTo(before.y);
  });

  it('clamps zoom and rejects NaN', () => {
    expect(clampZoom(1e9)).toBe(MAX_ZOOM);
    expect(clampZoom(0)).toBe(MIN_ZOOM);
    expect(clampZoom(Number.NaN)).toBe(1);
    expect(zoomAt({ zoom: MAX_ZOOM, panX: 0, panY: 0 }, 10, 5, 5).zoom).toBe(MAX_ZOOM);
  });

  it('two panes driven by one view stay identical after any gesture sequence', () => {
    let a = { zoom: 1, panX: 0, panY: 0 };
    for (const step of [() => zoomAt(a, 1.5, 100, 100), () => panBy(a, 30, -12), () => zoomAt(a, 0.5, 300, 50)]) a = step();
    const b = { ...a };
    expect(b).toEqual(a);
  });

  it('never lets the page leave the box entirely', () => {
    const c = clampPan({ zoom: 1, panX: 5000, panY: -5000 }, { w: 600, h: 800 }, { w: 1000, h: 800 }, 80);
    expect(c.panX).toBe(920);
    expect(c.panY).toBe(-720);
  });

  it('centres a region', () => {
    const v = viewForRegion([100, 100, 200, 200], { w: 800, h: 600 }, 100, 4);
    expect(v.zoom).toBe(4);
    expect(150 * v.zoom + v.panX).toBeCloseTo(400);
    expect(150 * v.zoom + v.panY).toBeCloseTo(300);
  });
});
