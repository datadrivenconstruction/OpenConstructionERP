import { describe, expect, it } from 'vitest';
import { OneClickEngine } from '../engine';
import { defaultParams, generatePlan } from './planGen';

describe('one-click perf', () => {
  it('big dense sheet: build and hover stay interactive', () => {
    const p = { ...defaultParams(9), rooms: 40, widthM: 70, heightM: 45, hatch: true, furniture: true, noise: true, gridLines: true };
    const plan = generatePlan(p);
    const t0 = performance.now();
    const eng = new OneClickEngine(plan.sheet, { unitsPerMetre: p.upm });
    const build = performance.now() - t0;
    const times: number[] = [];
    for (const r of plan.rooms.slice(0, 30)) {
      const c = r.clicks[0]!;
      const t1 = performance.now();
      eng.roomAt(c.x, c.y);
      times.push(performance.now() - t1);
    }
    times.sort((a, b) => a - b);
    const t2 = performance.now();
    eng.allRooms();
    const all = performance.now() - t2;
    console.log('PERF', JSON.stringify({ segments: plan.sheet.count, rooms: plan.rooms.length, buildMs: Math.round(build), hoverP50: +times[times.length >> 1]!.toFixed(1), hoverP95: +times[Math.floor(times.length * 0.95)]!.toFixed(1), allRoomsMs: Math.round(all) }));
    expect(times[Math.floor(times.length * 0.95)]!).toBeLessThan(250);
    expect(build).toBeLessThan(4000);
  });
});
