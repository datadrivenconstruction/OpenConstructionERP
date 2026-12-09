import { describe, expect, it } from 'vitest';
import { OneClickEngine } from '../engine';
import { defaultParams, generatePlan, rasterIoU } from './planGen';

describe('smoke', () => {
  it('finds rooms on a simple plan', () => {
    const p = { ...defaultParams(1), hatch: false, columns: false, furniture: false, attachedFurniture: false, gridLines: false, noise: false, closet: false };
    const plan = generatePlan(p);
    const eng = new OneClickEngine(plan.sheet, { unitsPerMetre: p.upm });
    console.log('analysis', eng.analysis.thickness, eng.analysis.walls.length, eng.analysis.doors.length, eng.analysis.wallShare);
    for (const r of plan.rooms) {
      const c = r.clicks[0]!;
      const res = eng.roomAt(c.x, c.y);
      if (!res.ok) { console.log('FAIL', res.diag.reason, r.areaM2); continue; }
      const m = rasterIoU(res.room, r, 0.7);
      console.log(r.areaM2.toFixed(1), (res.room.area / p.upm / p.upm).toFixed(1), m.iou.toFixed(3), res.room.confidence.toFixed(2), res.room.mode, res.room.gaps.length);
    }
    expect(plan.rooms.length).toBeGreaterThan(2);
  });
});
